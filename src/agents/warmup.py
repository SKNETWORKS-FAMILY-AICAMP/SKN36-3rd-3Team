"""서버를 켤 때 첫 질문이 느리지 않게 미리 데우기 (2026-11-30, 답변 속도 줄이기 A단계).

무료 측정(LLM 없이): 서버를 켠 뒤 첫 질문만 임베딩 모델 로드 약 24초 + 검색 준비(컬렉션 점검·낱말 색인) 약 3초
+ Neo4j 첫 연결이 더 걸렸다. 데운 뒤에는 임베딩 0.13초·검색 0.35초·장부 조회 0.04초.

- 실제 요청이 쓰는 **같은 객체**를 데운다: 서비스 그래프(_default_graph), 임베딩 모델(lru_cache),
  Qdrant 접속·낱말 색인(grouped_search 캐시), Neo4j 장부 조회 객체(shared_graph_lookup).
- 4차 검색(RAG_RETRIEVAL_MODE=v3)일 때만 한다. **LLM API 는 부르지 않고**(연결 객체만 만듦), DB 에 쓰지 않는다(읽기 전용 검색·조회).
- 항목별로 실패를 기록하고 넘어간다. 데우기가 실패해도 서버는 켜지고, 요청 때 원래대로 다시 준비한다.
- 한 프로세스에서 한 번만 돈다. 전체 시간 제한은 WARMUP_TIMEOUT_SECONDS(기본 120초)이고, 넘기면 서버 시작을
  더 기다리지 않는다(데우기는 뒤에서 계속).
- WARMUP_ON_START=false 로 끈다. 단위 시험은 FastAPI 앱 시작(lifespan)을 거치지 않아 외부 서비스를 부르지 않는다.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable

logger = logging.getLogger("silvertalk.warmup")

_lock = threading.Lock()
_started = False
WARMUP_QUESTION = "어르신 복지 지원"   # 고정 문구. 사용자 질문이 아니다.


def warmup_enabled() -> bool:
    return os.getenv("WARMUP_ON_START", "true").strip().lower() != "false"


def _step(name: str, fn: Callable[[], object], results: dict[str, str]) -> None:
    started = time.monotonic()
    try:
        fn()
        results[name] = f"ok {time.monotonic() - started:.1f}s"
    except Exception as exc:   # 비밀값이 섞일 수 있어 오류 본문은 남기지 않는다
        results[name] = f"failed {type(exc).__name__} {time.monotonic() - started:.1f}s"


def run_warmup() -> dict[str, str]:
    """데우기를 한 번 실행하고 항목별 결과를 돌려준다. 이미 시작했으면 빈 dict."""
    global _started
    with _lock:
        if _started:
            return {}
        _started = True

    from src.retrieval.config import resolve_mode
    if resolve_mode()[0] != "v3":
        logger.info("warmup skipped (not v3 mode)")
        return {"skipped": "not v3"}

    results: dict[str, str] = {}
    started = time.monotonic()
    from src.agents import graph as G
    from src.retrieval import grouped_search as S
    from src.retrieval import region_rules as R
    from src.retrieval.config import load_settings

    # 1) 서비스 그래프: 검색 설정·지역 이름 목록(Qdrant 읽기)·장부 조회 객체를 만든다. LLM 은 부르지 않는다.
    _step("graph", lambda: G._default_graph(False), results)
    settings = load_settings()
    # 2) 검색: 컬렉션 점검 + 임베딩 모델 로드 + 전국 낱말 색인 + 근사 검색. 읽기 전용.
    _step("search", lambda: S.search_grouped(WARMUP_QUESTION, R.NO_REGION, settings=settings), results)
    # 3) Neo4j: 요청과 같은 장부 조회 객체로 연결·준비 상태 확인 (조회할 정책 없음).
    _step("neo4j", lambda: G.shared_graph_lookup(settings.data_version).lookup([], []), results)

    # 4) LLM 연결 객체만 만든다 (API 호출 없음). 첫 질문의 의도 확인 단계에서 약 3초가 객체 생성에 쓰였다(2026-11-30 측정).
    def make_llm_clients() -> None:
        from src.generation.llm import get_llm, judge_fallback_model
        get_llm()   # call_llm 이 쓰는 것과 같은 캐시 칸 (인자 없이)
        fallback = judge_fallback_model()
        if fallback:
            get_llm(fallback)
    _step("llm_client", make_llm_clients, results)

    logger.info("warmup done in %.1fs: %s", time.monotonic() - started,
                ", ".join(f"{k}={v}" for k, v in results.items()))
    return results


def start_warmup(timeout_seconds: float | None = None) -> bool:
    """뒤에서 데우기를 시작하고 끝나거나 시간 제한이 될 때까지 기다린다. 제한 안에 끝났으면 True."""
    if not warmup_enabled():
        logger.info("warmup disabled (WARMUP_ON_START=false)")
        return False
    limit = timeout_seconds if timeout_seconds is not None else float(os.getenv("WARMUP_TIMEOUT_SECONDS", "120"))

    def target() -> None:
        try:
            run_warmup()
        except Exception as exc:
            logger.warning("warmup failed: %s", type(exc).__name__)

    thread = threading.Thread(target=target, name="silvertalk-warmup", daemon=True)
    thread.start()
    thread.join(limit)
    if thread.is_alive():
        logger.warning("warmup still running after %.0fs; server starts without waiting", limit)
        return False
    return True
