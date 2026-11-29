"""대화별 확정 지역 기록 (임시: 화면이 보관·서버가 다시 검사). LLM 없이 돈다."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from src.agents import welfare_retrieval_v3 as V
from src.retrieval import conversation_region as CR
from src.retrieval import region_rules as R

SID = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
REGION_KEYS = ["강원특별자치도|강릉시", "강원특별자치도|횡성군", "강원특별자치도|고성군", "경상남도|고성군"]
REGION_GN = {"kind": "region", "sido_name": "강원", "sigungu_name": "강릉시"}
GN = R.selection_from_request(REGION_GN)
HS = R.select_region("강원", "횡성군")
ASK_TURN = [{"role": "user", "content": "횡성 엄마가 밥을 못 챙겨 드세요. 도시락 되나요?"},
            {"role": "assistant", "content": "화면에서 고르신 지역은 강원특별자치도 강릉시인데, 말씀에는 강원특별자치도 횡성군이(가) 나와요. "
                                             "어느 지역 기준으로 찾아 드릴까요?"},
            {"role": "user", "content": "강원특별자치도 횡성군 기준"},
            {"role": "assistant", "content": "횡성군에는 식사배달사업이 있어요."}]


def hs_record(screen=GN, sid=SID):
    return CR.record(sid, ("강원특별자치도", "횡성군"), screen)


class FakeSearch:
    def __init__(self):
        self.calls = []

    def __call__(self, question, selection, **kwargs):
        self.calls.append((question, selection))
        return {"local": [], "national": [], "reference": [], "unverified": [], "info": {}}


def run_node(question, history, conv, region=REGION_GN):
    search = FakeSearch()
    node = V.make_grouped_retrieval_node(search, region_keys=lambda: REGION_KEYS)
    out = node({"question": question, "region": region, "history": history, "conversation_region": conv})
    return out, search


def state(raw, session=SID, screen=GN):
    return CR.read_client_state(raw, request_session_id=session, screen=screen)


class ReadClientStateTests(unittest.TestCase):
    def test_new_conversation_has_no_region(self):
        self.assertEqual(state(None, session=None), {"status": "known", "region": None, "reason": "new_session"})

    def test_missing_or_broken_record_is_unknown(self):
        self.assertEqual(state(None)["status"], "unknown")
        self.assertEqual(state("횡성")["reason"], "invalid")
        self.assertEqual(state({**hs_record(), "sido_name": "강원"})["reason"], "invalid")   # 정식 시도 이름만
        self.assertEqual(state({**hs_record(), "screen_kind": "region", "screen_sigungu": None})["reason"], "invalid")
        self.assertEqual(state({**hs_record(), "sido_name": None})["reason"], "invalid")      # 시도 없이 시군구만
        self.assertEqual(state({**hs_record(), "sigungu_name": "가" * 31})["reason"], "invalid")

    def test_record_of_another_conversation_is_not_used(self):
        self.assertEqual(state(hs_record(sid=OTHER))["reason"], "other_session")

    def test_stored_region_is_read(self):
        self.assertEqual(state(hs_record()), {"status": "known", "region": ("강원특별자치도", "횡성군"), "reason": "stored"})

    def test_screen_change_drops_the_region(self):
        other_screen = R.select_region("강원", "고성군")
        self.assertEqual(state(hs_record(), screen=other_screen), {"status": "known", "region": None, "reason": "screen_changed"})

    def test_none_and_nationwide_screens_are_different(self):
        record = CR.record(SID, ("강원특별자치도", "횡성군"), R.NO_REGION)
        self.assertEqual(state(record, screen=R.NO_REGION)["reason"], "stored")
        self.assertEqual(state(record, screen=R.NATIONWIDE)["reason"], "screen_changed")

    def test_empty_record_is_known(self):
        self.assertEqual(state(CR.record(SID, None, GN)), {"status": "known", "region": None, "reason": "empty"})


class NodeTests(unittest.TestCase):
    def test_stored_region_survives_without_history(self):
        # 대화 기록 창(메시지 8개)에서 지역을 고른 말이 밀려나도 기록으로 기억한다.
        out, search = run_node("그럼 신청은 어디서 해?", [], state(hs_record()))
        self.assertEqual(search.calls[0][1], HS)
        self.assertEqual(out["retrieval_result"]["conversation_region"]["region"], ("강원특별자치도", "횡성군"))

    def test_choosing_a_region_sets_it(self):
        out, search = run_node("강원특별자치도 횡성군 기준", ASK_TURN[:2], state(CR.record(SID, None, GN)))
        self.assertEqual(search.calls[0][1], HS)
        self.assertEqual(search.calls[0][0], ASK_TURN[0]["content"])   # 원래 질문으로 검색
        self.assertEqual(CR.finish(state(CR.record(SID, None, GN)), out["retrieval_result"], session_id=SID, screen=GN),
                         ("set", hs_record()))

    def test_empty_record_does_not_revive_old_answer_from_history(self):
        # clear 된 뒤에는 대화 글에 예전 답이 남아 있어도 되살리지 않는다.
        out, search = run_node("그럼 신청은 어디서 해?", ASK_TURN, state(CR.record(SID, None, GN)))
        self.assertEqual(search.calls[0][1], GN)
        self.assertIsNone(out["retrieval_result"]["conversation_region"]["region"])

    def test_lost_record_with_old_choice_in_history_asks_again(self):
        out, search = run_node("그럼 신청은 어디서 해?", ASK_TURN, state(None))
        self.assertEqual(search.calls, [])
        self.assertEqual(V.route_after_grouped_retrieval(out), "region_clarify")
        answer = V.region_clarify_node(out)
        self.assertIn("기록을 확인하지 못했어요", answer["answer"])
        self.assertIn("어느 지역 기준으로 찾아 드릴까요?", answer["answer"])
        self.assertEqual([c["label"] for c in answer["choices"]], ["강원특별자치도 횡성군 기준", "강원특별자치도 강릉시 기준"])
        self.assertEqual(CR.finish(state(None), out["retrieval_result"], session_id=SID, screen=GN),
                         ("clear", CR.record(SID, None, GN)))

    def test_answer_after_lost_question_sets_region_and_resumes_question(self):
        history = ASK_TURN + [{"role": "user", "content": "그럼 신청은 어디서 해?"},
                              {"role": "assistant", "content": "앞에서 고르신 지역(…) 기록을 확인하지 못했어요. … 어느 지역 기준으로 찾아 드릴까요?"}]
        out, search = run_node("강원특별자치도 횡성군 기준", history, state(CR.record(SID, None, GN)))
        self.assertEqual(search.calls[0], ("강원특별자치도 횡성군 그럼 신청은 어디서 해?", HS))   # 원래 질문 + 고른 지역
        self.assertEqual(out["retrieval_result"]["conversation_region"]["region"], ("강원특별자치도", "횡성군"))

    def assert_asks_again(self, out, search, labels):
        self.assertEqual(search.calls, [])
        answer = V.region_clarify_node(out)
        self.assertIn("기록을 확인하지 못했어요", answer["answer"])
        self.assertEqual([c["label"] for c in answer["choices"]], labels)
        self.assertIsNone(out["retrieval_result"]["conversation_region"]["region"])

    def test_lost_record_without_old_choice_asks_again(self):
        # 지역을 고른 대화까지 기록 창에서 밀려난 경우도 화면 지역으로 조용히 검색하지 않는다 (Codex 지적 1).
        out, search = run_node("그럼 신청은 어디서 해?", [], state(None))
        self.assert_asks_again(out, search, ["강원특별자치도 강릉시 기준"])
        self.assertIn("다른 지역이면", V.region_clarify_node(out)["answer"])

    def test_session_only_record_is_not_accepted_as_empty(self):
        # {session_id} 만 보내면 '고른 지역 없음'으로 통과시키지 않는다 (Codex 지적 2).
        conv = state({"session_id": SID})
        self.assertEqual(conv["reason"], "invalid")
        out, search = run_node("그럼 신청은 어디서 해?", [], conv)
        self.assert_asks_again(out, search, ["강원특별자치도 강릉시 기준"])

    def test_empty_record_with_bad_screen_is_not_accepted(self):
        self.assertEqual(state({**CR.record(SID, None, GN), "screen_kind": "region", "screen_sigungu": None})["reason"], "invalid")

    def test_stored_sigungu_missing_from_data_asks_again(self):
        # 데이터에 없는 시군구 기록은 버리고 화면 지역으로 검색하지 않는다 (Codex 지적 3).
        out, search = run_node("신청은 어디서 해?", [], state(CR.record(SID, ("강원특별자치도", "없는군"), GN)))
        self.assert_asks_again(out, search, ["강원특별자치도 강릉시 기준"])

    def test_lost_record_but_region_said_in_question_is_used(self):
        # 기록을 확인 못 해도 이번 질문에 지역을 직접 말했으면 묻지 않고 그 말대로 정한다.
        sido_only = {"kind": "region", "sido_name": "강원"}
        out, search = run_node("횡성인데 보청기 돼?", [], state(None, screen=R.selection_from_request(sido_only)),
                               region=sido_only)
        self.assertEqual(search.calls[0][1], HS)

    def test_lost_record_answer_to_conflict_question_is_used(self):
        out, search = run_node("강원특별자치도 횡성군 기준", ASK_TURN[:2], state(None))
        self.assertEqual(search.calls[0][1], HS)

    def test_refusal_clears_stored_region(self):
        history = [{"role": "user", "content": "고성 엄마 도시락 돼?"},
                   {"role": "assistant", "content": "화면에서 고르신 지역은 강원특별자치도 횡성군인데 … 어느 지역 기준으로 찾아 드릴까요?"}]
        out, search = run_node("모르겠어요", history, state(hs_record()))
        self.assertEqual(search.calls[0][1], GN)
        self.assertEqual(CR.finish(state(hs_record()), out["retrieval_result"], session_id=SID, screen=GN)[0], "clear")

    def test_conflict_question_keeps_stored_region(self):
        out, search = run_node("서울 사는 아들도 받을 수 있어?", [], state(hs_record()),
                               region=REGION_GN)
        self.assertEqual(search.calls, [])
        self.assertEqual(CR.finish(state(hs_record()), out["retrieval_result"], session_id=SID, screen=GN),
                         ("keep", hs_record()))

    def test_narrowing_by_question_is_stored_not_reread_from_history(self):
        sido_only = {"kind": "region", "sido_name": "강원"}
        screen = R.selection_from_request(sido_only)
        new = CR.read_client_state(None, request_session_id=None, screen=screen)
        out, search = run_node("횡성인데 보청기 돼?", [], new, region=sido_only)
        self.assertEqual(search.calls[0][1], HS)
        action, rec = CR.finish(new, out["retrieval_result"], session_id=SID, screen=screen)
        self.assertEqual(action, "set")
        later = CR.read_client_state(rec, request_session_id=SID, screen=screen)
        out, search = run_node("신청은 어디서 해?", [], later, region=sido_only)
        self.assertEqual(search.calls[0][1], HS)


class ReplayTests(unittest.TestCase):
    """평가 문항의 정해 둔 이전 대화에서 서버가 남겼을 기록을 LLM·검색 없이 다시 만든다."""

    def index(self):
        return V.region_index_loader(lambda: REGION_KEYS)()

    def test_no_history_is_a_new_conversation(self):
        self.assertEqual(V.replay_conversation_region([], REGION_GN, self.index()),
                         {"status": "known", "region": None, "reason": "new_session"})

    def test_narrowing_in_history_is_recorded(self):
        # V020: 화면은 강원도만, 이전 대화에서 "횡성인데" → 횡성군 기록
        sido_only = {"kind": "region", "sido_name": "강원특별자치도"}
        history = [{"role": "user", "content": "횡성인데 보청기 돼?"}, {"role": "assistant", "content": "횡성군에 보청기 지원이 있어요."}]
        conv = V.replay_conversation_region(history, sido_only, self.index())
        self.assertEqual(conv["region"], ("강원특별자치도", "횡성군"))
        out, search = run_node("어디 가서 신청해?", history, conv, region=sido_only)
        self.assertEqual(search.calls[0][1], HS)

    def test_choice_in_history_is_recorded(self):
        conv = V.replay_conversation_region(ASK_TURN, REGION_GN, self.index())
        self.assertEqual(conv["region"], ("강원특별자치도", "횡성군"))

    def test_refusal_in_history_leaves_no_region(self):
        history = ASK_TURN[:2] + [{"role": "user", "content": "모르겠어요"}, {"role": "assistant", "content": "강릉시 기준으로 안내했어요."}]
        conv = V.replay_conversation_region(history, REGION_GN, self.index())
        self.assertEqual((conv["status"], conv["region"]), ("known", None))

    def test_plain_history_in_screen_region_leaves_no_region(self):
        history = [{"role": "user", "content": "혼자 사는데 밥 갖다주는 데 없나?"}, {"role": "assistant", "content": "강릉시에 식사 배달이 있어요."}]
        conv = V.replay_conversation_region(history, REGION_GN, self.index())
        self.assertEqual((conv["status"], conv["region"]), ("known", None))


class FinishTests(unittest.TestCase):
    def test_no_search_keeps_record(self):
        self.assertEqual(CR.finish(state(hs_record()), None, session_id=SID, screen=GN), ("keep", hs_record()))

    def test_new_session_without_search_creates_empty_record(self):
        new = state(None, session=None)
        self.assertEqual(CR.finish(new, None, session_id=SID, screen=GN), ("clear", CR.record(SID, None, GN)))

    def test_unknown_without_search_stays_unknown(self):
        self.assertEqual(CR.finish(state(None), None, session_id=SID, screen=GN), ("keep", None))

    def test_screen_change_without_search_clears(self):
        screen = R.select_region("강원", "고성군")
        self.assertEqual(CR.finish(state(hs_record(), screen=screen), None, session_id=SID, screen=screen),
                         ("clear", CR.record(SID, None, screen)))


class AskWelfareTests(unittest.TestCase):
    """ask_welfare 가 기록을 검사해 그래프에 넘기고, 처리와 새 기록을 응답에 싣는지 본다."""

    def test_record_flows_through_memory_path(self):
        from src.agents import graph as G

        seen = {}

        class FakeGraph:
            def invoke(self, s):
                seen.update(s)
                return {"answer": "횡성군 안내", "answer_status": "success", "safety_status": "normal", "sources": [],
                        "retrieval_result": {"documents": [], "conversation_region": {"region": ("강원특별자치도", "횡성군")}}}

        with patch.object(G, "_default_graph", lambda mock: FakeGraph()), \
             patch("src.memory.session_manager.load_history", lambda sid, max_messages: []), \
             patch("src.memory.session_manager.save_exchange", lambda *a: None):
            out = G.ask_welfare("신청은 어디서 해?", SID, region=REGION_GN, conversation_region=hs_record(),
                                memory_enabled=True)
        self.assertEqual(seen["conversation_region"]["region"], ("강원특별자치도", "횡성군"))
        self.assertEqual(out["conversation_region_action"], "keep")
        self.assertEqual(out["conversation_region"], hs_record())

    def test_backend_schema_drops_unusable_record(self):
        try:
            from backend.src.schemas.chat import ChatRequest, ChatResponse
        except ImportError:
            self.skipTest("backend 의존성 없음")
        self.assertIsNone(ChatRequest(question="q", conversation_region="횡성").conversation_region)
        self.assertIsNone(ChatRequest(question="q", conversation_region={"x": "가" * 700}).conversation_region)
        self.assertEqual(ChatRequest(question="q", conversation_region=hs_record()).conversation_region, hs_record())
        ChatResponse(session_id=SID, answer="a", answer_status="success",
                     conversation_region_action="set", conversation_region=hs_record())


if __name__ == "__main__":
    unittest.main()
