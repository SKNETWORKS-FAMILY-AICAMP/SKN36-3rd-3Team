"""화면의 지역 선택 목록 (B6).

GET /api/regions
- 4차(RAG_RETRIEVAL_MODE=v3): 승인된 v3 데이터에 실제로 있는 시도·시군구를 돌려준다.
  시도는 4차 데이터의 16개 시도(region_rules.SIDO_NAMES), 시군구는 Qdrant 의 지역 키(시도|시군구)에서 읽는다.
  세종특별자치시처럼 시군구가 없는 시도는 시군구 없이 '전체'만 고를 수 있다.
- 3차(legacy_v1): regions=null. 화면은 지금까지의 고정 목록(서울·경기·전남)을 그대로 쓴다.
서비스를 4차로 전환하면 화면 목록도 자동으로 바뀐다.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["Regions"])

# 어르신이 옛 이름으로 찾을 수 있게 붙이는 설명 (이름 자체는 데이터의 정식 이름을 쓴다)
SIDO_NOTES = {"전남광주통합특별시": "옛 전라남도·광주광역시"}


class RegionOption(BaseModel):
    sido_name: str
    sigungu: list[str] = Field(default_factory=list)
    note: str | None = None


class RegionsResponse(BaseModel):
    mode: str
    data_version: str | None = None
    # null 이면 서버가 지역 목록을 주지 않는다는 뜻(3차). 화면은 기존 고정 목록을 쓴다.
    regions: list[RegionOption] | None = None


def build_region_catalog(region_keys: list[str], sido_names: tuple[str, ...]) -> list[RegionOption]:
    """지역 키("시도|시군구")로 화면 목록을 만든다. 시도 순서는 sido_names 순서, 시군구는 가나다순.

    데이터에 없는 시도 이름이 키에 섞여 있으면 목록에 넣지 않는다(정식 16개 시도만).
    """
    by_sido: dict[str, set[str]] = {name: set() for name in sido_names}
    for key in region_keys:
        sido, _, sigungu = str(key).partition("|")
        if sido in by_sido and sigungu and sigungu != "*":
            by_sido[sido].add(sigungu)
    return [RegionOption(sido_name=name, sigungu=sorted(by_sido[name]), note=SIDO_NOTES.get(name)) for name in sido_names]


@router.get("/regions", response_model=RegionsResponse)
def list_regions() -> RegionsResponse:
    from src.retrieval.config import RetrievalConfigError, load_settings, resolve_mode

    try:
        mode, _ = resolve_mode()
        if mode != "v3":
            return RegionsResponse(mode=mode, regions=None)
        from src.retrieval import grouped_search
        from src.retrieval.region_rules import SIDO_NAMES

        settings = load_settings()
        keys = grouped_search.known_region_keys(settings)   # 승인·버전 점검을 통과한 컬렉션에서만 읽는다
        return RegionsResponse(mode=mode, data_version=settings.data_version,
                               regions=build_region_catalog(keys, SIDO_NAMES))
    except RetrievalConfigError as exc:
        logger.error("Region list unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="지역 목록을 불러오지 못했습니다.") from exc
    except Exception as exc:
        logger.exception("Region list lookup failed")
        raise HTTPException(status_code=503, detail="지역 목록을 불러오지 못했습니다.") from exc
