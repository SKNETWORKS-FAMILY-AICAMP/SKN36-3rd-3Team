
"""SKN36 노인복지 챗봇 LangGraph.

실행 흐름:
Safety → Intent Check → Hybrid Retrieval → Evidence Check → Answer

PostgreSQL 대화 기억과 FastAPI용 ask_welfare() 함수 유지.
"""

from __future__ import annotations

import argparse
import json
import logging
import os

from functools import lru_cache
from typing import Any, Callable

from .state import WelfareState
from .timing import request_trace, timed_node

from .safety import (
    safety_node,
    route_after_safety,
    urgent_response_node,
    safety_note_node,
)

from .intent_check import (
    make_intent_node,
    route_after_intent,
    intent_response_node,
)

from .welfare_retrieval import (
    make_retrieval_node,
    mock_retrieve,
)

from .evidence_check import (
    make_evidence_node,
    route_after_evidence,
    insufficient_evidence_node,
)

from .welfare_answer import make_answer_node

from .welfare_retrieval_v3 import (
    default_region_keys,
    wrap_intent_for_region_answers,
    public_unverified,
    make_grouped_retrieval_node,
    make_graph_enrich_node,
    graph_status,
    REGION_HINT_NOTICE,
    region_hint_needed,
    route_after_grouped_retrieval,
    region_clarify_node,
)

logger = logging.getLogger(__name__)


def _add_timed_node(graph: Any, name: str, fn: Callable) -> None:
    """노드를 등록하면서 단계별 시간 기록(src/agents/timing.py)을 붙인다. 동작은 그대로."""
    graph.add_node(name, timed_node(name, fn))


@lru_cache(maxsize=2)
def shared_graph_lookup(data_version: str):
    """데이터 버전별 Neo4j 장부 조회 객체 하나를 서버 전체가 함께 쓴다 (드라이버는 첫 조회 때 생김)."""
    from src.retrieval.graph_v3 import GraphLookup, load_graph_settings
    return GraphLookup(load_graph_settings(data_version))


