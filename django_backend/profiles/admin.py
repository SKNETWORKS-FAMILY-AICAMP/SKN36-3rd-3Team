from django.contrib import admin
from .models import UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "household",
        "household_size",
        "birth_year",
        "income_statuses",
        "created_at",
        "updated_at",
    )

    list_filter = (
        "household",
        "birth_year",
        "created_at",
    )

    search_fields = (
        "id",
        "household",
    )

    readonly_fields = (
        "id",
        "created_at",
        "updated_at",
    )

    ordering = ("-created_at",)

    list_per_page = 20    
    
    actions = None

    # Superuser만 사용자 프로필 직접 생성 가능
    def has_add_permission(self, request):
        return request.user.is_superuser

    # Superuser만 사용자 프로필 직접 수정 가능
    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser