"""LLM adapter. Requires OPENAI_API_KEY and langchain-openai for live answers."""
from __future__ import annotations
import logging
import os
from functools import lru_cache

logger = logging.getLogger(__name__)

# LLM 호출 자체가 실패했을 때(키 무효·연결 오류·사용 한도 등) 사용자에게 보여 줄 안내.
# 예전에는 의도 확인이 실패하면 "조금 더 말씀해 주시겠어요?"만 조용히 되물어 사용자가 원인을 알 수 없었다(2026-11-29).
LLM_UNAVAILABLE_ANSWER = (
    "지금 잠깐 문제가 생겨 답을 드리지 못했어요. "
    "조금 있다가 다시 물어봐 주세요. 급하시면 129(보건복지상담센터)로 전화하세요."
)


def llm_failure(stage: str, exc: BaseException) -> str:
    """LLM 호출 실패를 서버 기록에 남기고 상태 값('단계:오류종류')을 돌려준다.

    오류 메시지 본문에는 API 키 일부가 들어갈 수 있어 남기지 않는다. 종류 이름과 HTTP 상태 코드만 남긴다.
    """
    status = getattr(exc, "status_code", None)
    logger.error("LLM 호출 실패 (%s): %s%s", stage, type(exc).__name__, f" status={status}" if status else "")
    return f"{stage}:{type(exc).__name__}"

@lru_cache(maxsize=4)
def get_llm(model: str | None = None):
    from dotenv import load_dotenv
    load_dotenv()
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY가 설정되지 않았습니다. 모의 실행은 --mock 사용.")
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise RuntimeError("pip install langchain-openai를 실행하세요.") from exc
    # 응답이 오지 않을 때 한없이 기다리지 않는다 (2026-11-29 Codex 검토). 화면은 120초에 요청을 끊는다.
    # LLM 단계만의 최악 추정: 의도 확인 30초 + 판정 단계 예산 45초(evidence_check) + 답변 30초 = 약 105초.
    # 안전 단계·검색·장부 조회 시간은 따로 더해지므로 요청 전체가 120초 안이라고 보장하는 값은 아니다.
    # 통신 재시도는 기본으로 하지 않는다(재시도하면 호출 1번이 그만큼 길어진다). 실패하면 사용자에게 오류 안내가 나간다.
    return ChatOpenAI(model=model or primary_model(), temperature=0,
                      timeout=llm_timeout_seconds(), max_retries=llm_max_retries())


def llm_timeout_seconds() -> float:
    return float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))


def llm_max_retries() -> int:
    return int(os.getenv("LLM_MAX_RETRIES", "0"))


def llm_call_worst_seconds() -> float:
    """호출 1번의 최악 시간: 제한 시간 x (통신 재시도 + 1)."""
    return llm_timeout_seconds() * (llm_max_retries() + 1)


def primary_model() -> str:
    return os.getenv("CHAT_MODEL", "gpt-4.1-mini")


def _invoke(llm, system_text: str, user_text: str) -> str:
    import time
    from langchain_core.messages import SystemMessage, HumanMessage
    from src.agents.timing import record_llm_call
    started, ok = time.monotonic(), False
    try:
        response = llm.invoke([SystemMessage(content=system_text), HumanMessage(content=user_text)])
        if not isinstance(response.content, str):
            raise TypeError("텍스트 LLM 응답이 아닙니다.")
        ok = True
        return response.content.strip()
    finally:
        # 단계별 시간 기록 (모델 이름과 초만. 질문·답변 원문은 남기지 않음)
        record_llm_call(str(getattr(llm, "model_name", None) or "?"), time.monotonic() - started, ok)


def call_llm(system_text: str, user_text: str) -> str:
    return _invoke(get_llm(), system_text, user_text)


def judge_fallback_model() -> str | None:
    """근거 판정이 형식·내용 문제로 실패했을 때만 쓰는 상위 판정 모델 (2026-11-29 사용자 결정 C).

    판정 단계만 비교한 실험(results/judge_compare_final5.json)에서 gpt-4.1-mini 는 15번 중 3번 판정 실패,
    gpt-4.1 은 0번이었다(판정 1번 비용 약 5배). JUDGE_FALLBACK_MODEL 로 바꿀 수 있고 none/off/빈 값이면 쓰지 않는다.
    """
    from dotenv import load_dotenv
    load_dotenv()
    model = os.getenv("JUDGE_FALLBACK_MODEL", "gpt-4.1").strip()
    return None if model.lower() in ("", "none", "off") else model


def call_judge_fallback(system_text: str, user_text: str) -> str:
    model = judge_fallback_model()
    if not model:
        raise RuntimeError("상위 판정 모델이 꺼져 있습니다 (JUDGE_FALLBACK_MODEL).")
    return _invoke(get_llm(model), system_text, user_text)