def build_graph(
    *,
    mock: bool = False,
    retriever: Callable[..., dict[str, Any]] | None = None,
    llm_call: Callable[[str, str], str] | None = None,
    mode: str = "hybrid",
    grouped_search: Callable[..., dict[str, Any]] | None = None,
    region_keys: Callable[[], list[str]] | None = None,
    graph_lookup: Any = None,
    judge_fallback_call: Callable[[str, str], str] | None = None,
    judge_models: tuple[str | None, str | None] = (None, None),
):
    """Safety, Intent, Retrieval, Evidence, Answer 노드를 연결한다.

    judge_fallback_call: 4차 근거 판정이 형식·내용 문제로 실패했을 때만 한 번 쓰는 상위 판정 모델.
    llm_call 을 주지 않은 실제 실행에서는 JUDGE_FALLBACK_MODEL(기본 gpt-4.1)을 쓴다. llm_call 을 준 시험 실행에서는
    judge_fallback_call 을 직접 줄 때만 쓴다.

    검색 방식은 그래프를 만들 때 한 번 정한다 (요청 도중에 바뀌지 않는다).
    - 기본(legacy_v1): 3차 하이브리드 검색. 기존 동작 그대로.
    - RAG_RETRIEVAL_MODE=v3: 4차 묶음별 검색. grouped_search 를 직접 주면 그것을 쓴다(테스트용).
      검색 뒤 근거 판정 전에 Neo4j 장부 값을 붙인다. graph_lookup 을 주지 않으면 실제 실행에서는 앱 설정(NEO4J_*)으로
      조회하고, grouped_search 를 직접 준 시험 실행에서는 장부를 쓰지 않는다.
    """

    try:
        from langgraph.graph import StateGraph, START, END
    except ImportError as exc:
        raise RuntimeError(
            "langgraph가 설치되지 않았습니다."
        ) from exc

    # 1. 검색기 준비
    use_v3 = grouped_search is not None
    if retriever is None and not use_v3:
        if mock:
            retriever = mock_retrieve
        else:
            from src.retrieval.config import resolve_mode
            retrieval_mode, mode_explicit = resolve_mode()
            if retrieval_mode == "v3":
                use_v3 = True
            else:
                if not mode_explicit:
                    logger.warning("RAG_RETRIEVAL_MODE 가 없어 legacy_v1(3차 검색)으로 동작합니다.")
                from src.retrieval.hybrid_retriever import retrieve_welfare
                retriever = retrieve_welfare

    # 4차: 검색 설정과 지역 이름 목록을 그래프를 만들 때 한 번 정해, 검색 노드와 의도 확인이 같은 것을 쓴다.
    v3_settings, v3_region_keys = None, region_keys
    if use_v3 and grouped_search is None:
        from src.retrieval.config import load_settings
        v3_settings = load_settings()
        v3_region_keys = region_keys or default_region_keys(v3_settings)
        if graph_lookup is None:
            # 서버 시작 때 데우기(src/agents/warmup.py)와 같은 장부 조회 객체를 쓴다 (Neo4j 연결을 다시 만들지 않게)
            graph_lookup = shared_graph_lookup(v3_settings.data_version)

    # 2. 답변 생성 LLM 준비
    if llm_call is None:
        from src.generation.llm import call_judge_fallback, call_llm, judge_fallback_model, primary_model
        llm_call = call_llm
        fallback_name = judge_fallback_model() if use_v3 else None
        if judge_fallback_call is None and fallback_name:
            judge_fallback_call = call_judge_fallback
        judge_models = (primary_model(), fallback_name if judge_fallback_call is call_judge_fallback else judge_models[1])

    # 3. LangGraph 생성
    graph = StateGraph(WelfareState)

    # -----------------------------------
    # 노드 등록
    # -----------------------------------

    _add_timed_node(
        graph,
        "safety",
        safety_node,
    )

    _add_timed_node(
        graph,
        "urgent_response",
        urgent_response_node,
    )

    # 확인 먼저(distress) 단계에서 상담 전화를 답변 끝에 붙이는 마무리 노드
    _add_timed_node(
        graph,
        "safety_note",
        safety_note_node,
    )

    _add_timed_node(
        graph,
        "intent_check",
        # 4차: 지역을 물은 뒤 사용자가 지역 이름으로 답하면 의도 확인을 건너뛰고 원래 질문으로 검색한다.
        wrap_intent_for_region_answers(make_intent_node(mock=mock), v3_region_keys) if use_v3 else make_intent_node(mock=mock),
    )

    _add_timed_node(
        graph,
        "intent_response",
        intent_response_node,
    )

    if use_v3:
        # 4차: 고른 지역의 정책·전국 자료를 따로 찾는 검색. 지역을 풀 수 없으면 지역 확인으로 끝낸다.
        _add_timed_node(
            graph,
            "welfare_retrieval",
            make_grouped_retrieval_node(grouped_search, settings=v3_settings, region_keys=v3_region_keys),
        )
        _add_timed_node(
            graph,
            "region_clarify",
            region_clarify_node,
        )
        # 검색 후보에 같은 버전 장부(Neo4j)의 신청 안내·담당 부서·출처를 붙인다. 실패하면 부분 응답.
        _add_timed_node(
            graph,
            "graph_enrich",
            make_graph_enrich_node(graph_lookup),
        )
    else:
        _add_timed_node(
            graph,
            "welfare_retrieval",
            make_retrieval_node(
                retriever,
                mode=mode,
            ),
        )

    _add_timed_node(
        graph,
        "evidence_check",
        make_evidence_node(
            mock=mock,
            llm_call=llm_call,
            fallback_call=judge_fallback_call,
            judge_model=judge_models[0],
            fallback_model=judge_models[1],
        ),
    )

    _add_timed_node(
        graph,
        "insufficient_evidence",
        insufficient_evidence_node,
    )

    _add_timed_node(
        graph,
        "welfare_answer",
        make_answer_node(
            llm_call,
            mock=mock,
        ),
    )

    # -----------------------------------
    # ① Safety Branch
    # -----------------------------------

    graph.add_edge(
        START,
        "safety",
    )

    graph.add_conditional_edges(
        "safety",
        route_after_safety,
        {
            "urgent": "urgent_response",
            "continue": "intent_check",
        },
    )

    # 위험 질문은 검색 없이 바로 종료
    graph.add_edge(
        "urgent_response",
        END,
    )

    # -----------------------------------
    # ② Intent Check
    # -----------------------------------

    graph.add_conditional_edges(
        "intent_check",
        route_after_intent,
        {
            "search": "welfare_retrieval",
            "respond": "intent_response",
        },
    )

    # 모호한 질문 및 서비스 범위 밖 질문
    graph.add_edge(
        "intent_response",
        "safety_note",
    )

    # -----------------------------------
    # ③ Hybrid Retriever
    # -----------------------------------

    if use_v3:
        graph.add_conditional_edges(
            "welfare_retrieval",
            route_after_grouped_retrieval,
            {
                "evidence_check": "graph_enrich",
                "region_clarify": "region_clarify",
            },
        )
        graph.add_edge(
            "graph_enrich",
            "evidence_check",
        )
        graph.add_edge(
            "region_clarify",
            "safety_note",
        )
    else:
        graph.add_edge(
            "welfare_retrieval",
            "evidence_check",
        )

    # -----------------------------------
    # ④ Evidence Check
    # -----------------------------------

    graph.add_conditional_edges(
        "evidence_check",
        route_after_evidence,
        {
            "answer": "welfare_answer",
            "fallback": "insufficient_evidence",
        },
    )

    # 근거가 부족한 경우
    graph.add_edge(
        "insufficient_evidence",
        "safety_note",
    )

    # -----------------------------------
    # ⑤ Answer
    # -----------------------------------

    graph.add_edge(
        "welfare_answer",
        "safety_note",
    )

    # 검색을 거친 모든 경로는 마무리 노드를 지나 끝난다 (긴급 경로는 거치지 않음)
    graph.add_edge(
        "safety_note",
        END,
    )

    return graph.compile()


