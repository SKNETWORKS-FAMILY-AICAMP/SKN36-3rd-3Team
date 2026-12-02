"""Input contract for policy-update ingestion. Validation only; no DB writes."""
import json
from collections import Counter

from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from .models import PolicyCheckRun, PolicyChange


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError({key: '허용되지 않은 필드입니다.' for key in sorted(unknown)})
        return super().to_internal_value(data)


class AwareDateTimeField(serializers.DateTimeField):
    def to_internal_value(self, value):
        if not isinstance(value, str):
            raise serializers.ValidationError('시간대가 포함된 ISO 8601 문자열을 입력하세요.')
        try:
            parsed = parse_datetime(value)
        except (ValueError, OverflowError):
            parsed = None
        if parsed is None or parsed.utcoffset() is None:
            raise serializers.ValidationError('시간대가 포함된 ISO 8601 문자열을 입력하세요.')
        return super().to_internal_value(value)


class SnapshotField(serializers.JSONField):
    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError('정책 데이터는 JSON 객체여야 합니다.')
        try:
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')
        except (TypeError, ValueError, UnicodeError, RecursionError):
            raise serializers.ValidationError('유효한 JSON 객체를 입력하세요.')
        return super().to_internal_value(data)


class PolicyChangeInputSerializer(StrictSerializer):
    policy_id = serializers.CharField(max_length=255)
    policy_name = serializers.CharField(max_length=500)
    change_type = serializers.ChoiceField(choices=PolicyChange.ChangeType.choices)
    before_data = SnapshotField(allow_null=True)
    after_data = SnapshotField(allow_null=True)
    changed_fields = serializers.ListField(
        child=serializers.CharField(max_length=500, allow_blank=False),
        required=False, default=list,
    )

    def validate(self, attrs):
        kind = attrs['change_type']
        before, after = attrs['before_data'], attrs['after_data']
        fields = attrs['changed_fields']
        errors = {}
        if len(fields) != len(set(fields)):
            errors['changed_fields'] = '중복 필드명이 있습니다.'
        if kind == PolicyChange.ChangeType.ADDED:
            if before is not None:
                errors['before_data'] = '신규 정책의 변경 전 데이터는 null이어야 합니다.'
            if after is None:
                errors['after_data'] = '신규 정책의 변경 후 데이터가 필요합니다.'
        elif kind == PolicyChange.ChangeType.MODIFIED:
            if before is None:
                errors['before_data'] = '수정 정책의 변경 전 데이터가 필요합니다.'
            if after is None:
                errors['after_data'] = '수정 정책의 변경 후 데이터가 필요합니다.'
            elif before == after:
                errors['after_data'] = '수정 전후 데이터가 동일합니다.'
            if not fields:
                errors['changed_fields'] = '수정 정책에는 변경 필드가 필요합니다.'
        elif kind == PolicyChange.ChangeType.DELETED:
            if before is None:
                errors['before_data'] = '삭제 후보의 변경 전 데이터가 필요합니다.'
            if after is not None:
                errors['after_data'] = '삭제 후보의 변경 후 데이터는 null이어야 합니다.'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class PolicyCheckRunInputSerializer(StrictSerializer):
    source = serializers.CharField(max_length=100)
    external_run_id = serializers.CharField(max_length=200)
    started_at = AwareDateTimeField()
    completed_at = AwareDateTimeField()
    status = serializers.ChoiceField(choices=PolicyCheckRun.Status.choices)
    collection_complete = serializers.BooleanField()
    total_count = serializers.IntegerField(min_value=0, max_value=2147483647)
    added_count = serializers.IntegerField(min_value=0, max_value=2147483647)
    modified_count = serializers.IntegerField(min_value=0, max_value=2147483647)
    deleted_count = serializers.IntegerField(min_value=0, max_value=2147483647)
    error_message = serializers.CharField(required=False, default='', allow_blank=True, max_length=10000)
    changes = PolicyChangeInputSerializer(many=True, allow_empty=True, max_length=10000)

    def validate(self, attrs):
        errors = {}
        if attrs['completed_at'] < attrs['started_at']:
            errors['completed_at'] = '종료 시간은 시작 시간 이후여야 합니다.'
        status = attrs['status']
        complete = attrs['collection_complete']
        changes = attrs['changes']
        if complete and status != PolicyCheckRun.Status.SUCCESS:
            errors['collection_complete'] = '전체 수집 완료는 성공한 검사에서만 허용됩니다.'
        if attrs['deleted_count'] and not (complete and status == PolicyCheckRun.Status.SUCCESS):
            errors['deleted_count'] = '전체 수집 성공이 확인된 경우에만 삭제 후보를 허용합니다.'
        if status == PolicyCheckRun.Status.FAILED and changes:
            errors['changes'] = '실패한 검사에는 변경 내역을 포함할 수 없습니다.'
        ids = [change['policy_id'] for change in changes]
        if len(ids) != len(set(ids)):
            errors['changes'] = '한 검사에서 동일한 정책 ID를 중복 전달할 수 없습니다.'
        counts = Counter(change['change_type'] for change in changes)
        for kind, field in [('added', 'added_count'), ('modified', 'modified_count'), ('deleted', 'deleted_count')]:
            if attrs[field] != counts[kind]:
                errors[field] = 'changes 배열의 실제 변경 건수와 일치해야 합니다.'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs
