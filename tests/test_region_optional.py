"""지역 선택 없이 질문 (2026-11-29 사용자 요청) — '지역 고르기' 안내를 언제 붙이는지 (LLM·DB 없이)."""
import unittest

from src.agents import welfare_retrieval_v3 as V
from tests.test_chat_v3 import FakeSearch, REGION_KEYS


def run_node(question, region=None, history=None):
    node = V.make_grouped_retrieval_node(FakeSearch(), region_keys=lambda: REGION_KEYS)
    return node({"question": question, "region": region, "history": history or []})


def with_status(out, status="success", **extra):
    return {**out, "answer_status": status, "safety_status": "normal", **extra}


class RegionHintTests(unittest.TestCase):
    def test_no_region_anywhere_gets_hint(self):
        out = run_node("밥 갖다주는 데 없나?")
        self.assertEqual(out["retrieval_result"]["selection"]["kind"], "none")
        self.assertTrue(V.region_hint_needed(with_status(out)))
        self.assertTrue(V.region_hint_needed(with_status(out, "no_evidence")))   # 안내서도 못 찾았을 때도

    def test_region_read_from_question_gets_no_hint(self):
        out = run_node("횡성군 사는데 밥 갖다주는 데 없나?")
        self.assertEqual(out["retrieval_result"]["selection"]["kind"], "region")
        self.assertFalse(V.region_hint_needed(with_status(out)))

    def test_ambiguous_name_asks_instead_of_hint(self):
        out = run_node("고성 사는데 밥 갖다주는 데 없나?")   # 강원 고성군 / 경남 고성군
        self.assertEqual(V.route_after_grouped_retrieval(out), "region_clarify")
        asked = {**out, **V.region_clarify_node(out), "safety_status": "normal"}
        self.assertTrue(asked.get("choices"))
        self.assertFalse(V.region_hint_needed(asked))

    def test_explicit_nationwide_and_selected_region_get_no_hint(self):
        for region in ({"kind": "nationwide"}, {"kind": "region", "sido_name": "강원", "sigungu_name": "횡성군"}):
            with self.subTest(region=region):
                self.assertFalse(V.region_hint_needed(with_status(run_node("밥 갖다주는 데 없나?", region))))

    def test_no_hint_for_urgent_error_or_clarify(self):
        out = run_node("밥 갖다주는 데 없나?")
        self.assertFalse(V.region_hint_needed({**with_status(out), "safety_status": "urgent"}))
        self.assertFalse(V.region_hint_needed(with_status(out, "error")))
        self.assertFalse(V.region_hint_needed(with_status(out, "safety_response")))
        self.assertFalse(V.region_hint_needed(with_status(out, choices=["1. 강원 고성군"])))
        self.assertFalse(V.region_hint_needed({"answer_status": "no_evidence", "safety_status": "normal"}))  # 의도 확인 단계(검색 전)

    def test_spoken_region_after_hint_resumes_original_question(self):
        """식사 질문 → (지역 없이 답 + 안내) → '횡성군이요' → 횡성 기준으로 원래 식사 질문을 다시 찾음 (Codex 검토)."""
        history = [{"role": "user", "content": "밥 갖다주는 데 없나?"},
                   {"role": "assistant", "content": "안내서에 따르면 …\n\n" + V.REGION_HINT_NOTICE}]
        for reply in ("횡성군이요", "강원 횡성 기준으로요", "횡성군에 살아요"):
            with self.subTest(reply=reply):
                search = FakeSearch()
                node = V.make_grouped_retrieval_node(search, region_keys=lambda: REGION_KEYS)
                out = node({"question": reply, "region": None, "history": history})
                self.assertEqual(out["retrieval_result"]["selection"]["sigungu"], "횡성군")
                self.assertIn("밥", search.calls[0][0])   # 원래 질문으로 검색
                # 의도 확인 단계도 원래 질문으로 바로 검색하게 넘긴다
                wrapped = V.wrap_intent_for_region_answers(lambda s: {"intent": "unclear"}, lambda: REGION_KEYS)
                self.assertEqual(wrapped({"question": reply, "region": None, "history": history})["search_query"], "밥 갖다주는 데 없나?")

    def test_short_new_topics_after_hint_are_not_region_answers(self):
        history = [{"role": "user", "content": "밥 갖다주는 데 없나?"},
                   {"role": "assistant", "content": "…\n\n" + V.REGION_HINT_NOTICE}]
        for q, word in (("횡성 틀니", "틀니"), ("횡성 약값", "약값"), ("횡성 치매", "치매")):
            with self.subTest(q=q):
                search = FakeSearch()
                V.make_grouped_retrieval_node(search, region_keys=lambda: REGION_KEYS)({"question": q, "region": None, "history": history})
                self.assertIn(word, search.calls[0][0])
                self.assertNotIn("밥 갖다주는", search.calls[0][0])

    def test_new_question_with_region_after_hint_is_not_a_region_answer(self):
        history = [{"role": "user", "content": "밥 갖다주는 데 없나?"},
                   {"role": "assistant", "content": "…\n\n" + V.REGION_HINT_NOTICE}]
        search = FakeSearch()
        node = V.make_grouped_retrieval_node(search, region_keys=lambda: REGION_KEYS)
        out = node({"question": "횡성 보청기도 있어?", "region": None, "history": history})
        self.assertEqual(out["retrieval_result"]["selection"]["sigungu"], "횡성군")
        self.assertIn("보청기", search.calls[0][0])   # 새 질문으로 검색 (원래 식사 질문으로 되돌아가지 않음)
        self.assertNotIn("밥 갖다주는", search.calls[0][0])
        wrapped = V.wrap_intent_for_region_answers(lambda s: {"intent": "passthrough"}, lambda: REGION_KEYS)
        self.assertEqual(wrapped({"question": "횡성 보청기도 있어?", "region": None, "history": history}), {"intent": "passthrough"})

    def test_notice_has_no_region_name(self):
        # 대화 기록에 저장돼도 다음 차례에 지역으로 읽히지 않아야 함
        self.assertNotIn("광주", V.REGION_HINT_NOTICE)
        self.assertIn("시·군·구", V.REGION_HINT_NOTICE)


if __name__ == "__main__":
    unittest.main()


class IntentRegionGuidanceTests(unittest.TestCase):
    def test_no_region_guidance_does_not_invite_region_questions(self):
        from src.agents.region_context import intent_region_guidance as region_guidance
        for region in (None, {"kind": "nationwide"}):
            text = region_guidance(region)
            self.assertIn("clarify 하지 말고", text)
            self.assertNotIn("지역을 질문할 수 있습니다", text)
        self.assertIn("다시 묻지 마세요", region_guidance({"kind": "region", "sido_name": "강원특별자치도", "sigungu_name": "횡성군"}))
