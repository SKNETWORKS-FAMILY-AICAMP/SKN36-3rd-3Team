"""REST API serializer for an anonymous household profile."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework.settings import api_settings

from .models import UserProfile


class UserProfileSerializer(serializers.ModelSerializer):
    """Validate API input using the existing UserProfile model rules."""

    class Meta:
        model = UserProfile
        fields = (
            "id",
            "household",
            "household_size",
            "birth_year",
            "income_statuses",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def to_internal_value(self, data):
        # DRF normally ignores unknown and read-only input fields.
        # Reject them explicitly so typos and attempted ID changes are visible.
        if isinstance(data, dict):
            errors = {}
            for name in data:
                if name not in self.fields:
                    errors[name] = ["허용되지 않은 필드입니다."]
                elif self.fields[name].read_only:
                    errors[name] = ["수정할 수 없는 필드입니다."]
            if errors:
                raise serializers.ValidationError(errors)
        return super().to_internal_value(data)

    def validate(self, attrs):
        # PUT replaces the full profile; PATCH keeps omitted fields unchanged.
        # A new profile starts with the model's default values.
        candidate = UserProfile()
        writable_fields = (
            "household", "household_size", "birth_year", "income_statuses"
        )

        for name in writable_fields:
            if name in attrs:
                setattr(candidate, name, attrs[name])
            elif self.partial and self.instance is not None:
                setattr(candidate, name, getattr(self.instance, name))

        # Reuse model field validators and clean(), including cross-field rules.
        # The real model's save() also checks uniqueness and DB constraints.
        try:
            candidate.full_clean(
                validate_unique=False,
                validate_constraints=False,
            )
        except DjangoValidationError as exc:
            errors = {
                (api_settings.NON_FIELD_ERRORS_KEY if name == "__all__" else name): messages
                for name, messages in exc.message_dict.items()
            }
            raise serializers.ValidationError(errors) from exc

        # Preserve PATCH semantics; include defaults for a full replacement.
        # Also propagate normalization performed by the model's clean().
        for name in writable_fields:
            if not self.partial or name in attrs:
                attrs[name] = getattr(candidate, name)

        return attrs
