"""Household profile stored by Django in the shared PostgreSQL database."""

import uuid
from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class HouseholdType(models.TextChoices):
    ALONE = "alone", "혼자 살아요"
    ELDERLY_COUPLE = "elderly_couple", "노인 부부만 살아요"
    WITH_FAMILY = "with_family", "가족과 함께 살아요"
    WITH_GRANDCHILD = "with_grandchild", "손주와 함께 살아요"


class IncomeStatus(models.TextChoices):
    BASIC_LIVELIHOOD = "basic_livelihood", "기초생활수급자"
    NEAR_POVERTY = "near_poverty", "차상위계층"
    BASIC_PENSION = "basic_pension", "기초연금"
    NONE = "none", "해당 없음"
    UNKNOWN = "unknown", "잘 모름"


def validate_birth_year(value):
    if value is not None and value > date.today().year:
        raise ValidationError("출생연도는 올해까지입니다.")


def validate_income_statuses(value):
    if not isinstance(value, list):
        raise ValidationError("수급 상태는 배열이어야 합니다.")
    if len(value) > 5:
        raise ValidationError("수급 상태는 최대 5개까지 선택할 수 있습니다.")
    if any(not isinstance(item, str) or item not in IncomeStatus.values for item in value):
        raise ValidationError("허용되지 않은 수급 상태입니다.")
    statuses = set(value)
    if len(statuses) != len(value):
        raise ValidationError("수급 상태가 겹칩니다.")
    if statuses & {"none", "unknown"} and len(statuses) > 1:
        raise ValidationError("'해당 없음'·'모름'은 다른 수급 상태와 함께 고를 수 없습니다.")


class UserProfile(models.Model):
    """Optional profile fields compatible with the existing FastAPI ChatProfile."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.CharField(
        max_length=20, choices=HouseholdType.choices, null=True, blank=True,
        verbose_name="가구 유형",
    )
    household_size = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        verbose_name="가구원 수",
    )
    birth_year = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1900), MaxValueValidator(2100), validate_birth_year],
        verbose_name="출생 연도",
    )
    income_statuses = models.JSONField(
        default=list, blank=True, validators=[validate_income_statuses],
        verbose_name="수급 상태",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "profiles_userprofile"
        verbose_name = "사용자 프로필"
        verbose_name_plural = "사용자 프로필"
        constraints = [
            models.CheckConstraint(
                condition=Q(household__isnull=True) | Q(household__in=HouseholdType.values),
                name="profile_valid_household",
            ),
            models.CheckConstraint(
                condition=Q(household_size__isnull=True) | Q(household_size__range=(1, 10)),
                name="profile_valid_household_size",
            ),
            models.CheckConstraint(
                condition=Q(birth_year__isnull=True) | Q(birth_year__range=(1900, 2100)),
                name="profile_valid_birth_year",
            ),
            models.CheckConstraint(
                condition=(
                    Q(household__isnull=True)
                    | Q(household_size__isnull=True)
                    | Q(household="alone", household_size=1)
                    | Q(household="elderly_couple", household_size=2)
                    | Q(household__in=["with_family", "with_grandchild"], household_size__gte=2)
                ),
                name="profile_household_size_consistent",
            ),
        ]

    def clean(self):
        super().clean()
        if self.household == "":
            self.household = None
        # JSONField(blank=True) may skip field validators for empty values.
        # Explicitly validate here, including empty objects/strings/null.
        errors = {}
        try:
            validate_income_statuses(self.income_statuses)
        except ValidationError as exc:
            errors["income_statuses"] = exc.messages

        size = self.household_size
        if size is not None:
            if self.household == HouseholdType.ALONE and size != 1:
                errors["household_size"] = "혼자 사는 경우 함께 사는 사람 수는 1명입니다."
            elif self.household == HouseholdType.ELDERLY_COUPLE and size != 2:
                errors["household_size"] = "노인 부부만 사는 경우 함께 사는 사람 수는 2명입니다."
            elif self.household in (HouseholdType.WITH_FAMILY, HouseholdType.WITH_GRANDCHILD) and size == 1:
                errors["household_size"] = "함께 사는 가족이 있으면 1명일 수 없습니다."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Django does not automatically validate models on ordinary save().
        # QuerySet.update(), bulk_create() and raw SQL bypass this method.
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return str(self.id)