@lru_cache(maxsize=2)
def _default_graph(mock: bool):
    """일반/Mock LangGraph 객체를 재사용한다."""
    return build_graph(mock=mock)


def ask_welfare(question: str, session_id: str | None = None, **kwargs: Any) -> dict:
    """FastAPI에서 호출하는 노인복지 챗봇 함수. 요청 전체·단계별 시간을 서버 로그에 남긴다(원문 없음)."""
    with request_trace():
        return _ask_welfare_impl(question, session_id, **kwargs)


def _ask_welfare_impl(
    question: str,
    session_id: str | None = None,
    *,
    mock: bool = False,
    memory_enabled: bool | None = None,
    region: dict[str, Any] | None = None,
    conversation_region: Any = None,
    profile: dict[str, Any] | None = None,
    new_session_id: str | None = None,
) -> dict:
    """FastAPI에서 호출하는 노인복지 챗봇 함수.

    new_session_id: session_id 가 없을 때(새 대화) 쓸 대화 ID. API 가 대화 주인 확인용으로 만든다 (BUG-SEC-01).

    conversation_region: 화면이 보관했다가 돌려보낸 '대화별 확정 지역' 기록 (src/retrieval/conversation_region.py).
    대화 기억을 켠 경로에서만 쓰고, 응답에 처리(conversation_region_action)와 새 기록을 돌려준다.
    """

    # 입력 검증
    if not isinstance(question, str) or not question.strip():
        raise ValueError(
            "question은 비어 있을 수 없습니다."
        )

    question = question.strip()

    if len(question) > 2000:
        raise ValueError(
            "question은 최대 2000자입니다."
        )

    # PostgreSQL 대화 기억 사용 여부
    if memory_enabled is None:
        from dotenv import load_dotenv

        load_dotenv()

        memory_enabled = (
            os.getenv(
                "CHAT_MEMORY_ENABLED",
                "false",
            ).lower() == "true"
        )

    # PostgreSQL 대화 기억 활성화
    if memory_enabled and not mock:
        from src.memory.session_manager import run_chat_session

        def invoke_with_public_fields(state: dict[str, Any]) -> dict[str, Any]:
            from src.retrieval import conversation_region as CR
            from src.retrieval import region_rules as R

            try:
                screen = R.selection_from_request(region)
            except R.RegionError:
                screen = None   # 화면 지역을 풀 수 없으면 검색 단계가 지역 확인으로 끝낸다. 기록은 건드리지 않는다.
            conv = (CR.read_client_state(conversation_region, request_session_id=session_id, screen=screen)
                    if screen is not None else None)
            out = _default_graph(mock).invoke({**state, "region": region, "conversation_region": conv, "profile": profile})
            action, record = (CR.finish(conv, out.get("retrieval_result"), session_id=state["session_id"], screen=screen)
                              if conv is not None else ("keep", None))
            hint = region_hint_needed(out)
            if hint:
                out = {**out, "answer": f"{str(out.get('answer') or '').rstrip()}\n\n{REGION_HINT_NOTICE}"}
            return {**out, "region_unverified": public_unverified(out),
                    "graph_status": graph_status(out.get("retrieval_result")),
                    "conversation_region_action": action, "conversation_region": record, "region_hint": hint,
                    "profile_used": bool(out.get("profile_used"))}

        return run_chat_session(
            question,
            session_id,
            invoke_with_public_fields,
            new_session_id=new_session_id,
        )

    # 일반 실행 및 Mock 실행
    result = _default_graph(mock).invoke(
        {
            "question": question,
            "session_id": session_id,
            "region": region,
            "profile": profile,
        }
    )

    hint = region_hint_needed(result)
    return {
    "answer": f"{result['answer'].rstrip()}\n\n{REGION_HINT_NOTICE}" if hint else result["answer"],
    "region_hint": hint,
    "profile_used": bool(result.get("profile_used")),
    "sources": result.get("sources", []),
    "safety_status": result.get("safety_status", "normal"),
    "answer_status": result["answer_status"],
    "session_id": session_id,
    "choices": result.get("choices", []),
    "region_unverified": public_unverified(result),
    # 4차: 신청 정보 장부(Neo4j) 사용 여부. unavailable 이면 부분 응답.
    "graph_status": graph_status(result.get("retrieval_result")),
}


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "question",
        nargs="?",
        default="기초연금은 어떻게 신청하나요?",
    )

    parser.add_argument(
        "--mock",
        action="store_true",
        help="DB/LLM 없이 흐름 테스트",
    )

    args = parser.parse_args()

    result = ask_welfare(
        args.question,
        mock=args.mock,
    )

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
    )
