from django.conf import settings
from django.test import Client, TestCase, override_settings

from .models import UserProfile
from .views import PROFILE_SESSION_KEY


@override_settings(PROFILE_SERVICE_TOKEN="internal-test-token")
class InternalProfileTests(TestCase):
    url = "/api/internal/profile/"
    auth = {"HTTP_AUTHORIZATION": "Bearer internal-test-token"}

    def setUp(self):
        self.a = UserProfile.objects.create(household="alone", household_size=1, birth_year=1950)
        self.b = UserProfile.objects.create(household="elderly_couple", household_size=2, birth_year=1960)
        self.client_a = self.browser(self.a)
        self.client_b = self.browser(self.b)

    def browser(self, profile):
        client = Client()
        session = client.session
        session[PROFILE_SESSION_KEY] = str(profile.pk)
        session.save()
        client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key
        return client

    def test_missing_token(self):
        self.assertEqual(self.client_a.get(self.url).status_code, 403)

    def test_wrong_token(self):
        self.assertEqual(self.client_a.get(self.url, HTTP_AUTHORIZATION="Bearer wrong").status_code, 403)

    @override_settings(PROFILE_SERVICE_TOKEN="")
    def test_unconfigured_token(self):
        self.assertEqual(self.client_a.get(self.url, **self.auth).status_code, 403)

    def test_no_session(self):
        self.assertEqual(Client().get(self.url, **self.auth).json(), {"profile": None})

    def test_session_isolation_and_minimal_fields(self):
        response = self.client_a.get(self.url, {"profile_id": str(self.b.pk)}, **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"profile": {"household": "alone", "household_size": 1, "birth_year": 1950, "income_statuses": []}})
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client_b.get(self.url, **self.auth).json()["profile"]["birth_year"], 1960)

    def test_latest_profile_and_deletion(self):
        self.a.birth_year = 1951
        self.a.save()
        self.assertEqual(self.client_a.get(self.url, **self.auth).json()["profile"]["birth_year"], 1951)
        self.a.delete()
        self.assertEqual(self.client_a.get(self.url, **self.auth).json(), {"profile": None})

    def test_write_not_allowed(self):
        self.assertEqual(self.client_a.post(self.url, **self.auth).status_code, 405)
