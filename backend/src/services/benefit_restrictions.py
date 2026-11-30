"""정책 원문의 '함께 받기·다시 받기 제한' 문장 (pipeline ④ 작게, LLM 추출 + 검사 통과분).

만드는 곳: scripts/extract_benefit_restrictions.py (--execute 로 추출, --build-accepted 로 이 파일 생성)
읽는 곳: 정책 상세(get_policy_detail_v3). 화면은 문장을 **원문 그대로** 보여 주고 '담당 기관에 확인' 을 붙인다.

안전장치
- 데이터 버전 폴더의 파일만 읽고, 줄마다 data_version 도 같아야 한다. 파일이 없거나 한 줄이라도 모양이 틀리면
  파일 전체를 쓰지 않고 빈 목록(경고 기록, 상세 화면 전체는 막지 않음).
- 인용 문장이 **지금 상세 원문 칸에 그대로 있을 때만** 내보낸다 (띄어쓰기·줄바꿈만 무시). 원문이 바뀌면 자동으로 빠진다.
- 정책끼리 잇지 않는다. 다른 지원 이름은 LLM 이 틀릴 수 있어 내보내지 않는다.
"""
from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
BASE_DIR = ROOT / "data" / "derived" / "benefit_restrictions"
FIELDS = ("target_text", "selection_criteria_text", "benefit_text", "application_text")
KINDS = ("중복 불가", "받는 사람 제외", "감액", "기타")


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


class _BadFile(ValueError):
    pass


@lru_cache(maxsize=8)
def _load(path: str, data_version: str) -> dict[str, list[dict]]:
    """파일 전체를 검사한다. 한 줄이라도 모양이 틀리거나 다른 버전이면 **파일 전체를 쓰지 않는다**(경고만)."""
    p = Path(path)
    if not p.exists():
        return {}
    out: dict[str, list[dict]] = {}
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("policy_id"), str) or row.get("data_version") != data_version:
                raise _BadFile("줄 모양 또는 데이터 버전이 다름")
            items = row.get("restrictions")
            if not isinstance(items, list):
                raise _BadFile("restrictions 가 목록이 아님")
            clean = []
            for it in items:
                if not isinstance(it, dict) or it.get("field") not in FIELDS or it.get("kind") not in KINDS \
                        or not isinstance(it.get("quote"), str) or not it["quote"].strip():
                    raise _BadFile("제한 항목 모양이 다름")
                clean.append({"field": it["field"], "quote": it["quote"], "kind": it["kind"]})
            if clean:
                out[row["policy_id"]] = clean
    except (OSError, ValueError) as exc:
        log.warning("함께 받기 제한 파일을 쓰지 않습니다 (%s): %s", type(exc).__name__, p.name)
        return {}
    return out


def restrictions_for(policy_id: str, data_version: str, texts: dict[str, str | None], base_dir: Path | None = None) -> list[dict]:
    """정책 하나의 제한 문장. texts 는 상세 화면의 원문 칸들 (칸 이름 → 글)."""
    path = (base_dir or BASE_DIR) / data_version / "accepted.jsonl"
    items = _load(str(path), data_version).get(policy_id, [])
    result, seen = [], set()
    for it in items:
        src = _squash(texts.get(it["field"]) or "")
        q = _squash(it["quote"])
        if not src or q not in src or q in seen:
            continue
        seen.add(q)
        result.append(it)
    return result
