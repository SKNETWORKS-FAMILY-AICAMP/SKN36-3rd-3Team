
"""Welfare Answer Agent: 검색 근거를 기반으로 LLM 답변 생성."""

from __future__ import annotations

import json
from typing import Any, Callable

from .state import WelfareState
from src.generation.prompts import SYSTEM_PROMPT
from src.generation.llm import LLM_UNAVAILABLE_ANSWER, llm_failure
from .region_context import selected_region, region_guidance
from .profile_context import answer_profile_guidance, profile_scope
from .safety import distress_guidance
from .welfare_retrieval import select_context_docs
from .welfare_retrieval_v3 import (
    GRAPH_UNAVAILABLE_NOTICE, V3_CONTEXT_LIMIT, answer_group_label, graph_notice_needed, is_v3_result, v3_answer_guidance,
    v3_region_fields,
)


def source_from_doc(doc: dict[str, Any]) -> dict[str, Any] | None:
    """검색 문서에서 사용자에게 표시할 출처 정보를 추출한다."""

    md = doc.get("metadata") or {}

    # 테스트용 Mock 문서는 실제 출처로 표시하지 않는다.
    if md.get("is_mock") or str(doc.get("id", "")).startswith("mock-"):
        return None

    kind = doc.get("record_type")

    if kind not in ("policy", "guideline"):
        return None

    return {
        "source_type": kind,
        "title": doc.get("title") or md.get("title"),
        "parent_id": doc.get("parent_id"),
        "chunk_id": doc.get("chunk_id"),
        "chunk_uuid": doc.get("id"),
        "document_id": md.get("document_id"),
        "source_url": doc.get("source_url"),
        "page_start": md.get("page_start"),
        "page_end": md.get("page_end"),
        "region_verified": bool(md.get("region_verified", False)),
        # 4차 전국 안내서: 같은 절의 조각 두 개를 붙인 문서면 조각마다 ID·쪽을 남긴다 (보충 조각에서 답을 얻어도 출처가 보이게).
        **({"parts": list(doc["parts"])} if doc.get("parts") else {}),
    }


