"""Read the current browser's household profile from Django (no local cache)."""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv
from pydantic import ValidationError

from backend.src.schemas.chat import ChatProfile


class ProfileLookupError(RuntimeError):
    """Profile lookup failed; never contains credentials or response contents."""


def fetch_django_profile(session_key: str | None) -> ChatProfile | None:
    """Return None for an absent profile; raise for a service/configuration failure.

    session_key must come from the browser's Django session cookie, not the
    chat session UUID or any request-body field. Never log the cookie/token.
    """
    if not session_key:
        return None
    # Django's default database session backend generates 32 lowercase
    # alphanumeric characters. Invalid cookies cannot identify a profile.
    if not re.fullmatch(r"[a-z0-9]{32}", session_key):
        return None

    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    base_url = os.getenv("DJANGO_PROFILE_BASE_URL", "http://127.0.0.1:8001").rstrip("/")
    token = os.getenv("PROFILE_SERVICE_TOKEN", "")
    try:
        url = urlsplit(base_url)
        if (url.scheme not in ("http", "https") or not url.hostname
                or url.username or url.password or url.query or url.fragment or url.path):
            raise ValueError
        if not token or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            raise ValueError
        timeout = float(os.getenv("DJANGO_PROFILE_TIMEOUT", "3"))
        if not 0 < timeout <= 30:
            raise ValueError
    except ValueError:
        raise ProfileLookupError("Invalid profile service configuration") from None

    try:
        # A fresh client per lookup prevents cross-user cookie reuse.
        # No redirects or ambient proxies: credentials go only to the configured service.
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            response = client.get(
                f"{base_url}/api/internal/profile/",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                cookies={"sessionid": session_key},
            )
        if response.status_code != 200:
            raise ProfileLookupError(f"Profile service HTTP {response.status_code}")
        body = response.json()
        if not isinstance(body, dict) or "profile" not in body:
            raise ValueError
        profile = body["profile"]
        if profile is None:
            return None
        if not isinstance(profile, dict) or set(profile) != {
            "household", "household_size", "birth_year", "income_statuses"
        }:
            raise ValueError
        return ChatProfile.model_validate(profile, strict=True)
    except (httpx.HTTPError, ValueError, ValidationError):
        raise ProfileLookupError("Profile service unavailable or invalid response") from None
