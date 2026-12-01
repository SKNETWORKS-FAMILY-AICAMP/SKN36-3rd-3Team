from __future__ import annotations

from typing import Any, Literal, TypedDict

SafetyStatus = Literal["normal", "distress", "urgent"]
AnswerStatus = Literal[
    "success",
    "no_evidence",
    "safety_response",
    "error"
]


class WelfareState(TypedDict, total=False):
    question: str
    session_id: str | None
    history: list[dict[str, str]]
    region: dict[str, Any] | None
    # 4차: 대화별 확정 지역 기록 (src/retrieval/conversation_region.py). 없으면 대화 글에서 찾는 예전 방식.
    conversation_region: dict[str, Any] | None
    # 우리 집 정보 (선택). 검색·판정에는 쓰지 않음 (src/agents/profile_context.py)
    profile: dict[str, Any] | None
    profile_used: bool

    safety_status: SafetyStatus
    safety_reason: str

    retrieved_docs: list[dict[str, Any]]
    graph_results: list[dict[str, Any]]
    retrieval_result: dict[str, Any]

    sources: list[dict[str, Any]]
    answer: str
    answer_status: AnswerStatus

    intent: str
    search_query: str
    clarification_question: str

    evidence_verdict: str
    evidence_reason: str
    # LLM 호출 자체가 실패한 단계와 오류 종류 ('intent_check:AuthenticationError'). 응답 형식 오류는 넣지 않는다.
    llm_error: str

    choices: list[dict[str, str]]