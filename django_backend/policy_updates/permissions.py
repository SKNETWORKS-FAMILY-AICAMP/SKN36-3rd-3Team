"""Service-token permission for the policy update ingestion endpoint."""

import hmac

from django.conf import settings
from rest_framework.permissions import BasePermission


class HasPolicyUpdateToken(BasePermission):
    """Allow only requests presenting the configured Bearer token."""

    message = "정책 변경 수신 API 인증에 실패했습니다."

    def has_permission(self, request, view):
        expected = getattr(settings, "POLICY_UPDATE_API_TOKEN", "")
        if not isinstance(expected, str) or not expected.strip():
            return False

        parts = request.headers.get("Authorization", "").split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False

        return hmac.compare_digest(
            parts[1].encode("utf-8"), expected.encode("utf-8")
        )
