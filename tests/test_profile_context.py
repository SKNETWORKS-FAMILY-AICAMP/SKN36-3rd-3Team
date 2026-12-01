"""'우리 집 정보' 규칙 시험 (LLM·DB 없이)."""
import datetime as dt
import json
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.src.schemas.chat import ChatProfile, ChatRequest
from src.agents import profile_context as P
from src.agents import welfare_retrieval_v3 as V
from tests.test_chat_v3 import FakeSearch, REGION_KEYS

PROFILE = {"household": "alone", "household_size": 1, "birth_year": 1950, "income_statuses": ["basic_pension", "near_poverty"]}


class ScopeTests(unittest.TestCase):
    def test_other_person_self_and_unspecified(self):
        self.assertEqual(P.profile_scope("엄마가 혼자 사시는데 밥 갖다주는 데 있어?"), P.OTHER)
        self.assertEqual(P.profile_scope("남편이 치매 같아요"), P.OTHER)
        self.assertEqual(P.profile_scope("나는 혼자 사는데 밥 챙겨 먹기 힘들어"), P.SELF)
        self.assertEqual(P.profile_scope("제가 받을 수 있는 거 있어요?"), P.SELF)
        self.assertEqual(P.profile_scope("보일러가 고장 났어"), P.UNSPECIFIED)
        self.assertEqual(P.profile_scope("제도 알려 줘"), P.UNSPECIFIED)   # '제도'의 '제'는 본인 말이 아님

    def test_follow_up_keeps_previous_person(self):
        history = [{"role": "user", "content": "어머니가 혼자 사세요. 식사 배달 있나요?"}, {"role": "assistant", "content": "…"}]
        self.assertEqual(P.profile_scope("그럼 신청은 어디서 해?", history), P.OTHER)
        # Codex 검토: '전세'·'전기'의 '전', '난방'의 '난'을 본인 말로 읽지 않기
        for q in ("전세 지원 있어?", "전기요금 감면은?", "난방비 지원 있어?"):
            with self.subTest(q=q):
                self.assertEqual(P.profile_scope(q, history), P.OTHER)
                self.assertEqual(P.profile_scope(q), P.UNSPECIFIED)
        # 지역 답변·짧은 후속 질문이 끼어도 어머니 이야기 문맥 유지
        longer = history + [{"role": "user", "content": "횡성군이요"}, {"role": "assistant", "content": "…"},
                            {"role": "user", "content": "그건 얼마야?"}, {"role": "assistant", "content": "…"}]
        self.assertEqual(P.profile_scope("신청은 어디서 해?", longer), P.OTHER)


class FactsAndGuidanceTests(unittest.TestCase):
    def test_facts_are_plain_and_hedged(self):
        facts = P.profile_facts(PROFILE, today=dt.date(2026, 11, 29))
        self.assertIn("함께 사는 형태: 혼자 삶", facts)
        self.assertNotIn("조손", " ".join(P.profile_facts({"household": "with_grandchild"})))
        self.assertTrue(any("가구원 수' 기준" in f and "다를 수 있음" in f for f in facts))
        self.assertTrue(any("약 76세" in f for f in facts))
        self.assertTrue(any("기초연금 받음" in f and "차상위계층" in f for f in facts))

    def test_bad_values_are_ignored(self):
        self.assertEqual(P.profile_facts({"household": "castle", "household_size": 0, "birth_year": True, "income_statuses": ["rich"]}), [])
        self.assertEqual(P.profile_facts(None), [])

    def test_other_person_gets_nothing(self):
        self.assertIsNone(P.answer_profile_guidance(PROFILE, P.OTHER))

    def test_self_and_unspecified_wording(self):
        self.assertIn("다시 묻지 마세요", P.answer_profile_guidance(PROFILE, P.SELF))
        self.assertIn("본인 기준이라면", P.answer_profile_guidance(PROFILE, P.UNSPECIFIED))
        text = P.answer_profile_guidance(PROFILE, P.SELF)
        self.assertIn("이미 ○○를 받고 계신다고", text)
        self.assertIn("단정하지 말고", text)
        self.assertIn("금액을 계산하지 마세요", text)


class IsolationTests(unittest.TestCase):
    def test_profile_never_changes_search_query(self):
        search = FakeSearch()
        node = V.make_grouped_retrieval_node(search, region_keys=lambda: REGION_KEYS)
        node({"question": "보일러가 고장 났어", "region": None, "history": [], "profile": PROFILE})
        self.assertEqual(search.calls[0][0], "보일러가 고장 났어")

    def test_intent_stage_never_sees_profile(self):
        """의도 확인 LLM 이 검색어를 만들기 때문에 가구 정보를 아예 넘기지 않는다 (Codex 검토)."""
        from src.agents import intent_check
        seen = []

        def fake_llm(system, user):
            seen.append(user)
            return '{"intent": "search", "search_query": "보일러 수리 지원", "clarification_question": ""}'

        with patch.object(intent_check, "call_llm", fake_llm):
            out = intent_check.make_intent_node()({"question": "보일러가 고장 났어", "history": [], "region": None, "profile": PROFILE})
        self.assertEqual(out["search_query"], "보일러 수리 지원")
        for word in ("우리 집", "혼자 삶", "1950", "기초연금", "user_profile"):
            self.assertNotIn(word, seen[0])


class SchemaTests(unittest.TestCase):
    def test_profile_schema_limits(self):
        ChatProfile(**PROFILE)
        for bad in ({"household": "castle"}, {"household_size": 0}, {"birth_year": 1800}, {"income_statuses": ["rich"]}, {"name": "홍길동"},
                    {"birth_year": 2099}, {"household": "alone", "household_size": 4}, {"household": "elderly_couple", "household_size": 3},
                    {"household": "with_family", "household_size": 1}, {"income_statuses": ["basic_pension", "none"]},
                    {"income_statuses": ["near_poverty", "unknown"]}, {"income_statuses": ["near_poverty", "near_poverty"]}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                ChatProfile(**bad)
        self.assertIsNone(ChatRequest(question="q").profile)


if __name__ == "__main__":
    unittest.main()
