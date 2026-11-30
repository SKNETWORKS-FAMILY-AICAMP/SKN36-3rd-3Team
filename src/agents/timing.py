"""답변 속도 측정용 단계별 시간 기록 (2026-11-30, 답변 속도 줄이기 B단계).

서버 로그에 **단계 이름·모델 이름·초**만 남긴다. 질문 원문·답변·프로필·지역·비밀값은 남기지 않는다.
한 요청의 기록은 원문과 무관한 짧은 추적 ID(trace)로 묶는다.

    timing trace=3f9a1c2e stage=intent_check seconds=1.84
    timing trace=3f9a1c2e llm stage=evidence_check model=gpt-4.1-mini seconds=3.10 ok=True
    timing trace=3f9a1c2e total seconds=9.72 llm_calls=3

CHAT_TIMING_LOG=false 로 끌 수 있다(기본 켬). 기록 실패는 답변을 막지 않는다.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import logging
import os
import time
import uuid
from typing import Any, Callable, Iterator

logger = logging.getLogger("silvertalk.timing")

_trace: contextvars.ContextVar[str | None] = contextvars.ContextVar("silvertalk_trace", default=None)
_stage: contextvars.ContextVar[str] = contextvars.ContextVar("silvertalk_stage", default="-")
_llm_calls: contextvars.ContextVar[list | None] = contextvars.ContextVar("silvertalk_llm_calls", default=None)


def enabled() -> bool:
    return os.getenv("CHAT_TIMING_LOG", "true").strip().lower() != "false"


def _log(message: str, *args: Any) -> None:
    if not enabled():
        return
    try:
        logger.info("timing trace=%s " + message, _trace.get() or "-", *args)
    except Exception:   # 기록 실패는 답변을 막지 않는다
        pass


@contextlib.contextmanager
def request_trace() -> Iterator[str]:
    """요청 하나의 전체 시간을 잰다. 안쪽 단계·LLM 기록은 같은 trace 로 묶인다."""
    trace = uuid.uuid4().hex[:8]
    tokens = (_trace.set(trace), _llm_calls.set([]))
    started = time.monotonic()
    ok = False
    try:
        yield trace
        ok = True
    finally:
        calls = _llm_calls.get() or []
        _log("total seconds=%.2f llm_calls=%d ok=%s", time.monotonic() - started, len(calls), ok)
        _trace.reset(tokens[0])
        _llm_calls.reset(tokens[1])


def timed_node(name: str, fn: Callable) -> Callable:
    """LangGraph 노드 함수를 감싸 단계 시간을 남긴다. 입력·출력은 그대로 넘긴다."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        token = _stage.set(name)
        started = time.monotonic()
        try:
            return fn(*args, **kwargs)
        finally:
            _log("stage=%s seconds=%.2f", name, time.monotonic() - started)
            _stage.reset(token)

    return wrapper


def record_llm_call(model: str, seconds: float, ok: bool) -> None:
    """LLM 호출 1번. 어느 단계에서 불렀는지(의도·판정·상위 판정·답변)는 감싼 노드 이름으로 구분한다."""
    calls = _llm_calls.get()
    if calls is not None:
        calls.append((_stage.get(), model, seconds, ok))
    _log("llm stage=%s model=%s seconds=%.2f ok=%s", _stage.get(), model, seconds, ok)
