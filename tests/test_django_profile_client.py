"""Network-free unit tests: python -m unittest discover -s tests -p test_django_profile_client.py -v"""
import unittest
from unittest.mock import patch
import os
import httpx
from backend.src.services import django_profile_client as service

KEY = "a" * 32
PROFILE = {"household": "alone", "household_size": 1, "birth_year": 1950, "income_statuses": ["basic_pension"]}

class ProfileClientTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PROFILE_SERVICE_TOKEN": "test_token", "DJANGO_PROFILE_BASE_URL": "http://127.0.0.1:8001", "DJANGO_PROFILE_TIMEOUT": "3"}))
        self.enterContext(patch.object(service, "load_dotenv"))

    def request(self, handler):
        original = httpx.Client
        with patch.object(service.httpx, "Client", side_effect=lambda **kw: original(transport=httpx.MockTransport(handler), **kw)):
            return service.fetch_django_profile(KEY)

    def test_profile_and_credentials(self):
        def handler(req):
            self.assertEqual(str(req.url), "http://127.0.0.1:8001/api/internal/profile/")
            self.assertEqual(req.headers["Authorization"], "Bearer test_token")
            self.assertEqual(req.headers["Cookie"], "sessionid=" + KEY)
            return httpx.Response(200, json={"profile": PROFILE})
        self.assertEqual(self.request(handler).model_dump(), PROFILE)

    def test_absent_cookie(self):
        with patch.object(service.httpx, "Client") as client:
            self.assertIsNone(service.fetch_django_profile(None))
            self.assertIsNone(service.fetch_django_profile("not-a-session"))
            client.assert_not_called()

    def test_absent_profile(self):
        self.assertIsNone(self.request(lambda r: httpx.Response(200, json={"profile": None})))

    def test_http_errors_and_redirect(self):
        for code in (302, 403, 503):
            with self.subTest(code=code), self.assertRaises(service.ProfileLookupError):
                self.request(lambda r: httpx.Response(code, headers={"Location": "http://example.invalid/"}))

    def test_timeout(self):
        def handler(req):
            raise httpx.ReadTimeout("test", request=req)
        with self.assertRaises(service.ProfileLookupError):
            self.request(handler)

    def test_bad_response(self):
        for body in ({}, {"profile": {**PROFILE, "birth_year": "1950"}}, {"profile": {**PROFILE, "id": "unexpected"}}):
            with self.subTest(body=body), self.assertRaises(service.ProfileLookupError):
                self.request(lambda r: httpx.Response(200, json=body))

    def test_missing_token(self):
        with patch.dict(os.environ, {"PROFILE_SERVICE_TOKEN": ""}), self.assertRaises(service.ProfileLookupError):
            self.request(lambda r: httpx.Response(200, json={"profile": PROFILE}))
