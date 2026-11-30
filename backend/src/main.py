
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.src.api.health import router as health_router
from backend.src.api.sessions import router as session_router
from backend.src.api.chat import router as chat_router

from backend.src.api.ask import router as ask_router
from backend.src.api.policies import router as policies_router
from backend.src.api.location import router as location_router
from backend.src.api.regions import router as regions_router

def _setup_app_logging() -> None:
    """단계별 시간·데우기 기록(silvertalk.*)을 서버 로그에 보이게 한다. 원문·비밀값은 기록하지 않는다."""
    log = logging.getLogger("silvertalk")
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s %(message)s"))
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 첫 질문이 느리지 않게 임베딩 모델·검색 색인·Neo4j 연결을 미리 준비한다 (LLM 호출 없음, WARMUP_ON_START=false 로 끔)
    _setup_app_logging()
    from src.agents.warmup import start_warmup
    await asyncio.to_thread(start_warmup)
    yield


app = FastAPI(
    title="Welfare RAG Chatbot API",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(health_router)
app.include_router(session_router)
app.include_router(chat_router)
app.include_router(ask_router)
app.include_router(policies_router)
app.include_router(location_router)
app.include_router(regions_router)