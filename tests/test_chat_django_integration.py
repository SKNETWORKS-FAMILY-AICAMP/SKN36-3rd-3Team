"""Route tests: no running Django, databases, or LLM required."""
import unittest
from uuid import uuid4
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.src.api.chat import router
from backend.src.schemas.chat import ChatProfile
from backend.src.services.django_profile_client import ProfileLookupError


class ChatDjangoIntegrationTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.fetch = self.enterContext(patch("backend.src.api.chat.fetch_django_profile"))
        self.process = self.enterContext(patch("backend.src.api.chat.process_chat"))
        self.process.return_value = {"session_id": str(uuid4()), "answer": "test", "answer_status": "success"}
        self.key = "a" * 32

    def send(self, body=None, cookie=True):
        return self.client.post("/api/chat", json={"question": "test", **(body or {})},
                                headers={"Cookie": f"sessionid={self.key}"} if cookie else {})

    def test_django_profile_wins(self):
        profile = ChatProfile(household="alone", household_size=1)
        self.fetch.return_value = profile
        session_id = str(uuid4())   # 이 브라우저가 만든 대화가 아니므로 서버는 새 대화 ID 로 바꾼다 (BUG-SEC-01)
        response = self.send({"profile": {"household": "with_family"}, "session_id": session_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["profile_status"], "loaded")
        self.fetch.assert_called_once_with(self.key)
        self.assertIs(self.process.call_args.kwargs["profile"], profile)
        self.assertIsNone(self.process.call_args.kwargs["session_id"])

    def test_no_cookie_ignores_body(self):
        self.fetch.return_value = None
        self.assertEqual(self.send({"profile": {"household": "alone"}}, cookie=False).status_code, 200)
        self.fetch.assert_called_once_with(None)
        self.assertIsNone(self.process.call_args.kwargs["profile"])

    def test_no_profile_ignores_body(self):
        self.fetch.return_value = None
        self.assertEqual(self.send({"profile": {"household": "alone"}}).status_code, 200)
        self.assertIsNone(self.process.call_args.kwargs["profile"])

    def test_lookup_error_ignores_body(self):
        self.fetch.side_effect = ProfileLookupError("unavailable")
        self.assertEqual(self.send({"profile": {"household": "alone"}}).status_code, 200)
        self.assertIsNone(self.process.call_args.kwargs["profile"])

    def test_region_preserved(self):
        self.fetch.return_value = None
        record = {"sido_name": "서울특별시"}
        self.assertEqual(self.send({"region": {"kind": "region", "sido_name": "서울특별시"}, "conversation_region": record}).status_code, 200)
        args = self.process.call_args.kwargs
        self.assertEqual(args["region"].sido_name, "서울특별시")
        self.assertEqual(args["conversation_region"], record)

    def test_opt_out_skips_lookup_and_ignores_body(self):
        self.fetch.return_value = ChatProfile(household="alone")
        response = self.send({"use_saved_profile": False, "profile": {"household": "with_family"}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["profile_status"], "disabled")
        self.fetch.assert_not_called()
        self.assertIsNone(self.process.call_args.kwargs["profile"])

    def test_urgent_skips_lookup_even_when_service_fails(self):
        self.fetch.side_effect = ProfileLookupError("unavailable")
        self.process.return_value.update(safety_status="urgent", answer_status="safety_response")
        for question in ("죽고 싶어요", "숨이 안 쉬어져요", "보이스피싱 전화가 왔어요"):
            with self.subTest(question=question):
                response = self.send({"question": question})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["profile_status"], "skipped_safety")
                self.assertEqual(response.json()["answer_status"], "safety_response")
                self.fetch.assert_not_called()
                self.assertIsNone(self.process.call_args.kwargs["profile"])

    def test_unavailable_status(self):
        self.fetch.side_effect = ProfileLookupError("unavailable")
        response = self.send()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["profile_status"], "unavailable")

    def test_not_found_status(self):
        self.fetch.return_value = None
        response = self.send()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["profile_status"], "not_found")

    def test_distress_keeps_lookup(self):
        self.fetch.return_value = None
        response = self.send({"question": "너무 외로워요"})
        self.assertEqual(response.status_code, 200)
        self.fetch.assert_called_once_with(self.key)
        self.assertEqual(response.json()["profile_status"], "not_found")
