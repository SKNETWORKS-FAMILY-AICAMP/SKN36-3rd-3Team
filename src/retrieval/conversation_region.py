"""대화별 확정 지역 (대화 중에 사용자가 고른 검색 지역을 대화가 길어져도 잊지 않게).

전환 전 임시 방식: 서버가 응답에 '이 대화의 지역 기록'을 돌려주면 화면이 그대로 보관했다가 다음 질문에 돌려보낸다.
화면은 값을 만들거나 고치지 않는다. 서버는 받은 값을 믿지 않고 다시 검사한다.
Django(PostgreSQL) 연결 뒤에는 화면이 보내던 값 대신 서버 저장값을 읽고, 응답의 처리(keep/set/clear)대로 저장하면 된다
(docs/장고_대화상태_연결_인수인계.md 6절).

기록 모양 (요청 conversation_region, 응답 conversation_region 모두 같다):
    {session_id, sido_name, sigungu_name, screen_kind, screen_sido, screen_sigungu}
    - sido_name 이 null 이면 "이 대화에서 따로 고른 지역 없음"(화면 지역을 씀)이 확인된 상태다.
    - screen_*: 지역을 확정할 때의 화면 지역. 지금 화면 지역과 다르면 사용자가 화면에서 새로 고른 것으로 보고 버린다.

그래프에 넘기는 입력 상태 (WelfareState["conversation_region"]):
    {"status": "known" | "unknown", "region": (시도, 시군구 또는 None) 또는 None, "reason": 이유}
    - known: 이 대화의 기록을 확인했다. region 이 None 이면 따로 고른 지역이 없다.
    - unknown: 이어지는 대화인데 기록이 없거나 쓸 수 없다(사라짐·다른 대화의 값·형식 오류). 데이터에 없는 지역 기록도 같게 본다.
      이번 질문에 지역을 직접 말하지 않았으면 화면 지역으로 조용히 돌아가지 않고 지역을 다시 묻는다
      (대화 글에 예전에 고른 지역이 보이면 선택지로 보여 준다).
    - 이 키가 없으면(시험·평가 스크립트 등) 예전 방식대로 대화 글에서 고른 지역을 찾는다.
"""
from __future__ import annotations

from typing import Any, Mapping

from . import region_rules as R

STATE_KEY = "conversation_region"
ACTIONS = ("keep", "set", "clear")
FIELDS = ("session_id", "sido_name", "sigungu_name", "screen_kind", "screen_sido", "screen_sigungu")
_TEXT_MAX = 30


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > _TEXT_MAX:
        raise ValueError("bad text")
    value = value.strip()
    return value or None


def _screen_of(raw: Mapping[str, Any]) -> R.RegionSelection:
    return R.RegionSelection(str(raw.get("screen_kind") or ""), _text(raw.get("screen_sido")), _text(raw.get("screen_sigungu")))


def read_client_state(raw: Any, *, request_session_id: str | None, screen: R.RegionSelection) -> dict[str, Any]:
    """화면이 보낸 기록을 검사해 그래프 입력 상태로 바꾼다.

    request_session_id 가 없으면 새 대화다(기록 없음이 확인된 상태).
    """
    if not request_session_id:
        return {"status": "known", "region": None, "reason": "new_session"}
    if raw is None:
        return {"status": "unknown", "region": None, "reason": "missing"}
    if not isinstance(raw, Mapping):
        return {"status": "unknown", "region": None, "reason": "invalid"}
    if set(raw) != set(FIELDS):
        return {"status": "unknown", "region": None, "reason": "invalid"}   # 서버가 준 기록은 늘 여섯 칸이다
    if str(raw.get("session_id") or "") != str(request_session_id):
        return {"status": "unknown", "region": None, "reason": "other_session"}   # 다른 대화의 값 (소유자 인증과는 별개)
    try:
        sido = _text(raw.get("sido_name"))
        sigungu = _text(raw.get("sigungu_name"))
        if sido is None and sigungu is not None:
            raise ValueError("sigungu without sido")
        if sido is not None and sido not in R.SIDO_NAMES:   # 데이터의 정식 시도 이름만 받는다 (별칭·옛 이름 X)
            raise ValueError("unknown sido")
        stored_screen = _screen_of(raw)   # '고른 지역 없음' 기록도 화면 정보까지 맞아야 인정한다
    except (ValueError, R.RegionError):
        return {"status": "unknown", "region": None, "reason": "invalid"}
    if stored_screen != screen:
        return {"status": "known", "region": None, "reason": "screen_changed"}
    if sido is None:
        return {"status": "known", "region": None, "reason": "empty"}
    return {"status": "known", "region": (sido, sigungu), "reason": "stored"}


def record(session_id: str, region: tuple[str, str | None] | None, screen: R.RegionSelection) -> dict[str, Any]:
    """화면에 돌려줄 기록."""
    sido, sigungu = region if region else (None, None)
    return {"session_id": str(session_id), "sido_name": sido, "sigungu_name": sigungu,
            "screen_kind": screen.kind, "screen_sido": screen.sido, "screen_sigungu": screen.sigungu}


def decided_region(selection: R.RegionSelection, screen: R.RegionSelection) -> tuple[str, str | None] | None:
    """검색에 쓴 지역이 화면 지역과 다르면 그 지역을 이 대화의 확정 지역으로 남긴다. 같으면 남길 것이 없다."""
    if selection == screen or selection.kind not in ("sido_only", "region"):
        return None
    return (selection.sido, selection.sigungu)


def finish(input_state: Mapping[str, Any] | None, retrieval_result: Mapping[str, Any] | None,
           *, session_id: str, screen: R.RegionSelection) -> tuple[str, dict[str, Any] | None]:
    """이번 차례가 끝난 뒤의 처리(keep/set/clear)와 화면이 보관할 기록.

    - 검색 단계가 이번 차례의 지역을 정했으면 그 결과를 기준으로 set/clear/keep.
    - 검색을 거치지 않았으면(되묻기·긴급 안내 등) 받은 기록을 그대로 둔다(keep).
      다만 새 대화이거나 화면 지역이 바뀌었으면 '따로 고른 지역 없음' 기록을 만든다(clear).
    - 기록을 확인하지 못한 상태(unknown)에서 검색을 거치지 않았으면 keep 하고 기록을 돌려주지 않는다.
      (다음 질문에서도 '확인 못 함'으로 남아, 예전 지역이 보이면 지역을 다시 묻게 한다.)
    """
    state = dict(input_state or {})
    known = state.get("status") == "known"
    before = state.get("region") if known else None
    decision = (retrieval_result or {}).get(STATE_KEY)
    if isinstance(decision, Mapping) and "region" in decision:
        after = decision["region"]
        after = tuple(after) if after else None
        if known and after == (tuple(before) if before else None) and state.get("reason") not in ("new_session", "screen_changed"):
            return "keep", record(session_id, after, screen)
        return ("set" if after else "clear"), record(session_id, after, screen)
    if not known:
        return "keep", None
    if state.get("reason") in ("new_session", "screen_changed"):
        return "clear", record(session_id, None, screen)
    return "keep", record(session_id, tuple(before) if before else None, screen)
