from uuid import UUID

from backend.src.schemas.chat import ChatRegion
from src.agents.graph import ask_welfare


def process_chat(
    question: str,
    session_id: UUID | None = None,
    region: ChatRegion | None = None,
    conversation_region: dict | None = None,
    profile=None,
    new_session_id: UUID | None = None,
) -> dict:
    return ask_welfare(
        question=question,
        session_id=str(session_id) if session_id else None,
        region=region.model_dump() if region is not None else None,
        conversation_region=conversation_region,
        profile=profile.model_dump(exclude_none=True) if profile is not None else None,
        mock=False,
        memory_enabled=True,
        new_session_id=str(new_session_id) if new_session_id else None,
    )
