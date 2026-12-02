"""Regression tests for household profiles. Run: python manage.py test profiles."""
import json
from datetime import date

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .models import UserProfile
from .serializers import UserProfileSerializer

VALID = dict(household='alone', household_size=1, birth_year=1950,
             income_statuses=['basic_pension'])


class ProfileModelTests(TestCase):
    def test_valid_profile_saved(self):
        profile = UserProfile.objects.create(**VALID)
        profile.refresh_from_db()
        self.assertEqual(profile.birth_year, 1950)
        self.assertEqual(profile.income_statuses, ['basic_pension'])

    def test_optional_fields_and_independent_defaults(self):
        a, b = UserProfile(), UserProfile()
        a.income_statuses.append('basic_pension')
        self.assertEqual(b.income_statuses, [])
        b.full_clean()

    def test_invalid_values_rejected_on_save(self):
        for changes in (
            {'household': 'invalid'}, {'household_size': 3},
            {'household_size': 11}, {'household_size': 0},
            {'household': 'elderly_couple'}, {'household': 'with_family'},
            {'birth_year': date.today().year + 1}, {'birth_year': 1899},
            {'income_statuses': ['none', 'basic_pension']},
            {'income_statuses': ['unknown', 'basic_pension']},
            {'income_statuses': ['basic_pension', 'basic_pension']},
            {'income_statuses': ['invalid']}, {'income_statuses': {}},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ValidationError):
                    UserProfile.objects.create(**(VALID | changes))
        self.assertEqual(UserProfile.objects.count(), 0)

    def test_database_constraint_even_when_model_validation_bypassed(self):
        profile = UserProfile.objects.create(**VALID)
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserProfile.objects.filter(pk=profile.pk).update(household_size=3)
        profile.refresh_from_db()
        self.assertEqual(profile.household_size, 1)


class ProfileSerializerTests(TestCase):
    def test_valid_input_and_output(self):
        serializer = UserProfileSerializer(data=VALID)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        profile = serializer.save()
        self.assertEqual(serializer.data['id'], str(profile.pk))

    def test_reject_unknown_and_read_only_fields(self):
        for field, value in [('age', 76), ('id', 'fake'), ('created_at', 'fake'), ('updated_at', 'fake')]:
            with self.subTest(field=field):
                serializer = UserProfileSerializer(data=VALID | {field: value})
                self.assertFalse(serializer.is_valid())
                self.assertIn(field, serializer.errors)

    def test_patch_validates_combined_state(self):
        profile = UserProfile.objects.create(**VALID)
        serializer = UserProfileSerializer(profile, data={'household_size': 3}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn('household_size', serializer.errors)

    def test_patch_preserves_and_put_resets_omitted_fields(self):
        profile = UserProfile.objects.create(**VALID)
        patch = UserProfileSerializer(profile, data={'birth_year': 1960}, partial=True)
        self.assertTrue(patch.is_valid(), patch.errors)
        profile = patch.save()
        self.assertEqual(profile.household, 'alone')
        put = UserProfileSerializer(profile, data={'birth_year': 1970})
        self.assertTrue(put.is_valid(), put.errors)
        profile = put.save()
        self.assertIsNone(profile.household)
        self.assertIsNone(profile.household_size)
        self.assertEqual(profile.income_statuses, [])


class ProfileAPITests(TestCase):
    def setUp(self):
        self.url = reverse('profiles:profile')
        self.a = Client(enforce_csrf_checks=True)
        self.b = Client(enforce_csrf_checks=True)

    def write(self, client, method, data=None):
        # GET issues a CSRF cookie, even for anonymous clients.
        client.get(self.url)
        token = client.cookies[settings.CSRF_COOKIE_NAME].value
        return getattr(client, method)(self.url, data=json.dumps(data) if data is not None else '',
                                      content_type='application/json', HTTP_X_CSRFTOKEN=token)

    def create_profile(self, client):
        response = self.write(client, 'put', VALID)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()['profile']['id']

    def test_empty_get_and_cache_headers(self):
        response = self.a.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'profile': None})
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('private', response['Cache-Control'])
        self.assertIn(settings.CSRF_COOKIE_NAME, self.a.cookies)

    def test_crud_and_stable_id(self):
        pk = self.create_profile(self.a)
        self.assertEqual(self.a.get(self.url).json()['profile']['id'], pk)
        created = UserProfile.objects.get(pk=pk).created_at
        response = self.write(self.a, 'put', VALID | {'birth_year': 1960})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['profile']['id'], pk)
        response = self.write(self.a, 'patch', {'birth_year': 1970})
        self.assertEqual(response.status_code, 200)
        profile = UserProfile.objects.get(pk=pk)
        self.assertEqual(profile.birth_year, 1970)
        self.assertEqual(profile.household, 'alone')
        self.assertEqual(profile.created_at, created)
        self.assertEqual(UserProfile.objects.count(), 1)
        self.assertEqual(self.write(self.a, 'delete').status_code, 204)
        self.assertFalse(UserProfile.objects.filter(pk=pk).exists())
        self.assertEqual(self.a.get(self.url).json(), {'profile': None})

    def test_invalid_request_does_not_modify_database(self):
        pk = self.create_profile(self.a)
        response = self.write(self.a, 'patch', {'household_size': 3})
        self.assertEqual(response.status_code, 400)
        self.assertIn('household_size', response.json())
        self.assertEqual(UserProfile.objects.get(pk=pk).household_size, 1)

    def test_session_isolation_and_id_injection(self):
        pk_a = self.create_profile(self.a)
        self.assertEqual(self.b.get(self.url).json(), {'profile': None})
        self.assertEqual(self.write(self.b, 'patch', {'birth_year': 1970}).status_code, 404)
        self.assertEqual(self.write(self.b, 'delete').status_code, 204)
        self.assertEqual(self.write(self.b, 'put', VALID | {'id': pk_a}).status_code, 400)
        pk_b = self.create_profile(self.b)
        self.assertNotEqual(pk_a, pk_b)
        self.assertEqual(self.write(self.b, 'patch', {'birth_year': 1970}).status_code, 200)
        self.assertEqual(self.write(self.b, 'delete').status_code, 204)
        self.assertEqual(self.a.get(self.url).json()['profile']['id'], pk_a)
        self.assertEqual(UserProfile.objects.get(pk=pk_a).birth_year, 1950)
        self.assertFalse(UserProfile.objects.filter(pk=pk_b).exists())

    def test_csrf_rejects_missing_and_wrong_token(self):
        pk = self.create_profile(self.a)
        # Same session cookie, but no CSRF header or an invalid header.
        for method in ('put', 'patch', 'delete'):
            for headers in ({}, {'HTTP_X_CSRFTOKEN': 'invalid'}):
                with self.subTest(method=method, headers=headers):
                    response = getattr(self.a, method)(self.url, data=json.dumps(VALID),
                                                       content_type='application/json', **headers)
                    self.assertEqual(response.status_code, 403)
        self.assertTrue(UserProfile.objects.filter(pk=pk).exists())
        self.assertEqual(Client(enforce_csrf_checks=True).delete(self.url).status_code, 403)

    def test_empty_put_removes_profile(self):
        pk = self.create_profile(self.a)
        response = self.write(self.a, 'put', {})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'profile': None})
        self.assertFalse(UserProfile.objects.filter(pk=pk).exists())
        self.assertEqual(self.write(self.a, 'put', {}).status_code, 200)
        self.assertEqual(UserProfile.objects.count(), 0)

    def test_admin_deleted_profile_session_is_safe(self):
        pk = self.create_profile(self.a)
        UserProfile.objects.filter(pk=pk).delete()
        self.assertEqual(self.a.get(self.url).json(), {'profile': None})


class ProfileAdminTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.root = User.objects.create_superuser(username='root_test', email='root@example.test', password='test-only-password')
        self.staff = User.objects.create_user(username='staff_test', is_staff=True)
        self.normal = User.objects.create_user(username='normal_test')
        self.profile = UserProfile.objects.create(**VALID)
        self.list_url = reverse('admin:profiles_userprofile_changelist')
        self.add_url = reverse('admin:profiles_userprofile_add')
        self.change_url = reverse('admin:profiles_userprofile_change', args=[self.profile.pk])
        self.delete_url = reverse('admin:profiles_userprofile_delete', args=[self.profile.pk])

    def grant(self, *actions):
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='profiles', content_type__model='userprofile',
            codename__in=[f'{action}_userprofile' for action in actions]))

    def test_anonymous_and_nonstaff_cannot_access_admin(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 302)
        self.client.force_login(self.normal)
        self.assertEqual(self.client.get(self.list_url).status_code, 302)

    def test_staff_without_permissions_denied(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.list_url).status_code, 403)

    def test_view_only_staff_cannot_write(self):
        self.grant('view', 'add', 'change')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.list_url).status_code, 200)
        self.assertEqual(self.client.get(self.change_url).status_code, 200)
        self.assertEqual(self.client.get(self.add_url).status_code, 403)
        self.assertEqual(self.client.post(self.change_url, {'birth_year': 1970}).status_code, 403)
        self.assertEqual(self.client.get(self.delete_url).status_code, 403)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.birth_year, 1950)

    def test_staff_with_delete_permission_can_delete(self):
        self.grant('view', 'delete')
        self.client.force_login(self.staff)
        response = self.client.post(self.delete_url, {'post': 'yes'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(UserProfile.objects.filter(pk=self.profile.pk).exists())

    def test_superuser_and_disabled_bulk_actions(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(self.add_url).status_code, 200)
        self.assertEqual(self.client.get(self.change_url).status_code, 200)
        self.assertEqual(self.client.get(self.delete_url).status_code, 200)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['action_form'])
