import hmac

from django.conf import settings
from rest_framework.permissions import BasePermission


class HasProfileServiceToken(BasePermission):
    message = "내부 프로필 API 인증에 실패했습니다."

    def has_permission(self, request, view):
        expected = getattr(settings, "PROFILE_SERVICE_TOKEN", "")
        parts = request.headers.get("Authorization", "").split()
        if not isinstance(expected, str) or not expected.strip():
            return False
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        return hmac.compare_digest(parts[1].encode("utf-8"), expected.encode("utf-8"))
