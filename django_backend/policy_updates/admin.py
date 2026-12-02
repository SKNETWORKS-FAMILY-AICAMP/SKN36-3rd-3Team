"""Read-only audit records and controlled review actions for policy updates."""
import json

from django.contrib import admin, messages
from django.db import transaction
from django.db.models import Case, CharField, Value, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Coalesce, NullIf, Trim
from django.utils import timezone
from django.utils.html import format_html

from .models import Notification, PolicyChange, PolicyCheckRun


class AuditAdmin(admin.ModelAdmin):
    list_per_page = 30
    actions = None

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        # Individual records are view-only; subclasses may enable explicit actions.
        return False

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)


@admin.register(PolicyCheckRun)
class PolicyCheckRunAdmin(AuditAdmin):
    list_display = (
        'source', 'external_run_id', 'status', 'collection_complete',
        'started_at', 'completed_at', 'total_count', 'added_count',
        'modified_count', 'deleted_count',
    )
    list_filter = ('source', 'status', 'collection_complete', 'started_at')
    search_fields = ('external_run_id', 'source')
    ordering = ('-started_at',)
    date_hierarchy = 'started_at'


def with_region(queryset):
    # Contract: collector provides a normalized top-level region string.
    # For deletion candidates use the old snapshot; otherwise use the new one.
    region = Case(
        When(change_type=PolicyChange.ChangeType.DELETED,
             then=KeyTextTransform('region', 'before_data')),
        default=KeyTextTransform('region', 'after_data'),
        output_field=CharField(),
    )
    return queryset.annotate(
        policy_region=Coalesce(NullIf(Trim(region), Value('')), Value(''),
                                   output_field=CharField()),
    )


class PolicyRegionFilter(admin.SimpleListFilter):
    title = '지역'
    parameter_name = 'policy_region'

    def lookups(self, request, model_admin):
        regions = (model_admin.get_queryset(request).order_by('policy_region')
                   .values_list('policy_region', flat=True).distinct())
        return [(f'r:{region}', region) if region else ('unknown', '미확인')
                for region in regions]

    def queryset(self, request, queryset):
        value = self.value()
        if value == 'unknown':
            return queryset.filter(policy_region='')
        if value and value.startswith('r:'):
            return queryset.filter(policy_region=value[2:])
        return queryset


@admin.register(PolicyChange)
class PolicyChangeAdmin(AuditAdmin):
    list_display = ('policy_name', 'policy_id', 'source', 'region', 'change_type',
                    'change_summary', 'review_status', 'reviewed_by', 'detected_at')
    list_filter = ('check_run__source', PolicyRegionFilter, 'change_type', 'review_status', 'detected_at')
    search_fields = ('policy_name', 'policy_id', 'check_run__external_run_id', 'policy_region')
    list_select_related = ('check_run', 'reviewed_by')
    ordering = ('-detected_at',)
    date_hierarchy = 'detected_at'
    actions = ('approve_selected', 'reject_selected')
    fieldsets = (
        ('정책 정보', {'fields': ('id', 'check_run', 'policy_id', 'policy_name',
                              'region', 'change_type', 'fingerprint', 'detected_at', 'created_at')}),
        ('변경 전후 데이터', {'fields': ('change_summary', 'changed_fields', 'before_pretty', 'after_pretty')}),
        ('관리자 검토', {'fields': ('review_status', 'reviewed_by', 'reviewed_at', 'review_note')}),
    )

    def get_readonly_fields(self, request, obj=None):
        return super().get_readonly_fields(request, obj) + ('before_pretty', 'after_pretty', 'region', 'change_summary')

    def get_queryset(self, request):
        return with_region(super().get_queryset(request))

    @admin.display(description='지역', ordering='policy_region')
    def region(self, obj):
        return getattr(obj, 'policy_region', '') or '미확인'

    @admin.display(description='변경 요약')
    def change_summary(self, obj):
        if obj.change_type == PolicyChange.ChangeType.ADDED:
            return '신규 정책 감지'
        if obj.change_type == PolicyChange.ChangeType.DELETED:
            return '최신 목록에서 미발견: 삭제 후보 (검토 필요)'
        fields = obj.changed_fields or []
        preview = ', '.join(str(field)[:80] for field in fields[:5])
        suffix = f' 외 {len(fields)-5}개' if len(fields) > 5 else ''
        return f'{len(fields)}개 필드 변경: {preview}{suffix}' if fields else '정책 정보 수정'

    @admin.display(description='출처', ordering='check_run__source')
    def source(self, obj):
        return obj.check_run.source

    @staticmethod
    def _pretty(value):
        if value is None:
            return '—'
        return format_html('<pre style="white-space:pre-wrap;overflow-wrap:anywhere;max-width:100%;">{}</pre>',
                           json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))

    @admin.display(description='변경 전 데이터')
    def before_pretty(self, obj):
        return self._pretty(obj.before_data)

    @admin.display(description='변경 후 데이터')
    def after_pretty(self, obj):
        return self._pretty(obj.after_data)

    def has_review_permission(self, request):
        return (request.user.is_active and request.user.is_staff
                and request.user.has_perm('policy_updates.change_policychange'))

    def _review(self, request, queryset, status):
        if not self.has_review_permission(request):
            self.message_user(request, '검토 권한이 없습니다.', level=messages.ERROR)
            return
        # Conditional update makes concurrent reviews safe; the selected IDs are
        # collected before update to avoid a join-dependent UPDATE on the filter.
        ids = list(queryset.values_list('pk', flat=True))
        with transaction.atomic():
            now = timezone.now()
            count = PolicyChange.objects.filter(
                pk__in=ids, review_status=PolicyChange.ReviewStatus.PENDING,
                detected_at__lte=now,
            ).update(review_status=status, reviewed_by=request.user, reviewed_at=now)
        self.message_user(request, f'{count}건 처리 완료, {len(ids)-count}건 건너뜀. RAG 데이터는 변경되지 않습니다.')

    @admin.action(description='선택한 검토 대기 정책 승인', permissions=['review'])
    def approve_selected(self, request, queryset):
        self._review(request, queryset, PolicyChange.ReviewStatus.APPROVED)

    @admin.action(description='선택한 검토 대기 정책 반려', permissions=['review'])
    def reject_selected(self, request, queryset):
        self._review(request, queryset, PolicyChange.ReviewStatus.REJECTED)


@admin.register(Notification)
class NotificationAdmin(AuditAdmin):
    list_display = ('title', 'policy_change', 'recipient', 'is_read', 'created_at', 'read_at')
    list_filter = ('is_read', 'created_at')
    search_fields = ('title', 'policy_change__policy_name', 'policy_change__policy_id')
    list_select_related = ('policy_change', 'recipient')
    actions = ('mark_selected_read',)

    def get_queryset(self, request):
        # Even superusers use this screen as their own inbox.
        return super().get_queryset(request).filter(recipient=request.user)

    def has_view_permission(self, request, obj=None):
        return (super().has_view_permission(request, obj)
                and (obj is None or obj.recipient_id == request.user.pk))

    def has_read_permission(self, request):
        return (request.user.is_active and request.user.is_staff
                and request.user.has_perm('policy_updates.view_notification'))

    @admin.action(description='선택한 내 알림 읽음 처리', permissions=['read'])
    def mark_selected_read(self, request, queryset):
        if not self.has_read_permission(request):
            self.message_user(request, '알림 접근 권한이 없습니다.', level=messages.ERROR)
            return
        count = queryset.filter(recipient=request.user, is_read=False).update(
            is_read=True, read_at=timezone.now())
        self.message_user(request, f'{count}건 읽음 처리 완료.')
