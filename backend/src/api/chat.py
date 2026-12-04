
import logging

from fastapi import APIRouter, HTTPException, Request, Response

from backend.src.schemas.chat import ChatRequest, ChatResponse
from backend.src.services.chat_service import process_chat
from backend.src.services.django_profile_client import (
    ProfileLookupError, fetch_django_profile,
)
from backend.src.services.session_owner import (
    OWNER_COOKIE, OWNER_COOKIE_MAX_AGE, mint_session_id, new_owner, owns, read_owner,
)

from src.agents.safety import classify_safety

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api",
    tags=["Chat"],
)


@router.post(
    "/chat",
    response_model=ChatResponse,
)
def chat(request: ChatRequest, http_request: Request, response: Response):
    # Only Django's browser session determines the stored profile.
    # Never fall back to a profile supplied in the chat request body.
    profile = None
    # 대화 주인 확인(BUG-SEC-01): 대화 ID 만 알아서는 남의 대화를 이을 수 없다.
    # 이 브라우저의 주인 표식(HttpOnly 쿠키)으로 만든 대화 ID 일 때만 이어 가고, 아니면 새 대화로 시작한다.
    owner = read_owner(http_request.cookies.get(OWNER_COOKIE))
    if owner is None:
        owner = new_owner()
        forwarded = http_request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        response.set_cookie(
            OWNER_COOKIE, owner, max_age=OWNER_COOKIE_MAX_AGE, path="/api", httponly=True,
            samesite="lax", secure=(forwarded or http_request.url.scheme) == "https",
        )
    # 주인이 확인되지 않은 대화 ID 는 버리고(None) 새 대화로 처리한다. 새 대화의 ID 는 이 주인용으로 서버가 만든다.
    session_id = request.session_id if owns(owner, request.session_id) else None
    try:
        safety_status, _ = classify_safety(request.question)
        if safety_status == "urgent":
            profile_status = "skipped_safety"
        elif not request.use_saved_profile:
            profile_status = "disabled"
        else:
            try:
                profile = fetch_django_profile(http_request.cookies.get("sessionid"))
                profile_status = "loaded" if profile is not None else "not_found"
            except ProfileLookupError:
                profile_status = "unavailable"
                logger.warning("Django profile lookup failed; continuing without profile")

        result = process_chat(
            question=request.question,
            session_id=session_id,
            new_session_id=None if session_id else mint_session_id(owner),
            region=request.region,
            conversation_region=request.conversation_region,   # 새 대화면 뒤 단계가 쓰지 않는다
            profile=profile,
        )

        return ChatResponse.model_validate({**result, "profile_status": profile_status})

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except Exception as exc:
        logger.exception("Chat processing failed")
        raise HTTPException(
            status_code=503,
            detail="챗봇 응답 생성에 실패했습니다.",
        ) from exc
