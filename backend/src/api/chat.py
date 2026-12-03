
import logging

from fastapi import APIRouter, HTTPException, Request

from backend.src.schemas.chat import ChatRequest, ChatResponse
from backend.src.services.chat_service import process_chat
from backend.src.services.django_profile_client import (
    ProfileLookupError, fetch_django_profile,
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
def chat(request: ChatRequest, http_request: Request):
    # Only Django's browser session determines the stored profile.
    # Never fall back to a profile supplied in the chat request body.
    profile = None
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
            session_id=request.session_id,
            region=request.region,
            conversation_region=request.conversation_region,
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
