"""Policy update regression tests. Run against Django's temporary PostgreSQL DB."""
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission, Group
from django.core import mail
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .models import PolicyCheckRun, PolicyChange, Notification
from .serializers import PolicyCheckRunInputSerializer
from .services.ingestion import ingest_policy_check
from .services.notifications import create_policy_notifications

TOKEN = 'test-only-policy-token'
URL = '/api/policy-updates/ingest/'


def payload():
    now = timezone.now().isoformat()
    return dict(source='test', external_run_id=str(uuid4()), started_at=now,
                completed_at=now, status='success', collection_complete=True,
                total_count=100, added_count=0, modified_count=1, deleted_count=0,
                error_message='', changes=[dict(policy_id='TEST-001', policy_name='Test policy',
                change_type='modified', before_data={'region':'서울특별시','amount':300},
                after_data={'region':'서울특별시','amount':350}, changed_fields=['amount'])])


def validated(data):
    s = PolicyCheckRunInputSerializer(data=data)
    s.is_valid(raise_exception=True)
    return s.validated_data


@override_settings(POLICY_UPDATE_API_TOKEN=TOKEN, POLICY_UPDATE_EMAIL_ENABLED=False,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PolicyUpdateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.root = User.objects.create_superuser('root_test', 'root@example.com', 'test-password-123')
        cls.manager = User.objects.create_user('manager_test', email='manager@example.com', is_staff=True)
        cls.staff = User.objects.create_user('staff_test', is_staff=True)
        cls.normal = User.objects.create_user('normal_test')
        cls.inactive = User.objects.create_user('inactive_test', is_staff=True, is_active=False)
        group = Group.objects.create(name='Policy Managers Test')
        group.permissions.set(Permission.objects.filter(content_type__app_label='policy_updates', codename__in=[
            'view_policycheckrun','view_policychange','change_policychange','view_notification','change_notification']))
        cls.manager.groups.add(group)
        cls.inactive.groups.add(group)

    def setUp(self):
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f'Bearer {TOKEN}')
        self.data = payload()

    def post(self, data=None):
        return self.api.post(URL, self.data if data is None else data, format='json')

    def change(self):
        ingest_policy_check(validated(self.data))
        return PolicyChange.objects.get()

    def invalid(self, data):
        s = PolicyCheckRunInputSerializer(data=data)
        self.assertFalse(s.is_valid())

    def test_serializer_valid(self):
        self.assertEqual(len(validated(self.data)['changes']), 1)

    def test_serializer_unknown_review_field(self):
        self.data['changes'][0]['review_status'] = 'approved'
        self.invalid(self.data)

    def test_serializer_count_mismatch(self):
        self.data['modified_count'] = 2
        self.invalid(self.data)

    def test_serializer_duplicate_policy(self):
        self.data['changes'].append(deepcopy(self.data['changes'][0]))
        self.data['modified_count'] = 2
        self.invalid(self.data)

    def test_serializer_same_snapshot(self):
        self.data['changes'][0]['after_data'] = self.data['changes'][0]['before_data']
        self.invalid(self.data)

    def test_serializer_bad_time(self):
        self.data['completed_at'] = '2000-01-01T00:00:00+00:00'
        self.invalid(self.data)

    def test_serializer_naive_time(self):
        self.data['started_at'] = '2026-12-02T10:00:00'
        self.invalid(self.data)

    def test_serializer_incomplete_deletion(self):
        self.data.update(status='partial', collection_complete=False, modified_count=0, deleted_count=1)
        self.data['changes'][0].update(change_type='deleted', after_data=None, changed_fields=[])
        self.invalid(self.data)

    def test_serializer_failed_run_with_changes(self):
        self.data.update(status='failed', collection_complete=False)
        self.invalid(self.data)

    def test_api_created(self):
        r = self.post()
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['created_changes'], 1)
        self.assertEqual(r.data['notifications_created'], 2)
        self.assertEqual(PolicyCheckRun.objects.count(), 1)
        self.assertEqual(PolicyChange.objects.count(), 1)

    def test_api_missing_token(self):
        self.api.credentials()
        self.assertEqual(self.post().status_code, 403)
        self.assertFalse(PolicyCheckRun.objects.exists())

    def test_api_wrong_token(self):
        self.api.credentials(HTTP_AUTHORIZATION='Bearer wrong')
        self.assertEqual(self.post().status_code, 403)

    @override_settings(POLICY_UPDATE_API_TOKEN='')
    def test_api_unconfigured_token(self):
        self.assertEqual(self.post().status_code, 403)

    def test_api_invalid_payload(self):
        self.data['modified_count'] = 99
        self.assertEqual(self.post().status_code, 400)
        self.assertFalse(PolicyCheckRun.objects.exists())

    def test_api_replay(self):
        first = self.post()
        second = self.post()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.data['replayed'])
        self.assertEqual(first.data['check_run_id'], second.data['check_run_id'])
        self.assertEqual(Notification.objects.count(), 2)

    def test_api_run_conflict(self):
        self.assertEqual(self.post().status_code, 201)
        self.data['total_count'] += 1
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(PolicyCheckRun.objects.count(), 1)

    def test_api_cross_run_duplicate(self):
        self.assertEqual(self.post().status_code, 201)
        self.data['external_run_id'] = str(uuid4())
        r = self.post()
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data['duplicate_changes'], 1)
        self.assertEqual(PolicyCheckRun.objects.count(), 2)
        self.assertEqual(PolicyChange.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 2)

    def test_api_zero_changes(self):
        self.data.update(modified_count=0, changes=[])
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(PolicyCheckRun.objects.count(), 1)
        self.assertFalse(Notification.objects.exists())

    def test_ingestion_rolls_back(self):
        with patch('policy_updates.services.ingestion.create_policy_notifications', side_effect=RuntimeError('test failure')):
            with self.assertRaises(RuntimeError):
                ingest_policy_check(validated(self.data))
        self.assertFalse(PolicyCheckRun.objects.exists())
        self.assertFalse(PolicyChange.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_model_fingerprint(self):
        change = self.change()
        self.assertEqual(len(change.fingerprint), 64)
        self.assertEqual(change.fingerprint, change.make_fingerprint())

    def test_model_invalid_change(self):
        change = self.change()
        change.after_data = change.before_data
        with self.assertRaises(ValidationError):
            change.save()

    def test_db_review_constraint(self):
        change = self.change()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PolicyChange.objects.filter(pk=change.pk).update(review_status='approved')

    def test_db_unique_notification(self):
        change = self.change()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Notification.objects.create(policy_change=change, recipient=self.root, title='duplicate', message='test')

    def test_notification_recipients_and_duplicate(self):
        change = self.change()
        self.assertSetEqual(set(Notification.objects.values_list('recipient_id', flat=True)), {self.root.pk, self.manager.pk})
        self.assertEqual(create_policy_notifications(change), 0)

    def test_notification_read_independent(self):
        change = self.change()
        own = Notification.objects.get(policy_change=change, recipient=self.manager)
        own.mark_read()
        own.refresh_from_db()
        self.assertTrue(own.is_read)
        self.assertIsNotNone(own.read_at)
        self.assertFalse(Notification.objects.get(policy_change=change, recipient=self.root).is_read)

    @override_settings(POLICY_UPDATE_EMAIL_ENABLED=True)
    def test_email_commit_and_replay(self):
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.assertEqual(self.post().status_code, 201)
        self.assertEqual(len(callbacks), 2)
        self.assertEqual(len(mail.outbox), 2)
        self.assertSetEqual({m.to[0] for m in mail.outbox}, {'root@example.com','manager@example.com'})
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.assertEqual(self.post().status_code, 200)
        self.assertEqual(len(callbacks), 0)
        self.assertEqual(len(mail.outbox), 2)

    @override_settings(POLICY_UPDATE_EMAIL_ENABLED=True)
    def test_email_failure_keeps_records(self):
        with patch('policy_updates.services.notifications.send_mail', side_effect=RuntimeError('SMTP unavailable')):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.post().status_code, 201)
        self.assertEqual(PolicyChange.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 2)

    def test_admin_profile_denied(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get('/admin/profiles/userprofile/').status_code, 403)

    def test_admin_inbox_isolation(self):
        change = self.change()
        other = Notification.objects.get(policy_change=change, recipient=self.root)
        self.client.force_login(self.manager)
        r = self.client.get(reverse('admin:policy_updates_notification_changelist'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['cl'].queryset.count(), 1)
        self.assertEqual(r.context['cl'].queryset.first().recipient_id, self.manager.pk)
        r = self.client.get(reverse('admin:policy_updates_notification_change', args=[other.pk]))
        self.assertIn(r.status_code, (302, 403, 404))

    def test_admin_review_actions(self):
        change = self.change()
        self.client.force_login(self.manager)
        url = reverse('admin:policy_updates_policychange_changelist')
        r = self.client.post(url, {'action':'approve_selected','_selected_action':[str(change.pk)],'index':'0'})
        self.assertEqual(r.status_code, 302)
        change.refresh_from_db()
        self.assertEqual(change.review_status, 'approved')
        self.assertEqual(change.reviewed_by_id, self.manager.pk)
        self.assertIsNotNone(change.reviewed_at)
        self.client.post(url, {'action':'reject_selected','_selected_action':[str(change.pk)],'index':'0'})
        change.refresh_from_db()
        self.assertEqual(change.review_status, 'approved')

    def test_admin_reject_pending(self):
        change = self.change()
        self.client.force_login(self.manager)
        self.client.post(reverse('admin:policy_updates_policychange_changelist'), {'action':'reject_selected','_selected_action':[str(change.pk)],'index':'0'})
        change.refresh_from_db()
        self.assertEqual(change.review_status, 'rejected')

    def test_admin_region_search_filter(self):
        change = self.change()
        self.client.force_login(self.manager)
        url = reverse('admin:policy_updates_policychange_changelist')
        for params in ({'q':'서울특별시'}, {'policy_region':'r:서울특별시'}):
            r = self.client.get(url, params)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(list(r.context['cl'].queryset.values_list('pk', flat=True)), [change.pk])
        r = self.client.get(url, {'policy_region':'unknown'})
        self.assertEqual(r.context['cl'].queryset.count(), 0)
