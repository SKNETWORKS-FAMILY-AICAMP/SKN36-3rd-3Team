"""Transactional ingestion of validated policy-check results (PostgreSQL)."""
import hashlib

from django.db import connection, transaction

from ..models import PolicyCheckRun, PolicyChange
from .notifications import create_policy_notifications


class RunConflictError(ValueError):
    """An existing external run ID was reused with incompatible data."""


def _lock_source(source):
    # Serialize ingestion for the same source, including the very first run.
    key = int.from_bytes(hashlib.sha256(source.encode('utf-8')).digest()[:8],
                         byteorder='big', signed=True)
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [key])


def _result(run, received, created, notifications, replayed=False):
    return {
        'status': 'success',
        'check_run_id': str(run.pk),
        'received_changes': received,
        'created_changes': created,
        'duplicate_changes': received - created,
        'notifications_created': notifications,
        'replayed': replayed,
    }


@transaction.atomic
def ingest_policy_check(validated_data):
    """Accept PolicyCheckRunInputSerializer.validated_data, never raw JSON.

    Run counters represent collector-reported counts, not inserted rows.
    Repeated identical latest transitions are suppressed per source/policy.
    The caller must use immutable run IDs and submit runs in collection order.
    """
    data = dict(validated_data)
    changes = data.pop('changes')
    _lock_source(data['source'])

    run = PolicyCheckRun.objects.filter(
        source=data['source'], external_run_id=data['external_run_id'],
    ).first()
    if run is not None:
        if any(getattr(run, field) != value for field, value in data.items()):
            raise RunConflictError('동일 실행 ID에 다른 검사 정보가 전달되었습니다.')
        fingerprints = {
            item['policy_id']: PolicyChange(check_run=run, **item).make_fingerprint()
            for item in changes
        }
        for saved in run.changes.all():
            if fingerprints.get(saved.policy_id) != saved.fingerprint:
                raise RunConflictError('동일 실행 ID에 다른 변경 정보가 전달되었습니다.')
        return _result(run, len(changes), 0, 0, replayed=True)

    run = PolicyCheckRun(**data)
    run.full_clean()
    run.save(force_insert=True)
    created = notifications = 0
    for item in changes:
        candidate = PolicyChange(check_run=run, **item)
        fingerprint = candidate.make_fingerprint()
        latest = PolicyChange.objects.filter(
            check_run__source=run.source, policy_id=candidate.policy_id,
        ).order_by('-created_at', '-pk').first()
        if latest is not None and latest.fingerprint == fingerprint:
            continue
        candidate.save(force_insert=True)
        created += 1
        notifications += create_policy_notifications(candidate)

    return _result(run, len(changes), created, notifications)
