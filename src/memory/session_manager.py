"""Orchestrate conversational context around a LangGraph invoke call.

The actual LangGraph contains Safety -> Retrieval -> Answer nodes.
This wrapper performs: history read -> LangGraph invoke -> conditional save.
"""
from __future__ import annotations
from typing import Any, Callable
from uuid import uuid4

from src.agents.safety import classify_safety
from .conversation_store import load_history, save_exchange, validate_session_id

# Avoid persisting high-risk or emotionally sensitive chat by default.
_SAVE_STATUSES = {"normal"}
_SAVE_ANSWERS = {"success", "no_evidence"}


def run_chat_session(
    question: str,
    session_id: str | None,
    invoke_graph: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    max_history_messages: int = 8,
    new_session_id: str | None = None,
) -> dict[str, Any]:
    """Create/resume a conversation; return existing FastAPI response contract.

    A UUID alone is not authentication. API must authorize the session owner.
    new_session_id: 새 대화를 시작할 때 쓸 ID (API 가 주인 확인용으로 만든 값). 없으면 무작위로 만든다.
    """
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question은 비어 있을 수 없습니다.")
    question = question.strip()
    if len(question) > 2000:
        raise ValueError("question은 2000자 이하여야 합니다.")
    if session_id:
        sid = validate_session_id(session_id)
    else:
        sid = validate_session_id(new_session_id) if new_session_id else str(uuid4())
    # 긴급 안내는 대화 기록이 필요 없고 저장도 하지 않는다. 대화 기록 DB가 꺼져 있어도 안내가 나가야 하므로
    # DB를 읽기 전에 안전 단계를 먼저 본다 (그래프 안에서도 다시 분류한다).
    if classify_safety(question)[0] == "urgent":
        history = []
    else:
        history = load_history(sid, max_messages=max_history_messages)
    result = invoke_graph({"question": question, "session_id": sid, "history": history})
    status = result.get("safety_status", "normal")
    answer_status = result.get("answer_status", "error")
    answer = str(result.get("answer") or "")
    if status in _SAVE_STATUSES and answer_status in _SAVE_ANSWERS and answer:
        save_exchange(sid, question, answer)
    return {
        "answer": answer,
        "sources": result.get("sources", []),
        "safety_status": status,
        "answer_status": answer_status,
        "session_id": sid,
        "choices": result.get("choices", []),
        # 4차(v3)에서만 채워진다. 적용 지역이 확인되지 않은 정책의 별도 목록.
        "region_unverified": result.get("region_unverified", []),
        "graph_status": result.get("graph_status"),
        # 지역 없이 답했을 때 화면이 '지역 고르기' 버튼을 보여 주도록
        "region_hint": bool(result.get("region_hint")),
        "profile_used": bool(result.get("profile_used")),
        # 4차: 대화별 확정 지역. 화면은 action 이 set/clear 일 때 conversation_region 을 그대로 보관한다.
        "conversation_region_action": result.get("conversation_region_action"),
        "conversation_region": result.get("conversation_region"),
    }
