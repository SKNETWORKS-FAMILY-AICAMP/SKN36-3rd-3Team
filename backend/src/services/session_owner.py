"""대화 주인 확인 (BUG-SEC-01, 2026-12-04).

로그인이 없는 서비스라서 "대화 ID(UUID)를 아는 사람"이 곧 주인이 되면 안 된다.
- 브라우저마다 무작위 주인 표식을 HttpOnly 쿠키로 준다 (화면 스크립트가 읽을 수 없다).
- 대화 ID 는 서버만 만든다: 앞 8바이트는 무작위, 뒤 8바이트는 HMAC(서버 비밀값, 주인 표식 + 앞 8바이트).
  그래서 DB 구조를 바꾸지 않고도 "이 쿠키가 이 대화의 주인인가"를 계산으로 확인한다.
- 주인이 확인되지 않은 대화 ID 는 쓰지 않는다: 채팅은 새 대화로 시작하고, 기록 조회·삭제는 거부한다.

비밀값은 CHAT_SESSION_SECRET, 없으면 PROFILE_SERVICE_TOKEN 에서 따로 떼어 쓴다. 둘 다 없으면 서버를 켤 때마다
새로 만든다(재시작하면 앞 대화를 잇지 못할 뿐, 남의 대화가 열리지는 않는다). 쿠키·비밀값은 로그에 남기지 않는다.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from uuid import UUID

OWNER_COOKIE = "silvertalk_chat_owner"
OWNER_COOKIE_MAX_AGE = 60 * 60 * 24 * 180
_OWNER_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
_PROCESS_SECRET = secrets.token_bytes(32)


def _secret() -> bytes:
    for name in ("CHAT_SESSION_SECRET", "PROFILE_SERVICE_TOKEN"):
        value = os.getenv(name, "").strip()
        if value:
            return hashlib.sha256(b"silvertalk-chat-owner:" + value.encode("utf-8")).digest()
    return _PROCESS_SECRET


def read_owner(cookie_value: str | None) -> str | None:
    """쿠키 값이 우리가 준 모양일 때만 주인 표식으로 인정한다."""
    if isinstance(cookie_value, str) and _OWNER_RE.fullmatch(cookie_value):
        return cookie_value
    return None


def new_owner() -> str:
    return secrets.token_urlsafe(32)


def _tag(owner: str, nonce: bytes) -> bytes:
    return hmac.new(_secret(), owner.encode("ascii") + b"|" + nonce, hashlib.sha256).digest()[:8]


def mint_session_id(owner: str) -> UUID:
    """이 주인만 다시 쓸 수 있는 새 대화 ID."""
    nonce = secrets.token_bytes(8)
    return UUID(bytes=nonce + _tag(owner, nonce))


def owns(owner: str | None, session_id: UUID | str | None) -> bool:
    if not owner or session_id is None:
        return False
    try:
        raw = session_id.bytes if isinstance(session_id, UUID) else UUID(str(session_id)).bytes
    except (ValueError, AttributeError, TypeError):
        return False
    return hmac.compare_digest(raw[8:], _tag(owner, raw[:8]))