def make_answer_node(
    llm_call: Callable[[str, str], str],
    *,
    mock: bool = False,
):
    """LangGraph에서 사용할 Welfare Answer 노드를 생성한다."""

    def node(state: WelfareState) -> WelfareState:

        # 1. Retrieval Agent 결과 가져오기
        result = state.get("retrieval_result", {})
        docs = state.get("retrieved_docs", [])
        graph = state.get("graph_results", [])

        # 2. Mock 여부 확인
        is_mock = (
            mock
            or result.get("verification_level") == "mock_only"
        )

        # 3. 검색 근거 존재 여부 확인
        has_evidence = bool(
            result.get("has_evidence", bool(docs or graph))
        )

        # 검증된 Qdrant 문서가 없는 경우 답변 생성 방지
        if not has_evidence or (not docs and not is_mock):
            return {
                "answer": (
                    "확인할 수 있는 복지정책 근거를 찾지 못했습니다. "
                    + ("필요한 지원 종류를 조금 더 알려주시겠어요?"
                     if selected_region(state.get("region"))
                     else "지역이나 필요한 지원 종류를 조금 더 알려주시겠어요?")
                ),
                "answer_status": "no_evidence",
                "sources": [],
            }

        # 4. Mock 모드에서는 실제 정책 답변 생성 금지
        if is_mock:
            return {
                "answer": (
                    "[테스트 응답] 현재는 가상 검색 자료로 "
                    "LangGraph 흐름을 확인 중입니다. "
                    "실제 정책 안내는 DB 연결 및 검증 후 가능합니다."
                ),
                "answer_status": "no_evidence",
                "sources": [],
            }

        # 5. Qdrant에서 검색한 정책 및 PDF 본문
        context_docs = select_context_docs(docs, limit=V3_CONTEXT_LIMIT if is_v3_result(result) else 8)
        pieces = [
            {
                "text": str(doc.get("text", ""))[:2000],
                "title": doc.get("title"),
                "record_type": doc.get("record_type"),
                "parent_id": doc.get("parent_id"),
                "source_url": doc.get("source_url"),
                "section": (doc.get("metadata") or {}).get("section"),
                "page_start": (doc.get("metadata") or {}).get("page_start"),
                "page_end": (doc.get("metadata") or {}).get("page_end"),
            }
            for doc in context_docs
        ]
        if is_v3_result(result):
            # 4차: 문서마다 어느 묶음(지역 정책·전국 자료·참고 후보)이고 어느 지역 것인지 함께 넘긴다.
            # 적용 지역이 확정되지 않은 자료(unverified_candidates)는 넘기지 않는다.
            for piece, doc in zip(pieces, context_docs):
                piece["evidence_group"] = answer_group_label(doc.get("evidence_group"))
                # 안내서 자료의 지역 키 'national' 도 '전국 공통'으로 읽히므로 답변 LLM 에는 넘기지 않는다.
                piece["region"] = [] if doc.get("evidence_group") == "national" else (doc.get("region_keys") or [])
                piece["region_status"] = (doc.get("metadata") or {}).get("scope_status")
                if doc.get("official"):
                    piece["official"] = doc["official"]   # 같은 버전 장부(Neo4j)의 공개 값

        # 6. Neo4j 정책 관계 정보
        # 신청 자격이 검증된 사실로 취급하지 않는다.
        # Neo4j raw results contain 1024-dim embeddings and full adjacent nodes.
        # Never pass those giant objects to the LLM: only compact identifiers.
        graph_facts = [
            {
                "policy_id": item.get("policy_id"),
                "found": item.get("found"),
                "policy_title": (
                    (item.get("policy") or {}).get("properties") or {}
                ).get("title"),
            }
            for item in graph[:5]
            if isinstance(item, dict)
        ]

        # 7. Neo4j PDF 청크 -> 섹션 -> 원본 문서 관계
        guideline_facts = []

        for item in result.get("guideline_results", [])[:5]:

            if not isinstance(item, dict):
                continue

            if not item.get("found"):
                continue

            guideline_facts.append({
                "chunk_id": item.get("chunk_id"),
                "section_id": item.get("section_id"),
                "section": item.get("section"),
                "document": item.get("document"),
            })

        # 8. Neo4j 검수된 관계를 이용한 정책 확장 후보
        # 실제 자격 요건이나 최신성이 검증된 정책 본문이 아님
        expansion_candidates = []

        for item in result.get("graph_expansion_results", [])[:5]:

            if not isinstance(item, dict):
                continue

            policy_id = item.get("parent_id")
            evidence_source = item.get("evidence_source")

            if not policy_id or not evidence_source:
                continue

            expansion_candidates.append({
                "policy_id": str(policy_id),
                "title": str(item.get("title") or "")[:200],
                "evidence_source": str(evidence_source)[:500],
                "review_required": True,
            })

        # 9. LLM 프롬프트 생성
        # 정책 사실은 Qdrant 검색 본문을 근거로 사용한다.
        prompt_data = {
            "question": state["question"],
            "evidence_verdict": state.get("evidence_verdict"),
            "selected_region": selected_region(state.get("region")),
            "region_instructions": region_guidance(state.get("region")),

            # PostgreSQL에서 불러온 최근 대화
            "recent_history": state.get("history", [])[-4:],

            # Qdrant에서 검색된 정책/PDF 본문
            "documents": pieces,

            # Neo4j 정책 관계
            "graph_information_unverified_for_eligibility": graph_facts,

            # Neo4j PDF 섹션 및 원본문서 정보
            "guideline_section_information": guideline_facts,

            # Neo4j 정책 간 관계 확장 결과
            # 추가 검토 후보로만 전달한다.
            "related_policy_candidates_for_review": expansion_candidates,

            # 검증 경고
            "verification_notes": [
                str(note) for note in (result.get("warnings") or [])
                if "공식 출처 URL 미확인" not in str(note)
            ][:5],
        }

        if is_v3_result(result):
            # 시도까지만 고른 경우, 3차의 "지역을 다시 묻지 말라"와 부딪치지 않게 지역 지침을 바꾼다.
            prompt_data["selected_region"], prompt_data["region_instructions"] = v3_region_fields(
                result, prompt_data["selected_region"], prompt_data["region_instructions"])

        # 우리 집 정보: 본인(또는 불분명) 이야기일 때만, 조건 설명용 (검색·판정에는 쓰지 않음)
        profile_text = answer_profile_guidance(state.get("profile"), profile_scope(state["question"], state.get("history")))
        if profile_text:
            prompt_data["user_profile_instructions"] = profile_text

        prompt = json.dumps(
            prompt_data,
            ensure_ascii=False,
            default=str,
        )

        if state.get("evidence_verdict") == "partial":
            prompt += (
                "\n이 질문은 일부 항목에만 직접 근거가 있습니다. "
                "자료에서 확인되는 내용은 먼저 안내하되, "
                "확인되지 않는 지원 조건/금액/신청 방법은 추측하지 말고 "
                "해당 항목은 확인할 수 없다고 명확히 알려 주세요."
            )

        # 10. 확장 정책의 잘못된 사용 방지
        if expansion_candidates:
            prompt += (
                "\n주의: related_policy_candidates_for_review는 "
                "검수된 관계를 통해 발견한 관련 정책 후보입니다. "
                "이 정보만으로 정책 혜택, 신청 자격, 지원 금액, "
                "신청 가능 여부를 확정하지 마세요. "
                "정책 사실에 관한 답변은 documents의 "
                "검색 본문에 근거해야 합니다."
            )

        # 11. 정서적 어려움이 감지된 경우
        if state.get("safety_status") == "distress":
            # 사유(외로움·사별·학대 의심·증상 등)마다 먼저 확인할 것이 다르다.
            prompt += (
                "\n사용자가 어려움을 나타냈으므로 정책 안내보다 확인이 먼저입니다. "
                + distress_guidance(state.get("safety_reason"))
            )

        if is_v3_result(result):
            prompt += v3_answer_guidance(result)

        # 12. LLM 호출
        try:
            answer = llm_call(SYSTEM_PROMPT, prompt)

            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("LLM 빈 응답")

        except Exception as exc:
            # 내부 API 오류 또는 API 키 정보 노출 방지 (기록에는 오류 종류만 남긴다)
            return {
                "answer": LLM_UNAVAILABLE_ANSWER,
                "answer_status": "error",
                "sources": [],
                "generation_error_type": type(exc).__name__,
                "llm_error": llm_failure("welfare_answer", exc),
            }

        # 13. 사용자에게 보여줄 출처 목록
        # 실제 Qdrant 검색 문서만 출처로 사용한다.
        sources = [
            source
            for doc in context_docs
            if (source := source_from_doc(doc)) is not None
        ]

        answer = answer.strip()
        if graph_notice_needed(result, context_docs):
            # 부분 응답(2026-11-28 사용자 결정): 장부를 못 봤거나 답변에 쓴 정책이 장부에서 빠졌으면
            # LLM 문구에 맡기지 않고 항상 덧붙인다.
            answer = answer + "\n\n" + GRAPH_UNAVAILABLE_NOTICE

        # 14. 최종 답변 반환
        return {
            "answer": answer,
            "answer_status": "success",
            "sources": sources,
            "profile_used": bool(profile_text),
        }

    return node
