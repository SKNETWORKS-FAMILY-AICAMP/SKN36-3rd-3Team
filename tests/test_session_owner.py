"""BUG-SEC-01 (TC17): 대화 ID 만 아는 다른 브라우저는 남의 대화를 잇거나 읽거나 지울 수 없다. DB·LLM 없이 돈다."""
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.src.api.chat import router as chat_router
from backend.src.api.sessions import router as sessions_router
from backend.src.services import session_owner as S


def _app():
    app = FastAPI()
    app.include_router(chat_router)
    app.include_router(sessions_router)
    return app


class SessionOwnerUnitTests(unittest.TestCase):
    def test_only_the_minting_owner_owns_the_session(self):
        a, b = S.new_owner(), S.new_owner()
        sid = S.mint_session_id(a)
        self.assertTrue(S.owns(a, sid))
        self.assertTrue(S.owns(a, str(sid)))
        self.assertFalse(S.owns(b, sid))
        self.assertFalse(S.owns(None, sid))
        self.assertFalse(S.owns(a, uuid4()))          # 서버가 만들지 않은 ID
        self.assertFalse(S.owns(a, "not-a-uuid"))

    def test_bad_cookie_is_not_an_owner(self):
        for value in (None, "", "short", "a" * 31, "a" * 65, "x" * 31 + "!", 123):
            self.assertIsNone(S.read_owner(value))
        self.assertEqual(S.read_owner("a" * 32), "a" * 32)

    def test_changing_the_secret_revokes_old_sessions(self):
        owner = S.new_owner()
        with patch.dict("os.environ", {"CHAT_SESSION_SECRET": "one"}):
            sid = S.mint_session_id(owner)
            self.assertTrue(S.owns(owner, sid))
        with patch.dict("os.environ", {"CHAT_SESSION_SECRET": "two"}):
            self.assertFalse(S.owns(owner, sid))


class SessionOwnerRouteTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("backend.src.api.chat.fetch_django_profile", return_value=None))
        self.process = self.enterContext(patch("backend.src.api.chat.process_chat"))
        self.process.side_effect = lambda **kw: {      # 실제 서버처럼: 이어 가는 대화 ID, 없으면 새 대화용 ID
            "session_id": str(kw["session_id"] or kw["new_session_id"]), "answer": "ok", "answer_status": "success"}
        self.history = self.enterContext(
            patch("backend.src.api.sessions.get_session_history", return_value=[{"role": "user", "content": "q"}]))
        self.remove = self.enterContext(patch("backend.src.api.sessions.remove_session", return_value=True))
        self.a, self.b = TestClient(_app()), TestClient(_app())   # 브라우저 A, B (쿠키 저장소가 따로)
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)

    def ask(self, client, **body):
        return client.post("/api/chat", json={"question": "틀니 지원 있어?", **body})

    def test_first_chat_sets_httponly_owner_cookie_and_server_made_id(self):
        r = self.ask(self.a)
        self.assertEqual(r.status_code, 200)
        cookie = r.headers["set-cookie"]
        self.assertIn(S.OWNER_COOKIE + "=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("samesite=lax", cookie.lower())
        self.assertTrue(S.owns(self.a.cookies.get(S.OWNER_COOKIE), r.json()["session_id"]))

    def test_owner_continues_the_same_conversation(self):
        sid = self.ask(self.a).json()["session_id"]
        r = self.ask(self.a, session_id=sid)
        self.assertEqual(r.json()["session_id"], sid)
        self.assertNotIn("set-cookie", r.headers)                 # 쿠키는 처음 한 번만 준다

    def test_other_browser_cannot_continue_someone_elses_conversation(self):
        sid = self.ask(self.a).json()["session_id"]
        r = self.ask(self.b, session_id=sid)
        self.assertEqual(r.status_code, 200)
        self.assertNotEqual(r.json()["session_id"], sid)           # A 의 기록을 읽지 않는 새 대화
        self.assertIsNone(self.process.call_args.kwargs["session_id"])

    def test_other_browser_cannot_read_or_delete(self):
        sid = self.ask(self.a).json()["session_id"]
        self.ask(self.b)                                           # B 도 자기 쿠키는 있다
        nobody = TestClient(_app())                                # 쿠키가 없는 요청
        self.addCleanup(nobody.close)
        for client in (self.b, nobody):
            self.assertEqual(client.get(f"/api/sessions/{sid}/history").status_code, 403)
            self.assertEqual(client.delete(f"/api/sessions/{sid}").status_code, 403)
        self.history.assert_not_called()                           # DB 를 보기 전에 막는다
        self.remove.assert_not_called()

    def test_owner_can_read_and_delete_own_conversation(self):
        sid = self.ask(self.a).json()["session_id"]
        r = self.a.get(f"/api/sessions/{sid}/history")
        self.assertEqual((r.status_code, len(r.json()["messages"])), (200, 1))
        self.assertEqual(self.a.delete(f"/api/sessions/{sid}").status_code, 200)

    def test_forged_cookie_value_is_rejected(self):
        sid = self.ask(self.a).json()["session_id"]
        forged = TestClient(_app(), cookies={S.OWNER_COOKIE: "z" * 43})
        self.addCleanup(forged.close)
        self.assertEqual(forged.get(f"/api/sessions/{sid}/history").status_code, 403)

    def test_https_behind_proxy_marks_cookie_secure(self):
        r = self.a.post("/api/chat", json={"question": "q"}, headers={"X-Forwarded-Proto": "https"})
        self.assertIn("secure", r.headers["set-cookie"].lower())


if __name__ == "__main__":
    unittest.main()
