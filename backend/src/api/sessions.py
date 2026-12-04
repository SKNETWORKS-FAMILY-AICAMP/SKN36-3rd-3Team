
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from backend.src.schemas.sessions import (
    SessionHistoryResponse,
    SessionDeleteResponse,
)
from backend.src.services.session_service import (
    get_session_history,
    remove_session,
)
from backend.src.services.session_owner import OWNER_COOKIE, owns, read_owner

router = APIRouter(
    prefix="/api/sessions",
    tags=["Sessions"],
)


def _require_owner(http_request: Request, session_id: UUID) -> None:
    """대화 ID 만 아는 다른 브라우저는 기록을 읽거나 지울 수 없다 (BUG-SEC-01). DB 를 보기 전에 막는다."""
    if not owns(read_owner(http_request.cookies.get(OWNER_COOKIE)), session_id):
        raise HTTPException(status_code=403, detail="이 대화에 접근할 수 없습니다.")


@router.get(
    "/{session_id}/history",
    response_model=SessionHistoryResponse,
)
def get_history(
    session_id: UUID,
    http_request: Request,
    limit: int = Query(default=40, ge=1, le=40),
):
    _require_owner(http_request, session_id)
    try:
        messages = get_session_history(
            session_id=session_id,
            max_messages=limit,
        )

        return SessionHistoryResponse(
            session_id=session_id,
            messages=messages,
        )

    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="대화 기록을 불러오지 못했습니다.",
        ) from exc


@router.delete(
    "/{session_id}",
    response_model=SessionDeleteResponse,
)
def delete_chat_session(session_id: UUID, http_request: Request):
    _require_owner(http_request, session_id)
    try:
        deleted = remove_session(session_id)

        if not deleted:
            raise HTTPException(
                status_code=404,
                detail="해당 대화 세션을 찾을 수 없습니다.",
            )

        return SessionDeleteResponse(
            session_id=session_id,
            deleted=True,
        )

    except HTTPException:
        raise

    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="대화 세션을 삭제하지 못했습니다.",
        ) from exc
