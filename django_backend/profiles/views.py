"""Session-scoped REST API for anonymous household profiles."""

from uuid import UUID

from rest_framework.renderers import JSONRenderer
from .permissions import HasProfileServiceToken

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from .models import UserProfile
from .serializers import UserProfileSerializer


# Only the server-side Django session determines which profile can be accessed.
PROFILE_SESSION_KEY = "profile_id"


@method_decorator(never_cache, name="dispatch")
@method_decorator(csrf_protect, name="dispatch")
@method_decorator(ensure_csrf_cookie, name="dispatch")
class UserProfileView(APIView):
    """GET, PUT, PATCH and DELETE for the current browser's profile only."""

    # No user login is required. CSRF is explicitly enforced on dispatch,
    # because DRF SessionAuthentication alone does not protect anonymous writes.
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    def _get_profile(self, request, *, for_update=False):
        """Look up the profile from the session, never from the request body."""
        profile_id = request.session.get(PROFILE_SESSION_KEY)
        if profile_id is None:
            return None

        try:
            profile_id = UUID(str(profile_id))
        except (ValueError, TypeError, AttributeError):
            request.session.pop(PROFILE_SESSION_KEY, None)
            return None

        queryset = UserProfile.objects.all()
        if for_update:
            # Must be called inside a transaction on write requests.
            queryset = queryset.select_for_update()

        profile = queryset.filter(pk=profile_id).first()
        if profile is None:
            # The profile may have been removed by an administrator.
            request.session.pop(PROFILE_SESSION_KEY, None)
        return profile

    @staticmethod
    def _profile_response(profile, *, status_code=status.HTTP_200_OK):
        """Use one response format for both existing and absent profiles."""
        data = UserProfileSerializer(profile).data if profile is not None else None
        return Response({"profile": data}, status=status_code)

    @staticmethod
    def _is_empty_profile(data):
        """All four optional fields are empty: no profile needs to be stored."""
        return (
            data["household"] is None
            and data["household_size"] is None
            and data["birth_year"] is None
            and data["income_statuses"] == []
        )

    @staticmethod
    def _remove_profile(request, profile):
        if profile is not None:
            profile.delete()
        request.session.pop(PROFILE_SESSION_KEY, None)

    def _save_profile(self, request, profile, *, partial=False):
        serializer = UserProfileSerializer(
            instance=profile, data=request.data, partial=partial
        )
        serializer.is_valid(raise_exception=True)

        # PATCH only contains changed fields. Evaluate emptiness using the
        # final combined state, not merely the incoming request body.
        final_data = {
            "household": getattr(profile, "household", None),
            "household_size": getattr(profile, "household_size", None),
            "birth_year": getattr(profile, "birth_year", None),
            "income_statuses": getattr(profile, "income_statuses", []),
        }
        final_data.update(serializer.validated_data)

        if self._is_empty_profile(final_data):
            self._remove_profile(request, profile)
            return self._profile_response(None)

        creating = profile is None
        try:
            saved_profile = serializer.save()
        except DjangoValidationError as exc:
            # Model.save() also runs full_clean(). Return validation errors
            # as HTTP 400 instead of exposing an internal server error.
            if hasattr(exc, "message_dict"):
                errors = {
                    (api_settings.NON_FIELD_ERRORS_KEY if key == "__all__" else key): value
                    for key, value in exc.message_dict.items()
                }
            else:
                errors = {api_settings.NON_FIELD_ERRORS_KEY: exc.messages}
            raise ValidationError(errors) from exc

        request.session[PROFILE_SESSION_KEY] = str(saved_profile.pk)
        return self._profile_response(
            saved_profile,
            status_code=status.HTTP_201_CREATED if creating else status.HTTP_200_OK,
        )

    def get(self, request):
        """Read the current profile and issue a CSRF cookie for later writes."""
        return self._profile_response(self._get_profile(request))

    @transaction.atomic
    def put(self, request):
        """Create a profile or replace all its editable fields."""
        profile = self._get_profile(request, for_update=True)
        return self._save_profile(request, profile, partial=False)

    @transaction.atomic
    def patch(self, request):
        """Modify selected fields of an existing profile."""
        profile = self._get_profile(request, for_update=True)
        if profile is None:
            return Response(
                {"detail": "저장된 사용자 프로필이 없습니다."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return self._save_profile(request, profile, partial=True)

    @transaction.atomic
    def delete(self, request):
        """Delete the current profile and remove its session reference."""
        profile = self._get_profile(request, for_update=True)
        self._remove_profile(request, profile)
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(never_cache, name="dispatch")
class InternalProfileView(APIView):
    """Read-only profile lookup for the trusted FastAPI service."""

    authentication_classes = []
    permission_classes = [HasProfileServiceToken]
    renderer_classes = [JSONRenderer]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        # SessionMiddleware resolves the browser session cookie. Never accept
        # a profile UUID or chat session ID as a lookup credential.
        try:
            profile_id = UUID(str(request.session.get(PROFILE_SESSION_KEY)))
        except (ValueError, TypeError, AttributeError):
            return Response({"profile": None})

        profile = UserProfile.objects.filter(pk=profile_id).values(
            "household", "household_size", "birth_year", "income_statuses"
        ).first()
        return Response({"profile": profile})
