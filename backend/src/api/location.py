"""Convert browser GPS coordinates to province + municipality using Kakao Local REST API.

Frontend contract: POST /api/location/region with latitude/longitude.
No coordinate persistence, analytics or request logging is implemented here.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/location", tags=["Location"])
KAKAO_URL = "https://dapi.kakao.com/v2/local/geo/coord2regioncode.json"


class Coordinates(BaseModel):
    latitude: float = Field(ge=-90, le=90, description="위도(WGS84)")
    longitude: float = Field(ge=-180, le=180, description="경도(WGS84)")


class LocatedRegion(BaseModel):
    sido_name: str
    sigungu_name: str | None = None
    region_code: str | None = None


def _error(status_code: int, code: str, message: str, retryable: bool) -> JSONResponse:
    # Matches the frontend/src/api/location.ts error adapter.
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "retryable": retryable},
    )


def _extract_region(documents: object, mode: str = "legacy_v1") -> LocatedRegion | None:
    """Prefer administrative-area (H) record; return only city/province + municipality."""
    if not isinstance(documents, list):
        return None
    found = [d for d in documents if isinstance(d, dict)]
    if not found:
        return None

    region = next((d for d in found if d.get("region_type") == "H"), found[0])
    sido = str(region.get("region_1depth_name") or "").strip()
    sigungu = str(region.get("region_2depth_name") or "").strip()
    code = str(region.get("code") or "").strip()

    sido, sigungu = normalize_located(sido, sigungu, mode)
    if not sido:
        return None
    return LocatedRegion(
        sido_name=sido,
        sigungu_name=sigungu or None,
        region_code=code or None,
    )


# 3차(legacy_v1) 화면 목록의 이름. 4차는 src/retrieval/region_rules 의 정식 이름을 쓴다.
_LEGACY_SIDO_ALIASES = {
    "서울": "서울특별시", "경기": "경기도", "전남": "전라남도",
    "서울특별시": "서울특별시", "경기도": "경기도", "전라남도": "전라남도",
}


def _retrieval_mode() -> str:
    """검색 방식(legacy_v1 / v3). 설정이 잘못됐으면 RetrievalConfigError 를 그대로 올린다(3차로 몰래 바꾸지 않는다)."""
    from src.retrieval.config import resolve_mode
    return resolve_mode()[0]


def normalize_located(sido: str, sigungu: str, mode: str) -> tuple[str, str]:
    """카카오 행정구역 이름을 화면 지역 목록의 이름으로 맞춘다.

    - 시 아래 구까지 오면('성남시 분당구', '창원시 의창구') 시까지만 쓴다. 데이터의 지역 단위가 시이기 때문.
    - 4차: 시도를 데이터의 정식 이름으로 바꾼다(전라남도·광주광역시 → 전남광주통합특별시, 강원도 → 강원특별자치도).
      바꿀 수 없으면(데이터에 없는 이름) 그대로 두고, 화면이 '목록에 없는 지역'으로 안내한다.
    - 3차: 지금까지의 서울·경기·전남 이름 그대로.
    """
    sido, sigungu = " ".join(sido.split()), " ".join(sigungu.split())
    if " " in sigungu:
        first = sigungu.split()[0]
        if first.endswith(("시", "군")):
            sigungu = first
    if mode == "v3":
        from src.retrieval.region_rules import RegionError, normalize_sido
        try:
            sido = normalize_sido(sido) or sido
        except RegionError:
            pass   # 데이터에 없는·모호한 이름: 그대로 두면 화면이 '목록 밖 지역'으로 안내한다
        return sido, sigungu
    return _LEGACY_SIDO_ALIASES.get(sido, sido), sigungu


def _kakao_key() -> str | None:
    # In normal runs, dotenv is already installed. Load the repository root
    # .env if present without overriding real process environment variables.
    try:
        from dotenv import load_dotenv
        repo_root = Path(__file__).resolve().parents[3]
        load_dotenv(repo_root / ".env", override=False)
    except ImportError:
        pass
    return os.getenv("KAKAO_REST_API_KEY") or os.getenv("KAKAO_REST_API_KEY_LOCAL")


@router.post("/region", response_model=LocatedRegion)
def reverse_geocode(coords: Coordinates):
    key = _kakao_key()
    if not key:
        return _error(
            503, "location_not_configured",
            "카카오 REST API 키가 설정되지 않았어요. 서버 .env를 확인해 주세요.", False,
        )
    try:
        mode = _retrieval_mode()
    except Exception:   # RAG_RETRIEVAL_MODE 오타 등: 3차로 몰래 바꾸지 않고 서버 설정 오류로 알린다
        return _error(503, "server_config_error", "서버 설정을 확인해야 해요. 지역을 직접 선택해 주세요.", False)

    query = urlencode({
        "x": coords.longitude,  # WGS84 longitude
        "y": coords.latitude,   # WGS84 latitude
        "input_coord": "WGS84",
    })
    request = Request(
        f"{KAKAO_URL}?{query}",
        headers={"Authorization": f"KakaoAK {key}", "Accept": "application/json"},
        method="GET",
    )

    try:
        with urlopen(request, timeout=5) as response:
            payload = json.load(response)
    except HTTPError as exc:
        # Do not return API keys or raw upstream response to clients.
        if exc.code in (401, 403):
            return _error(503, "kakao_authorization_error",
                          "카카오 API 인증이 실패했어요. REST API 키와 사용 설정을 확인해 주세요.", False)
        if exc.code == 429:
            return _error(503, "kakao_rate_limit",
                          "위치 확인 요청이 많아요. 잠시 후 다시 시도해 주세요.", True)
        return _error(502, "kakao_upstream_error",
                      "카카오 위치 조회에 실패했어요. 잠시 후 다시 시도해 주세요.", True)
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return _error(502, "kakao_network_error",
                      "현재 위치 정보를 변환하지 못했어요. 잠시 후 다시 시도해 주세요.", True)

    found = _extract_region(payload.get("documents") if isinstance(payload, dict) else None, mode)
    if found is None:
        return _error(404, "region_not_found",
                      "현재 좌표의 행정구역을 찾지 못했어요. 지역을 직접 선택해 주세요.", False)
    return found
