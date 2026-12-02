"""Persistence for externally detected welfare policy changes (Django 5.2).

Collection, comparison, authentication, transactional ingestion and delivery
are service-layer responsibilities, not model side effects.
"""
import hashlib
import json
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class PolicyCheckRun(models.Model):
    class Status(models.TextChoices):
        SUCCESS = 'success', '성공'
        PARTIAL = 'partial', '부분 성공'
        FAILED = 'failed', '실패'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=100)
    external_run_id = models.CharField(max_length=200)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField()
    status = models.CharField(max_length=16, choices=Status.choices)
    # True only when the collector confirms all expected pages/details were read.
    collection_complete = models.BooleanField(default=False)
    total_count = models.PositiveIntegerField(default=0)
    added_count = models.PositiveIntegerField(default=0)
    modified_count = models.PositiveIntegerField(default=0)
    deleted_count = models.PositiveIntegerField(default=0, verbose_name='삭제 후보 수')
    error_message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-started_at']
        constraints = [
            models.UniqueConstraint(fields=['source', 'external_run_id'], name='pu_unique_external_run'),
            models.CheckConstraint(condition=Q(completed_at__gte=F('started_at')), name='pu_run_time_order'),
            models.CheckConstraint(condition=Q(status__in=['success', 'partial', 'failed']), name='pu_run_valid_status'),
            models.CheckConstraint(condition=Q(status='success', collection_complete=True) | Q(collection_complete=False, deleted_count=0), name='pu_run_safe_deletion'),
            models.CheckConstraint(condition=~Q(status='failed') | Q(added_count=0, modified_count=0, deleted_count=0), name='pu_failed_no_changes'),
        ]

    def __str__(self):
        return f'{self.source} / {self.external_run_id}'


class PolicyChange(models.Model):
    class ChangeType(models.TextChoices):
        ADDED = 'added', '신규'
        MODIFIED = 'modified', '수정'
        DELETED = 'deleted', '삭제 후보'

    class ReviewStatus(models.TextChoices):
        PENDING = 'pending', '검토 대기'
        APPROVED = 'approved', '승인'
        REJECTED = 'rejected', '반려'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    check_run = models.ForeignKey(PolicyCheckRun, on_delete=models.PROTECT, related_name='changes')
    policy_id = models.CharField(max_length=255)
    policy_name = models.CharField(max_length=500)
    change_type = models.CharField(max_length=16, choices=ChangeType.choices)
    before_data = models.JSONField(null=True, blank=True, default=None)
    after_data = models.JSONField(null=True, blank=True, default=None)
    changed_fields = models.JSONField(default=list, blank=True)
    fingerprint = models.CharField(max_length=64, editable=False)
    review_status = models.CharField(max_length=16, choices=ReviewStatus.choices, default=ReviewStatus.PENDING)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='reviewed_policy_changes')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True, default='')
    detected_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-detected_at']
        indexes = [models.Index(fields=['policy_id', '-detected_at'], name='pu_policy_history_idx'), models.Index(fields=['review_status', '-detected_at'], name='pu_review_queue_idx')]
        constraints = [
            models.UniqueConstraint(fields=['check_run', 'policy_id'], name='pu_one_policy_per_run'),
            models.UniqueConstraint(fields=['check_run', 'fingerprint'], name='pu_unique_run_fingerprint'),
            models.CheckConstraint(condition=(Q(change_type='added', before_data__isnull=True, after_data__isnull=False) | Q(change_type='modified', before_data__isnull=False, after_data__isnull=False) | Q(change_type='deleted', before_data__isnull=False, after_data__isnull=True)), name='pu_change_snapshot_shape'),
            models.CheckConstraint(condition=(Q(review_status='pending', reviewed_by__isnull=True, reviewed_at__isnull=True) | Q(review_status__in=['approved', 'rejected'], reviewed_by__isnull=False, reviewed_at__isnull=False)), name='pu_review_metadata'),
        ]

    def make_fingerprint(self):
        payload = [self.check_run.source, self.policy_id, self.change_type, self.before_data, self.after_data]
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    def clean(self):
        super().clean()
        errors = {}
        for field in ('before_data', 'after_data'):
            value = getattr(self, field)
            if value is not None and not isinstance(value, dict):
                errors[field] = '정책 데이터는 JSON 객체여야 합니다.'
        fields = self.changed_fields
        if not isinstance(fields, list) or any(not isinstance(v, str) or not v.strip() for v in fields):
            errors['changed_fields'] = '변경 필드는 비어 있지 않은 문자열의 리스트여야 합니다.'
        elif len(set(fields)) != len(fields):
            errors['changed_fields'] = '중복 필드명이 있습니다.'
        if self.change_type == self.ChangeType.MODIFIED:
            if self.before_data == self.after_data:
                errors['after_data'] = '수정 전후 데이터가 동일합니다.'
            if not fields:
                errors['changed_fields'] = '수정 정책에는 변경 필드가 필요합니다.'
        if self.check_run_id:
            try:
                run = self.check_run
            except PolicyCheckRun.DoesNotExist:
                run = None
            if run:
                if run.status == PolicyCheckRun.Status.FAILED:
                    errors['check_run'] = '실패한 검사에는 변경 이력을 저장할 수 없습니다.'
                if self.change_type == self.ChangeType.DELETED and (run.status != PolicyCheckRun.Status.SUCCESS or not run.collection_complete):
                    errors['change_type'] = '전체 수집 성공이 확인된 검사에서만 삭제 후보를 저장할 수 있습니다.'
        if self.reviewed_at and self.detected_at and self.reviewed_at < self.detected_at:
            errors['reviewed_at'] = '검토 시간은 감지 시간 이후여야 합니다.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        try:
            self.fingerprint = self.make_fingerprint()
        except (TypeError, ValueError, PolicyCheckRun.DoesNotExist) as exc:
            raise ValidationError({'fingerprint': '검사 정보 또는 JSON 데이터가 올바르지 않습니다.'}) from exc
        self.full_clean()
        if kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = set(kwargs['update_fields']) | {'fingerprint'}
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.policy_name} ({self.get_change_type_display()})'


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    policy_change = models.ForeignKey(PolicyChange, on_delete=models.PROTECT, related_name='notifications')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='policy_notifications')
    title = models.CharField(max_length=255)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['policy_change', 'recipient'], name='pu_one_notification_per_recipient'),
            models.CheckConstraint(condition=Q(is_read=False, read_at__isnull=True) | Q(is_read=True, read_at__isnull=False), name='pu_notification_read_state'),
        ]
        indexes = [models.Index(fields=['recipient', 'is_read', '-created_at'], name='pu_recipient_unread_idx')]

    def mark_read(self):
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            self.save(update_fields=['is_read', 'read_at'])

    def __str__(self):
        return self.title
