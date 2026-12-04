"""4차(v3) 채팅 연결(B3) 테스트. 가짜 검색·가짜 LLM 으로 돈다 (DB·API 없이)."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from src.agents import welfare_retrieval_v3 as V
from src.agents.intent_check import classify_intent as ORIGINAL_CLASSIFY
from src.agents.evidence_check import EVIDENCE_PROMPT, EVIDENCE_PROMPT_V3, make_evidence_node
from src.retrieval import region_rules as R
from src.retrieval.config import RetrievalConfigError

HS = "강원특별자치도|횡성군"
REGION = {"kind": "region", "sido_name": "강원", "sigungu_name": "횡성군"}
REGION_GN = {"kind": "region", "sido_name": "강원", "sigungu_name": "강릉시"}


def doc(name, group, *, kind="policy", keys=(HS,), score=0.5):
    pid = f"local:{name}" if kind == "policy" else name
    return {
        "id": f"uuid-{name}", "chunk_id": f"{name}::1", "parent_id": pid, "record_type": kind,
        "policy_id": pid if kind == "policy" else None, "section_id": pid if kind == "guideline" else None,
        "text": f"{name} 사업 본문 내용입니다", "score": score, "title": f"제목-{name}", "source_url": None,
        "metadata": {"record_type": kind, "applies_to_keys": list(keys),
                     "scope_status": ("candidate" if keys else "unknown") if kind == "policy" else None},
        "evidence_group": group, "region_keys": list(keys),
    }


LOCAL = [doc("식사배달", "local"), doc("난임의료비", "local"), doc("봉양수당", "local")]
NATIONAL = [doc("sec-급식", "national", kind="guideline", keys=("national",)), doc("sec-돌봄", "national", kind="guideline", keys=("national",))]
UNVERIFIED = [doc("미상자료", "unverified", keys=())]
REFERENCE = [doc("부산보청기", "reference", keys=("부산광역시|기장군",))]


class FakeSearch:
    def __init__(self):
        self.calls = []

    def __call__(self, question, selection, **kwargs):
        self.calls.append((question, selection, kwargs))
        out = {"local": [], "national": list(NATIONAL), "unverified": [], "reference": [],
               "info": {"returned": {}, "dropped": {}, "short": []}}
        if selection.kind in ("region", "sido_only"):
            out["local"], out["unverified"] = list(LOCAL), list(UNVERIFIED)
        if selection.kind == "nationwide":
            out["reference"] = list(REFERENCE)
        return out


class FakeLLM:
    """근거 검사 호출에는 정해 둔 판정을, 답변 호출에는 고정 문장을 돌려주고 받은 프롬프트를 남긴다."""

    def __init__(self, judgement):
        self.judgement, self.evidence_calls, self.answer_prompts = judgement, [], []

    def __call__(self, system_text, user_text):
        if "근거 검증기" in system_text:
            payload = json.loads(user_text)
            self.evidence_calls.append((system_text, payload))
            if isinstance(self.judgement, Exception):
                raise self.judgement
            if isinstance(self.judgement, str):
                return self.judgement
            judgement = dict(self.judgement)
            if "relevant" in judgement:   # 줄임 표기 judged(verdict, [번호]) 를 문서별 판단 형식으로 펼친다
                judgement = expand(judgement, [d["text"] for d in payload["documents"]])
            return json.dumps(judgement, ensure_ascii=False)
        self.answer_prompts.append(user_text)
        return "안내 드릴게요."


def judged(verdict, relevant, reason="확인"):
    """테스트용 줄임 표기. FakeLLM 이 받은 문서 수에 맞춰 문서별 판단 형식으로 펼친다."""
    return {"verdict": verdict, "reason": reason, "relevant": relevant}


def expand(short, texts):
    """줄임 표기를 실제 형식으로: 관련 문서는 본문 앞부분을 근거 문장으로 인용한다."""
    rel = set(short["relevant"])
    return {"verdict": short["verdict"], "reason": short["reason"], "documents": [
        {"no": i, "relevant": i in rel, "why": "요구에 답함" if i in rel else "", "quote": text if i in rel else ""}
        for i, text in enumerate(texts, 1)]}


TEXTS = ["가나다 식사 배달 사업 본문 내용입니다", "나라마 난임 의료비 본문 내용입니다", "다라바 보청기 지원 본문 내용입니다",
         "라마바 전국 급식 안내 내용입니다", "마바사 돌봄 안내 내용입니다"]


def full(verdict, relevant, **overrides):
    out = expand(judged(verdict, relevant), TEXTS)
    out.update(overrides)
    return out


class QuoteCheckTests(unittest.TestCase):
    """인용 확인: 안내서 표의 칸 표시와 괄호 속 덧붙임 때문에 맞는 문서가 빠지지 않게 (2026-11-29 실측 사례)."""

    TABLE = "- 행 2\n  - 열 3  안부확인 서비스\n  - 열 4  전화, 방문, AI･디지털 안부확인\n- 행 3\n  - 열 3  생활안전 서비스"
    PAREN = "Ⅰ 내용 에너지 소외계층을 대상으로 전기, 도시가스, 등유 등을 구입할 수 있는 전자바우처(가구당 평균 367,000원) 지원"

    def test_quote_across_table_cells_matches(self):
        self.assertEqual(V.quote_check("안부확인 서비스 - 전화, 방문, AI･디지털 안부확인", self.TABLE), "exact")
        self.assertEqual(V.quote_check("열 3 안부확인 서비스 - 열 4 전화, 방문", self.TABLE), "exact")   # 칸 표시까지 그대로 옮겨도 인정

    def test_quote_without_parenthetical_is_kept_but_marked(self):
        # 괄호 속을 빼고 인용하면 문서는 관련 후보로 두되 '정확한 인용'으로 치지 않는다.
        self.assertEqual(V.quote_check("등유 등을 구입할 수 있는 전자바우처 지원", self.PAREN), "paren_omitted")
        self.assertEqual(V.quote_check("전자바우처(가구당 평균 367,000원) 지원", self.PAREN), "exact")
        verified, _ = V.quote_parts("등유 등을 구입할 수 있는 전자바우처 지원", self.PAREN)
        self.assertEqual(verified, ["등유 등을 구입할 수 있는 전자바우처(가구당 평균 367,000원) 지원"])   # 근거에는 괄호까지

    def test_short_quote_does_not_pass_by_restoring_the_parenthetical(self):
        # Codex 재현: 실제 인용은 5글자인데 괄호 조건을 복원해 길어진 원문으로 10글자 기준을 넘으면 안 된다.
        text = "어르신(기초생활수급자 및 차상위계층에 한함)에게 식사를 배달합니다"
        self.assertEqual(V.quote_check("어르신에게", text), "missing")
        self.assertEqual(V.quote_check("어르신에게 식사를 배달합니다", text), "paren_omitted")

    def test_labelled_or_stitched_quote_is_checked_by_clauses(self):
        # 실측(L014): 판정 LLM 이 '지원 내용:' 이름표를 붙이고 원문 중간을 건너뛰어 앞뒤를 이었다.
        text = ("지원 내용: - 수급자(일반재가) 및 차상위 : 1,500가구 년1회 20만원→ (변경) 국민기초생활보장 수급자 및 차상위계층 확인, "
                "냉·난방 취약가구 : 1,000가구 년 2회 총 30만원\n신청 방법: 읍면동 추천 · 신청 → 부서 검증 후 대상자 선정.")
        quote = "지원 내용: 국민기초생활보장 수급자 및 차상위계층 확인, 냉·난방 취약가구 : 1,000가구 년 2회 총 30만원"
        self.assertEqual(V.quote_check(quote, text), "exact")
        verified, _ = V.quote_parts(quote, text)
        self.assertIn("국민기초생활보장 수급자 및 차상위계층 확인, 냉·난방 취약가구", verified)   # 구절마다 따로 남아 이어 붙인 티가 남음

    def test_one_shared_boilerplate_clause_is_not_enough(self):
        # 목차 경로·장 머리말 같은 공통 구절 하나만 맞고 나머지가 다른 문서의 말이면 확인하지 않는다.
        text = "목차: 09 보훈대상자 지원 > 본인이나 가족이 보훈대상자일 때\n보훈 의료 지원 내용입니다."
        quote = "09 보훈대상자 지원 > 본인이나 가족이 보훈대상자일 때 - 노인 무료 틀니 시술비 전액 지원 및 사후관리"
        self.assertEqual(V.quote_check(quote, text), "missing")

    def test_short_added_clause_is_kept_as_unverified(self):
        # Codex 재현: 원문에 없는 짧은 덧붙임('- 무료')이 버려져 정확한 인용으로 통과하면 안 된다.
        text = "지원 내용: 거동이 불편한 어르신에게 식사 배달 서비스를 지원합니다\n신청 방법: 주민센터 방문"
        quote = "지원 내용: 거동이 불편한 어르신에게 식사 배달 서비스를 지원합니다 - 무료"
        self.assertEqual(V.quote_check(quote, text), "partial")
        _, unverified = V.quote_parts(quote, text)
        self.assertIn("무료", unverified)

    def test_omitted_conditions_are_restored_in_the_saved_quote(self):
        # Codex 재현: 나이·소득·제외 조건이 괄호에 있을 때 조건을 뺀 인용이 근거로 남으면 안 된다.
        cases = [
            ("식사 배달은 어르신(차상위계층에 한함)에게 주 2회 제공합니다", "식사 배달은 어르신에게 주 2회 제공합니다", "(차상위계층에 한함)"),
            ("보청기 구입비를 어르신(만 65세 이상)께 최대 50만원 지원", "보청기 구입비를 어르신께 최대 50만원 지원", "(만 65세 이상)"),
            ("난방비를 저소득 가구(중위소득 50% 이하)에 지원합니다", "난방비를 저소득 가구에 지원합니다", "(중위소득 50% 이하)"),
            ("도시락을 홀로 사는 어르신(시설 입소자 제외)에게 배달", "도시락을 홀로 사는 어르신에게 배달", "(시설 입소자 제외)"),
        ]
        for text, quote, condition in cases:
            with self.subTest(condition=condition):
                parsed = {"verdict": "sufficient", "reason": "r",
                          "documents": [{"no": 1, "relevant": True, "why": "요구에 답함", "quote": quote}]}
                _, _, relevant, details = V.parse_relevance(parsed, [text])
                self.assertEqual(relevant, [1])                                   # 문서는 관련 후보로 남는다
                self.assertIn(condition, details[1]["quote"])                    # 근거에는 괄호 조건이 들어간다
                self.assertTrue(details[1]["quote_parenthetical_omitted"])       # 생략했다는 기록

    def test_made_up_or_added_words_still_fail(self):
        self.assertEqual(V.quote_check("안부확인 서비스 - 매일 도시락을 무료로 배달", self.TABLE), "missing")
        self.assertEqual(V.quote_check("안부확인 서비스 - 전화, 방문, 무료 간병 지원", self.TABLE), "missing")
        self.assertEqual(V.quote_check("전자바우처(가구당 평균 500,000원) 지원", self.PAREN), "missing")   # 괄호 속을 바꿔 쓰면 안 됨


class RelevanceParsingTests(unittest.TestCase):
    def test_accepts_consistent_judgements(self):
        verdict, reason, relevant, details = V.parse_relevance(full("sufficient", [3, 1]), TEXTS)
        self.assertEqual((verdict, reason, relevant), ("sufficient", "확인", [1, 3]))
        self.assertEqual(details[1]["why"], "요구에 답함")
        self.assertEqual(V.parse_relevance(full("insufficient", []), TEXTS)[2], [])

    def test_rejects_contradictions_and_bad_shapes(self):
        missing = full("sufficient", [1]); missing["documents"] = missing["documents"][:4]
        dup = full("sufficient", [1]); dup["documents"][4]["no"] = 1
        as_text = full("sufficient", [1]); as_text["documents"][0]["no"] = "1"
        not_bool = full("sufficient", [1]); not_bool["documents"][0]["relevant"] = "yes"
        no_quote = full("sufficient", [1]); no_quote["documents"][0]["quote"] = ""
        bad = {
            "관련 문서 없이 sufficient": full("sufficient", []), "관련 문서 없이 partial": full("partial", []),
            "uncertain 인데 관련 문서": full("uncertain", [1]), "insufficient 인데 관련 문서": full("insufficient", [2]),
            "번호 빠짐": missing, "번호 중복": dup, "번호가 글자": as_text, "relevant 가 글자": not_bool,
            "모르는 verdict": full("maybe", [1]), "예전 형식(relevant 번호 목록)": judged("sufficient", [1]),
            "documents 가 목록 아님": full("sufficient", [1], documents="1"),
            "근거 문장을 하나도 확인 못함": no_quote,
        }
        for name, parsed in bad.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                V.parse_relevance(parsed, TEXTS)

    def test_relevant_document_without_its_quote_is_dropped_and_recorded(self):
        parsed = full("partial", [1, 2])
        parsed["documents"][1]["quote"] = "식사 배달 사업 본문입니다"   # 2번 문서(난임 의료비)에 없는 문장
        verdict, _, relevant, details = V.parse_relevance(parsed, TEXTS)
        self.assertEqual((verdict, relevant), ("partial", [1]))
        self.assertEqual(details[2]["dropped"], "quote_not_in_document")

    def test_quote_made_of_real_fragments_is_accepted(self):
        text = "사업 개요: 결식 우려 어르신께 식사를 드립니다\n선정 기준: 저소득\n지원 내용: 주2회 도시락 또는 반찬 배달\n‑ 기타 독거노인 등"
        # 줄을 건너뛰어 이어 붙이거나 "..." 로 줄인 인용, 목록 기호가 빠진 인용은 받아들인다
        self.assertTrue(V.quote_in_document("결식 우려 어르신께 식사를 드립니다\n지원 내용: 주2회 도시락 또는 반찬 배달", text))
        self.assertTrue(V.quote_in_document("사업 개요: 결식 우려 ... 주2회 도시락 또는 반찬 배달", text))
        self.assertTrue(V.quote_in_document("주2회 도시락 또는 반찬 배달 기타 독거노인 등", text))
        # 10글자 이상 조각이 문서에 그대로 있으면 일부가 바뀌어도 인정하되 partial 로 구분하고,
        # 문서에 없는 조각("매일 아침 배달")은 검증된 인용에서 뺀다
        self.assertEqual(V.quote_check("결식 우려 어르신께 식사를 드립니다\n매일 아침 배달", text), "partial")
        self.assertEqual(V.quote_parts("결식 우려 어르신께 식사를 드립니다\n매일 아침 배달", text),
                         (["결식 우려 어르신께 식사를 드립니다"], ["매일 아침 배달"]))
        self.assertEqual(V.quote_check("결식 우려 어르신께 식사를 드립니다", text), "exact")
        # 그대로 있는 긴 조각이 하나도 없으면 받아들이지 않는다
        self.assertEqual(V.quote_check("매일 아침 따뜻한 도시락 배달 서비스", text), "missing")
        self.assertEqual(V.quote_check("주2회 도시락", text), "missing")   # 10글자가 안 되는 조각만 맞음
        self.assertFalse(V.quote_in_document("", text))
        # 원문의 괄호 속 한자·로마 숫자를 빼고 인용해도 같은 문장으로 본다
        self.assertEqual(V.quote_check("배달하여 안부를 확인하고 동 지역사회보장협의체와 협력", "배달하여 안부를 확인하고 동(洞) 지역사회보장협의체와 협력"), "exact")
        self.assertEqual(V.quote_check("대상 보건복지부 등록 시각장애인", "Ⅰ 대상 보건복지부 등록 시각장애인"), "exact")

    def test_unverified_part_of_quote_is_kept_apart(self):
        parsed = full("sufficient", [1])
        parsed["documents"][0]["quote"] = "가나다 식사 배달 사업 본문\n매일 아침 무료 배달"
        details = V.parse_relevance(parsed, TEXTS)[3]
        self.assertEqual(details[1]["quote"], "가나다 식사 배달 사업 본문")
        self.assertEqual((details[1]["note"], details[1]["quote_unverified"]), ("quote_partly_rephrased", "매일 아침 무료 배달"))

    def test_why_and_quote_must_be_text_and_why_is_required_when_relevant(self):
        for change in ({"why": ""}, {"why": 3}, {"quote": ["가나다"]}):
            parsed = full("sufficient", [1])
            parsed["documents"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                V.parse_relevance(parsed, TEXTS)

    def test_quote_check_ignores_spacing_and_quote_marks(self):
        parsed = full("sufficient", [1])
        parsed["documents"][0]["quote"] = "“가나다  식사 배달 사업 본문”"
        self.assertEqual(V.parse_relevance(parsed, TEXTS)[2], [1])

    def test_v3_prompt_keeps_legacy_criteria_and_changes_only_the_format(self):
        self.assertIn("문서 제목이 비슷하다는 이유만으로", EVIDENCE_PROMPT_V3)
        self.assertIn('"relevant"', EVIDENCE_PROMPT_V3)
        self.assertIn('"quote"', EVIDENCE_PROMPT_V3)
        self.assertNotIn('"relevant"', EVIDENCE_PROMPT)
        self.assertIn("신청 자격이 불명확하더라도", EVIDENCE_PROMPT_V3)
        self.assertIn("무조건 받는 거지?", EVIDENCE_PROMPT_V3)   # 자격 확정 질문에서 관련 정책을 버리지 않게
        self.assertIn("만 40~64세", EVIDENCE_PROMPT_V3)


class RetrievalNodeTests(unittest.TestCase):
    def run_node(self, region, **state):
        search = FakeSearch()
        out = V.make_grouped_retrieval_node(search)({"question": "밥 갖다주는 데 없나?", "region": region, **state})
        return out, search

    def test_region_selection_builds_evidence_from_local_then_national(self):
        out, search = self.run_node(REGION)
        self.assertEqual([d["evidence_group"] for d in out["retrieved_docs"]], ["local"] * 3 + ["national"] * 2)
        self.assertEqual(search.calls[0][1], R.select_region("강원", "횡성군"))
        result = out["retrieval_result"]
        self.assertTrue(V.is_v3_result(result))
        self.assertEqual([d["chunk_id"] for d in result["unverified_candidates"]], ["미상자료::1"])
        self.assertNotIn("미상자료::1", [d["chunk_id"] for d in result["documents"]])
        self.assertEqual(out["graph_results"], [])

    def test_no_region_and_explicit_nationwide_are_different(self):
        none, _ = self.run_node(None)
        self.assertEqual({d["evidence_group"] for d in none["retrieved_docs"]}, {"national"})
        nationwide, _ = self.run_node({"kind": "nationwide"})
        self.assertEqual([d["evidence_group"] for d in nationwide["retrieved_docs"]], ["national", "national", "reference"])

    def test_uses_intent_search_query_when_present(self):
        _, search = self.run_node(REGION, search_query="노인 식사 배달 지원")
        self.assertEqual(search.calls[0][0], "노인 식사 배달 지원")

    def test_region_that_cannot_be_resolved_skips_search(self):
        for region, kind in (({"kind": "region", "sido_name": "광주"}, "ambiguous"),
                             ({"kind": "region", "sido_name": "함경북도"}, "unknown"),
                             ({"kind": "city", "sido_name": "서울"}, "invalid")):
            with self.subTest(region=region):
                out, search = self.run_node(region)
                self.assertEqual(search.calls, [])
                self.assertEqual(out["retrieval_result"]["region_error"]["kind"], kind)
                self.assertEqual(V.route_after_grouped_retrieval(out), "region_clarify")
                self.assertIn("다시 골라", V.region_clarify_node(out)["answer"])

    def test_search_errors_are_not_turned_into_region_errors(self):
        def broken(*args, **kwargs):
            raise ConnectionError("Qdrant down")
        with self.assertRaises(ConnectionError):
            V.make_grouped_retrieval_node(broken)({"question": "q", "region": REGION})


REGION_KEYS = ["강원특별자치도|강릉시", "강원특별자치도|횡성군", "강원특별자치도|고성군", "경상남도|고성군"]


class QuestionRegionTests(unittest.TestCase):
    """질문 속 지역 이름 읽기가 검색 노드에 연결됐는지 본다."""

    def run_node(self, region, question, history=None):
        search = FakeSearch()
        node = V.make_grouped_retrieval_node(search, region_keys=lambda: REGION_KEYS)
        state = {"question": question, "region": region, "history": history or []}
        return node(state), search

    def test_sido_only_screen_narrowed_by_question(self):
        out, search = self.run_node({"kind": "region", "sido_name": "강원"}, "횡성인데 보청기 돼?")
        self.assertEqual(search.calls[0][1], R.select_region("강원", "횡성군"))
        selection = out["retrieval_result"]["selection"]
        self.assertEqual((selection["source"], selection["screen"]["kind"]), ("question", "sido_only"))
        name, text = V.v3_region_fields(out["retrieval_result"], None, "화면 지침")
        self.assertEqual(name, "강원특별자치도 횡성군")
        self.assertIn("다시 묻지 마세요", text)

    def test_conflict_with_screen_asks_without_searching(self):
        out, search = self.run_node(REGION_GN, "횡성 엄마가 밥을 못 챙겨 드세요. 도시락 되나요?")
        self.assertEqual(search.calls, [])
        error = out["retrieval_result"]["region_error"]
        self.assertEqual(error["kind"], "region_conflict")
        self.assertEqual(V.route_after_grouped_retrieval(out), "region_clarify")
        answer = V.region_clarify_node(out)
        self.assertIn("어느 곳 것을 찾아 드릴까요?", answer["answer"])
        self.assertEqual([c["label"] for c in answer["choices"]], ["강원특별자치도 강릉시", "강원특별자치도 횡성군"])

    def test_answer_to_the_region_question_is_used(self):
        history = [{"role": "user", "content": "횡성 엄마가 밥을 못 챙겨 드세요."},
                   {"role": "assistant", "content": "화면에서 고르신 지역은 … 어느 지역 기준으로 찾아 드릴까요?"}]
        out, search = self.run_node(REGION_GN, "강원특별자치도 횡성군 기준", history)
        self.assertEqual(search.calls[0][1], R.select_region("강원", "횡성군"))

    def test_chosen_region_is_used_with_the_original_question_and_kept_afterwards(self):
        ask_turn = [{"role": "user", "content": "횡성 엄마가 밥을 못 챙겨 드세요. 도시락 되나요?"},
                    {"role": "assistant", "content": "화면에서 고르신 지역은 강원특별자치도 강릉시인데 … 어느 지역 기준으로 찾아 드릴까요?"}]
        out, search = self.run_node(REGION_GN, "강원특별자치도 횡성군 기준", ask_turn)
        self.assertEqual(search.calls[0][0], "횡성 엄마가 밥을 못 챙겨 드세요. 도시락 되나요?")   # 원래 질문으로 검색
        self.assertEqual(search.calls[0][1], R.select_region("강원", "횡성군"))
        self.assertEqual(out["search_query"], "횡성 엄마가 밥을 못 챙겨 드세요. 도시락 되나요?")
        later = ask_turn + [{"role": "user", "content": "강원특별자치도 횡성군 기준"},
                            {"role": "assistant", "content": "횡성군에는 식사배달사업이 있어요."}]
        out, search = self.run_node(REGION_GN, "신청은 어디서 해?", later)
        self.assertEqual(search.calls[0][1], R.select_region("강원", "횡성군"))   # 고른 지역이 다음 질문에도 남는다
        self.assertEqual(out["retrieval_result"]["selection"]["source"], "question")

    def test_search_words_follow_the_chosen_region(self):
        history = [{"role": "user", "content": "횡성 엄마가 밥을 못 챙겨 드세요."},
                   {"role": "assistant", "content": "화면에서 고르신 지역은 강원특별자치도 강릉시인데 … 어느 지역 기준으로 찾아 드릴까요?"},
                   {"role": "user", "content": "강원특별자치도 횡성군 기준"}, {"role": "assistant", "content": "안내했어요."}]
        search = FakeSearch()
        node = V.make_grouped_retrieval_node(search, region_keys=lambda: REGION_KEYS)
        out = node({"question": "신청은 어디서 해?", "region": REGION_GN, "history": history,
                    "search_query": "강원 강릉시에서 어르신 도시락 배달 신청 방법"})
        self.assertEqual(search.calls[0][0], "강원특별자치도 횡성군에서 어르신 도시락 배달 신청 방법")
        self.assertEqual(out["search_query"], search.calls[0][0])

    def test_align_changes_only_region_words(self):
        index = V.region_index_loader(lambda: REGION_KEYS)()
        gn, hs = R.select_region("강원", "강릉시"), R.select_region("강원", "횡성군")
        cases = {
            "강원 강릉시에서 어르신 도시락 배달": "강원특별자치도 횡성군에서 어르신 도시락 배달",
            "강원특별자치도 횡성군 도시락 배달": "강원특별자치도 횡성군 도시락 배달",        # 이미 맞으면 그대로 (겹쳐 붙이지 않음)
            "어르신 도시락 배달": "강원특별자치도 횡성군 어르신 도시락 배달",
            "경기 회복이 안 돼서 도시락 배달": "강원특별자치도 횡성군 경기 회복이 안 돼서 도시락 배달",   # 일반 낱말은 그대로
        }
        for question, want in cases.items():
            with self.subTest(question=question):
                self.assertEqual(V._align_region_words(question, gn, hs, index), want)

    def test_refusal_is_not_overwritten_by_an_earlier_region(self):
        # 앞서 '횡성'을 말한 사용자 말이 있어도, 지역을 묻는 말에 거절하면 그 지역으로 좁히지 않는다.
        history = [{"role": "user", "content": "횡성인데 보청기 돼?"}, {"role": "assistant", "content": "안내했어요."},
                   {"role": "user", "content": "분당구에 사는데 보청기 돼?"},
                   {"role": "assistant", "content": "말씀하신 '분당구'을(를) … 어느 지역 기준으로 찾아 드릴까요?"}]
        out, search = self.run_node({"kind": "region", "sido_name": "강원"}, "횡성 말고요", history)
        self.assertEqual(search.calls[0][1], R.select_region("강원"))
        self.assertEqual(out["retrieval_result"]["selection"]["source"], "screen")

    def test_answer_without_a_region_does_not_resume_the_old_question(self):
        history = [{"role": "user", "content": "횡성 엄마가 밥을 못 챙겨 드세요."},
                   {"role": "assistant", "content": "화면에서 고르신 지역은 강원특별자치도 강릉시인데 … 어느 지역 기준으로 찾아 드릴까요?"}]
        out, search = self.run_node(REGION_GN, "모르겠어요", history)
        self.assertEqual(search.calls[0][0], "모르겠어요")
        self.assertNotIn("search_query", out)

    def test_unknown_place_asks_instead_of_using_the_screen_region(self):
        out, search = self.run_node(REGION_GN, "분당구에 사는데 보청기 돼?")
        self.assertEqual(search.calls, [])
        answer = V.region_clarify_node(out)
        self.assertIn("'분당구'는 찾지 못했어요", answer["answer"])
        self.assertEqual([c["label"] for c in answer["choices"]], ["강원특별자치도 강릉시"])

    def test_comparison_keeps_screen_and_is_told_to_answer_step(self):
        out, search = self.run_node(REGION_GN, "횡성은 밥 갖다준다던데 여긴 왜 없어?")
        self.assertEqual(search.calls[0][1], R.select_region("강원", "강릉시"))
        self.assertEqual(out["retrieval_result"]["selection"]["compared"], ["강원특별자치도 횡성군"])
        self.assertIn("다른 지역(강원특별자치도 횡성군)을 비교해서", V.v3_answer_guidance(out["retrieval_result"]))

    def test_guidance_never_calls_national_documents_common_everywhere(self):
        # 안내서의 무료급식처럼 시·군·구가 자체 시행하는 사업을 '전국 공통 지원'이라 부르지 않게 한다.
        result = {"selection": {"kind": "region", "sido": "강원특별자치도", "sigungu": "강릉시"},
                  "relevance": {"status": "judged", "local_policy_found": False}}
        guidance = V.v3_answer_guidance(result)
        self.assertIn(V.NATIONAL_WORDING, guidance)
        self.assertIn("정부 안내서에 소개된 제도", guidance)
        self.assertNotIn("national 은 전국 공통 자료", guidance)
        self.assertNotIn("전국 공통 자료를 안내하고", guidance)
        # 답변 LLM 에는 national 대신 guidebook 이라는 이름으로 넘긴다. 다른 묶음 이름은 그대로.
        self.assertEqual(V.answer_group_label("national"), "guidebook")
        self.assertEqual(V.answer_group_label("local"), "local")
        self.assertEqual(V.answer_group_label("reference"), "reference")

    def test_guidance_fixes_from_2026_12_03_rag_test(self):
        # BUG-RAG-01: 고른 시·군에 자체 사업이 없으면 첫 문장에서 그 시·군 이름으로 알린다.
        result = {"selection": {"kind": "region", "sido": "강원특별자치도", "sigungu": "고성군"},
                  "relevance": {"status": "judged", "local_policy_found": False}}
        self.assertIn("'고성군 자체 사업은 지금 자료에서 찾지 못했어요.'", V.v3_answer_guidance(result))
        # 지역 정책을 찾았으면 이 첫 문장 지시를 붙이지 않는다.
        found = {"selection": result["selection"], "relevance": {"status": "judged", "local_policy_found": True}}
        self.assertNotIn("자체 사업은 지금 자료에서 찾지 못했어요", V.v3_answer_guidance(found))
        # BUG-RAG-02·03: 문서에 없는 항목·다른 문서의 조건을 옮기지 않는다 (지역 정책을 찾은 경우에도 늘 붙음).
        guidance = V.v3_answer_guidance(found)
        self.assertIn("한 문서의 조건을 다른 문서의 사업 조건처럼 옮기지 마세요", guidance)
        self.assertIn("지원 범위에 포함된다고 말하지 마세요", guidance)
        # BUG-RAG-04: 개인 정보 질문을 거부하면 다시 묻지 않고 일반 조건·신청처를 안내한다.
        self.assertIn("같은 정보나 다른 개인 정보를 다시 묻지 마세요", guidance)
        self.assertIn("신청처·문의처", guidance)

    def test_region_said_in_an_earlier_turn_narrows_but_never_asks(self):
        history = [{"role": "user", "content": "횡성인데 보청기 돼?"}, {"role": "assistant", "content": "횡성군에 보청기 지원이 있어요."}]
        out, search = self.run_node({"kind": "region", "sido_name": "강원"}, "어디 가서 신청해?", history)
        self.assertEqual(search.calls[0][1], R.select_region("강원", "횡성군"))
        history = [{"role": "user", "content": "횡성 엄마 얘기야"}, {"role": "assistant", "content": "네"}]
        out, search = self.run_node(REGION_GN, "어디 가서 신청해?", history)
        self.assertEqual(search.calls[0][1], R.select_region("강원", "강릉시"))   # 앞 대화만으로는 묻지 않는다

    def test_without_region_keys_reading_is_off(self):
        search = FakeSearch()
        V.make_grouped_retrieval_node(search)({"question": "횡성 엄마가 밥을 못 챙겨 드세요.", "region": REGION_GN})
        self.assertEqual(search.calls[0][1], R.select_region("강원", "강릉시"))


class EvidenceNodeTests(unittest.TestCase):
    def state(self):
        out = V.make_grouped_retrieval_node(FakeSearch())({"question": "밥 갖다주는 데 없나?", "region": REGION})
        return {"question": "밥 갖다주는 데 없나?", "region": REGION, **out}

    def test_irrelevant_documents_are_removed_from_evidence(self):
        llm = FakeLLM(judged("sufficient", [1, 4]))
        out = make_evidence_node(llm_call=llm)(self.state())
        self.assertEqual([d["chunk_id"] for d in out["retrieved_docs"]], ["식사배달::1", "sec-급식::1"])
        result = out["retrieval_result"]
        self.assertEqual([d["chunk_id"] for d in result["documents"]], ["식사배달::1", "sec-급식::1"])
        self.assertEqual(result["relevance"], {"status": "judged", "kept": {"local": 1, "national": 1, "reference": 0},
                                               "local_policy_found": True, "quote_mismatch": 0, "quote_partly_rephrased": 0,
                                               "quote_parenthetical_omitted": 0})
        self.assertEqual(sum(c["kept"] for c in result["candidates_before_relevance"]), 2)
        self.assertEqual(result["candidates_before_relevance"][0]["why"], "요구에 답함")
        sent = llm.evidence_calls[0][1]["documents"]
        self.assertEqual([d["no"] for d in sent], [1, 2, 3, 4, 5])
        self.assertEqual(sent[0]["evidence_group"], "local")
        self.assertNotIn("미상자료", json.dumps(sent, ensure_ascii=False))   # 지역 미상 자료는 LLM 에 보내지 않는다

    def test_no_relevant_local_policy_is_recorded_only_when_judged(self):
        out = make_evidence_node(llm_call=FakeLLM(judged("partial", [4, 5])))(self.state())
        self.assertEqual(out["retrieval_result"]["relevance"]["local_policy_found"], False)
        self.assertEqual({d["evidence_group"] for d in out["retrieved_docs"]}, {"national"})

    def test_failed_judgement_is_not_reported_as_no_policy(self):
        # 호출 자체가 실패하면 'error'(서비스 오류 안내), 응답 형식이 틀리면 'uncertain'. 둘 다 '관련 정책 없음'은 아니다.
        # 형식 오류(JSON 아님)만 한 번 더 묻고, 내용 문제(판정 모순)는 다시 묻지 않는다. 실패 까닭을 남긴다.
        cases = [("JSON 이 아님", "uncertain", "format_error", 2), (judged("sufficient", []), "uncertain", "content_error", 1),
                 (judged("sufficient", [9]), "uncertain", "content_error", 1), (RuntimeError("LLM down"), "error", "llm_error", 1)]
        for judgement, verdict, reason, calls in cases:
            with self.subTest(judgement=str(judgement)[:20]):
                state, llm = self.state(), FakeLLM(judgement)
                with self.assertNoLogs("src.generation.llm", level="ERROR") if verdict == "uncertain" else \
                        self.assertLogs("src.generation.llm", level="ERROR"):
                    out = make_evidence_node(llm_call=llm)(state)
                self.assertEqual(out["evidence_verdict"], verdict)
                rel = out["retrieval_result"]["relevance"]
                self.assertEqual((rel["status"], rel["reason"]), ("failed", reason))
                self.assertEqual(len(llm.evidence_calls), calls)
                self.assertEqual(len(rel.get("attempts") or []), calls if reason != "llm_error" else 0)
                self.assertNotIn("retrieved_docs", out)   # 근거를 건드리지 않고, 답변은 만들지 않는다

    def test_upper_judge_is_used_only_when_the_primary_judgement_fails(self):
        # 2026-11-29 사용자 결정 C: 기본 판정이 형식·내용 문제로 실패했을 때만 상위 모델에 같은 입력으로 한 번 더 묻는다.
        class Sequence(FakeLLM):
            def __init__(self, answers):
                super().__init__(None)
                self.answers = list(answers)

            def __call__(self, system_text, user_text):
                self.judgement = self.answers.pop(0)
                return super().__call__(system_text, user_text)

        def run(primary, upper):
            p, u = Sequence(primary), Sequence(upper)
            out = make_evidence_node(llm_call=p, fallback_call=u, judge_model="mini", fallback_model="big")(self.state())
            return out, p, u

        # 형식 오류 2번 -> 상위 판정이 판정함 (같은 입력, 그 결과만 씀)
        out, p, u = run(["JSON 아님", "JSON 아님"], [judged("sufficient", [1])])
        self.assertEqual((out["evidence_verdict"], len(p.evidence_calls), len(u.evidence_calls)), ("sufficient", 2, 1))
        self.assertEqual(p.evidence_calls[0][1], u.evidence_calls[0][1])
        rel = out["retrieval_result"]["relevance"]
        self.assertEqual(rel["fallback"], {"reason": "format_error", "result": "judged", "model": "big"})
        self.assertEqual(rel["judge_model"], "big")   # 최종 판정을 낸 모델
        self.assertEqual(len(rel["retried"]), 2)
        self.assertEqual([d["chunk_id"] for d in out["retrieved_docs"]], ["식사배달::1"])
        # 내용 문제(판정 모순)는 기본 모델에 다시 묻지 않고 상위 판정으로
        out, p, u = run([judged("sufficient", [])], [judged("partial", [4])])
        self.assertEqual((out["evidence_verdict"], len(p.evidence_calls), len(u.evidence_calls)), ("partial", 1, 1))
        self.assertEqual(out["retrieval_result"]["relevance"]["fallback"]["reason"], "content_error")
        # 기본 판정이 성공하면 상위 판정을 부르지 않음
        out, p, u = run([judged("sufficient", [1])], [])
        self.assertEqual((len(u.evidence_calls), out["retrieval_result"]["relevance"].get("fallback")), (0, None))
        self.assertEqual(out["retrieval_result"]["relevance"]["judge_model"], "mini")
        # 기본 판정의 호출 자체가 실패(키·한도·연결)하면 상위 모델로 우회하지 않음
        with self.assertLogs("src.generation.llm", level="ERROR"):
            out, p, u = run([RuntimeError("quota")], [judged("sufficient", [1])])
        self.assertEqual((out["evidence_verdict"], len(u.evidence_calls)), ("error", 0))
        # 상위 판정도 형식이 틀리면 판정 실패 (두 판정을 섞지 않음)
        out, p, u = run(["JSON 아님", "JSON 아님"], ["JSON 아님"])
        rel = out["retrieval_result"]["relevance"]
        self.assertEqual((out["evidence_verdict"], rel["status"], rel["fallback"]["result"]), ("uncertain", "failed", "failed"))
        self.assertEqual([a["attempt"] for a in rel["attempts"]], [1, 2, "fallback"])
        # 상위 모델 호출이 실패하면 기본 판정의 실패로 끝냄 (서비스 오류로 바꾸지 않음)
        with self.assertLogs("src.generation.llm", level="ERROR"):
            out, p, u = run([judged("sufficient", [])], [RuntimeError("no access")])
        self.assertEqual(out["evidence_verdict"], "uncertain")
        self.assertNotIn("llm_error", out)
        self.assertEqual(out["retrieval_result"]["relevance"]["fallback"],
                         {"reason": "content_error", "result": "llm_error", "model": "big",
                          "error": "evidence_check_fallback:RuntimeError"})   # 평가의 LLM 오류 집계에 쓰인다

    def test_judge_does_not_call_again_when_the_time_budget_is_short(self):
        # 화면이 120초에 요청을 끊으므로 판정 단계는 45초 예산 안에서만 다시 묻거나 상위 판정을 부른다 (Codex 검토).
        class Sequence(FakeLLM):
            def __init__(self, answers):
                super().__init__(None)
                self.answers = list(answers)

            def __call__(self, system_text, user_text):
                self.judgement = self.answers.pop(0)
                return super().__call__(system_text, user_text)
        env = {"JUDGE_TIME_BUDGET_SECONDS": "45", "LLM_TIMEOUT_SECONDS": "30"}
        # 첫 판정이 20초 걸림 -> 남은 25초 < 30초: 형식 오류 재질문도 상위 판정도 하지 않음
        p, u = Sequence(["JSON 아님"]), Sequence([judged("sufficient", [1])])
        with patch.dict(os.environ, env), patch("src.agents.evidence_check.time.monotonic", side_effect=[0.0, 20.0, 20.0]):
            out = make_evidence_node(llm_call=p, fallback_call=u)(self.state())
        rel = out["retrieval_result"]["relevance"]
        self.assertEqual((len(p.evidence_calls), len(u.evidence_calls)), (1, 0))
        self.assertEqual((rel["status"], rel["reason"], rel["skipped"]), ("failed", "format_error", "time_budget"))
        # 내용 오류가 20초 만에 났으면 상위 판정을 부르지 않음
        p, u = Sequence([judged("sufficient", [])]), Sequence([judged("sufficient", [1])])
        with patch.dict(os.environ, env), patch("src.agents.evidence_check.time.monotonic", side_effect=[0.0, 20.0]):
            out = make_evidence_node(llm_call=p, fallback_call=u)(self.state())
        self.assertEqual((len(u.evidence_calls), out["retrieval_result"]["relevance"]["skipped"]), (0, "time_budget"))
        # 첫 판정이 5초면 상위 판정을 부름
        p, u = Sequence([judged("sufficient", [])]), Sequence([judged("sufficient", [1])])
        with patch.dict(os.environ, env), patch("src.agents.evidence_check.time.monotonic", side_effect=[0.0, 5.0]):
            out = make_evidence_node(llm_call=p, fallback_call=u)(self.state())
        self.assertEqual((out["evidence_verdict"], len(u.evidence_calls)), ("sufficient", 1))
        # 통신 재시도를 1로 두면 호출 1번 최악 60초: 5초 경과(남은 40초)여도 상위 판정을 부르지 않음 (Codex 검토)
        p, u = Sequence([judged("sufficient", [])]), Sequence([judged("sufficient", [1])])
        with patch.dict(os.environ, {**env, "LLM_MAX_RETRIES": "1"}),                 patch("src.agents.evidence_check.time.monotonic", side_effect=[0.0, 5.0]):
            out = make_evidence_node(llm_call=p, fallback_call=u)(self.state())
        self.assertEqual((len(u.evidence_calls), out["retrieval_result"]["relevance"]["skipped"]), (0, "time_budget"))

    def test_upper_judge_when_a_relevant_local_policy_is_dropped_by_the_quote_check(self):
        # 2026-11-29 2차 새 문항 G003: 배우자 수당(지역 정책)이 인용에 말을 덧붙여 빠지고 본인용 수당만 남아 오안내.
        class Sequence(FakeLLM):
            def __init__(self, answers):
                super().__init__(None)
                self.answers = list(answers)

            def __call__(self, system_text, user_text):
                self.judgement = self.answers.pop(0)
                return super().__call__(system_text, user_text)

        def bad_quote(no, relevant=(1, 4)):
            # 관련 있다고 고른 문서 중 no 번의 인용만 원문에 없는 말로 바꾼다
            class Bad(FakeLLM):
                def __call__(self, system_text, user_text):
                    texts = [d["text"] for d in json.loads(user_text)["documents"]]
                    out = expand(judged("sufficient", list(relevant)), texts)
                    out["documents"][no - 1]["quote"] = "원문에 전혀 없는 지어낸 문장입니다 열 글자 넘게"
                    self.evidence_calls.append((system_text, json.loads(user_text)))
                    return json.dumps(out, ensure_ascii=False)
            return Bad(None)

        # 지역 문서(1번) 인용이 떨어짐 -> 상위 판정 1회, 그 결과만 씀
        p, u = bad_quote(1), Sequence([judged("sufficient", [1, 4])])
        out = make_evidence_node(llm_call=p, fallback_call=u, judge_model="mini", fallback_model="big")(self.state())
        rel = out["retrieval_result"]["relevance"]
        self.assertEqual((len(p.evidence_calls), len(u.evidence_calls)), (1, 1))
        self.assertEqual(rel["fallback"], {"reason": "local_quote_dropped", "result": "judged", "model": "big"})
        self.assertEqual((rel["judge_model"], rel["quote_mismatch"]), ("big", 0))
        self.assertIn("식사배달::1", [d["chunk_id"] for d in out["retrieved_docs"]])
        # 상위 판정이 형식 오류면 기본 판정 결과를 그대로 씀 (섞지 않음, 이유 기록)
        p, u = bad_quote(1), Sequence(["JSON 아님"])
        out = make_evidence_node(llm_call=p, fallback_call=u, judge_model="mini", fallback_model="big")(self.state())
        rel = out["retrieval_result"]["relevance"]
        self.assertEqual((out["evidence_verdict"], rel["judge_model"], rel["fallback"]["result"]), ("sufficient", "mini", "failed"))
        self.assertEqual([d["chunk_id"] for d in out["retrieved_docs"]], ["sec-급식::1"])   # 떨어진 지역 문서는 그대로 빠짐
        # 전국 문서(4번)만 떨어지면 상위 판정을 부르지 않음 (비용)
        p, u = bad_quote(4), Sequence([])
        out = make_evidence_node(llm_call=p, fallback_call=u)(self.state())
        self.assertEqual((len(u.evidence_calls), out["retrieval_result"]["relevance"].get("fallback")), (0, None))
        # 시간 예산이 모자라면 건너뛰고 기록
        p, u = bad_quote(1), Sequence([judged("sufficient", [1, 4])])
        with patch.dict(os.environ, {"JUDGE_TIME_BUDGET_SECONDS": "45", "LLM_TIMEOUT_SECONDS": "30"}),                 patch("src.agents.evidence_check.time.monotonic", side_effect=[0.0, 20.0]):
            out = make_evidence_node(llm_call=p, fallback_call=u)(self.state())
        self.assertEqual((len(u.evidence_calls), out["retrieval_result"]["relevance"]["fallback"]["result"]),
                         (0, "skipped_time_budget"))

    def test_upper_judge_model_setting(self):
        from src.generation import llm as L
        with patch.dict(os.environ, {"JUDGE_FALLBACK_MODEL": "none"}), patch("dotenv.load_dotenv"):
            self.assertIsNone(L.judge_fallback_model())
        with patch.dict(os.environ, {}, clear=False), patch("dotenv.load_dotenv"):
            os.environ.pop("JUDGE_FALLBACK_MODEL", None)
            self.assertEqual(L.judge_fallback_model(), "gpt-4.1")

    def test_format_error_is_asked_once_more_and_recorded(self):
        class Sequence(FakeLLM):
            def __init__(self, answers):
                super().__init__(None)
                self.answers = list(answers)

            def __call__(self, system_text, user_text):
                self.judgement = self.answers.pop(0)
                return super().__call__(system_text, user_text)
        llm = Sequence(['{"verdict": "sufficient"}', judged("sufficient", [1])])   # 첫 응답은 documents 칸이 없음
        out = make_evidence_node(llm_call=llm)(self.state())
        self.assertEqual(out["evidence_verdict"], "sufficient")
        self.assertEqual(len(llm.evidence_calls), 2)
        self.assertEqual(llm.evidence_calls[0][1], llm.evidence_calls[1][1])   # 같은 입력으로 다시 물음
        retried = out["retrieval_result"]["relevance"]["retried"]
        self.assertEqual([a["attempt"] for a in retried], [1])
        self.assertIn("documents", retried[0]["error"])
        # 다시 물은 뒤 '판단 어려움'이 나와도 재시도 기록이 남는다 (Codex 검토)
        out = make_evidence_node(llm_call=Sequence(["JSON 아님", judged("uncertain", [])]))(self.state())
        self.assertEqual(out["evidence_verdict"], "uncertain")
        self.assertEqual(out["retrieval_result"]["relevance"]["status"], "uncertain")
        self.assertEqual(len(out["retrieval_result"]["relevance"]["retried"]), 1)
        # 다시 묻는 중에 호출 자체가 실패하면 서비스 오류로 끝낸다
        llm = Sequence(["JSON 아님", RuntimeError("down")])
        with self.assertLogs("src.generation.llm", level="ERROR"):
            out = make_evidence_node(llm_call=llm)(self.state())
        self.assertEqual((out["evidence_verdict"], out["llm_error"]), ("error", "evidence_check:RuntimeError"))
        self.assertEqual(len(out["retrieval_result"]["relevance"]["attempts"]), 1)

    def test_uncertain_answer_is_not_recorded_as_no_policy(self):
        # LLM 이 형식에 맞게 "판단하기 어렵다"고 답한 경우. '관련 정책 없음'과 다르다.
        out = make_evidence_node(llm_call=FakeLLM(judged("uncertain", [])))(self.state())
        self.assertEqual(out["evidence_verdict"], "uncertain")
        self.assertEqual(out["retrieval_result"]["relevance"], {"status": "uncertain"})
        self.assertNotIn("local_policy_found", out["retrieval_result"]["relevance"])
        self.assertNotIn("retrieved_docs", out)

    def test_llm_sees_region_status_and_sido_only_instructions(self):
        llm = FakeLLM(judged("sufficient", [1]))
        make_evidence_node(llm_call=llm)(self.state())
        payload = llm.evidence_calls[0][1]
        self.assertEqual(payload["documents"][0]["region_status"], "candidate")
        self.assertEqual(payload["selected_region"], "강원 횡성군")
        sido_only = {"kind": "region", "sido_name": "강원"}
        out = V.make_grouped_retrieval_node(FakeSearch())({"question": "q", "region": sido_only})
        llm = FakeLLM(judged("sufficient", [1]))
        make_evidence_node(llm_call=llm)({"question": "q", "region": sido_only, **out})
        payload = llm.evidence_calls[0][1]
        self.assertIsNone(payload["selected_region"])     # 시스템 지침의 "지역을 다시 묻지 말라"와 부딪치지 않게
        self.assertIn("시·군·구는 아직 모르므로 물어볼 수 있습니다", payload["region_instructions"])
        self.assertIn("시·도는 이미 확인됐으므로 다시 묻지 마세요", payload["region_instructions"])

    def test_insufficient_clears_evidence(self):
        out = make_evidence_node(llm_call=FakeLLM(judged("insufficient", [])))(self.state())
        self.assertEqual(out["evidence_verdict"], "insufficient")
        self.assertEqual(out["retrieved_docs"], [])
        self.assertFalse(out["retrieval_result"]["has_evidence"])

    def test_legacy_result_uses_the_old_prompt_and_keeps_documents(self):
        legacy_docs = [{"id": "u1", "chunk_id": "c1", "parent_id": "p1", "record_type": "policy", "text": "본문", "title": "t", "metadata": {}}]
        state = {"question": "q", "region": None, "retrieved_docs": legacy_docs, "retrieval_result": {"mode": "hybrid", "documents": legacy_docs}}
        llm = FakeLLM({"verdict": "sufficient", "reason": "ok"})
        out = make_evidence_node(llm_call=llm)(state)
        self.assertEqual(out, {"evidence_verdict": "sufficient", "evidence_reason": "ok"})
        self.assertEqual(llm.evidence_calls[0][0], EVIDENCE_PROMPT)
        self.assertNotIn("no", llm.evidence_calls[0][1]["documents"][0])
        # 3차 경로도 호출 실패는 '판단 어려움'이 아니라 서비스 오류
        with self.assertLogs("src.generation.llm", level="ERROR"):
            out = make_evidence_node(llm_call=FakeLLM(TimeoutError()))(state)
        self.assertEqual((out["evidence_verdict"], out["llm_error"]), ("error", "evidence_check:TimeoutError"))


class GraphTests(unittest.TestCase):
    """실제 그래프를 조립해 끝까지 돌린다. 의도 확인 LLM 만 고정값으로 바꾼다."""

    def setUp(self):
        try:
            import langgraph  # noqa: F401
        except ImportError:
            self.skipTest("langgraph 가 설치되지 않은 환경")
        from src.agents import graph as graph_module
        self.graph_module = graph_module
        intent = patch("src.agents.intent_check.classify_intent",
                       side_effect=lambda question, history, region: {"intent": "search", "search_query": question, "clarification_question": ""})
        intent.start()
        self.addCleanup(intent.stop)

    def invoke(self, judgement, region=REGION, question="혼자 사는데 밥 갖다주는 데 없나?"):
        llm, search = FakeLLM(judgement), FakeSearch()
        graph = self.graph_module.build_graph(grouped_search=search, llm_call=llm)
        result = graph.invoke({"question": question, "session_id": None, "region": region})
        return result, llm, search

    def test_groups_reach_the_answer_step_and_unverified_never_does(self):
        result, llm, _ = self.invoke(judged("sufficient", [1, 4]))
        self.assertEqual(result["answer_status"], "success")
        prompt = llm.answer_prompts[0]
        data = json.loads(prompt.split("\n", 1)[0])
        self.assertEqual([(d["evidence_group"], d["region"], d["region_status"]) for d in data["documents"]],
                         [("local", [HS], "candidate"), ("guidebook", [], None)])   # 안내서 자료는 '전국'으로 읽히지 않게
        self.assertNotIn('"national"', prompt.split("\n", 1)[0])
        self.assertIn("담당 기관에서 확인", prompt)
        self.assertIn("나이·대상 제한이 있으면", prompt)   # 2026-11-27 사용자 결정: 대상 나이를 밝힌다
        self.assertNotIn("난임의료비", prompt)    # 관련 없다고 판정된 정책
        self.assertNotIn("미상자료", prompt)      # 적용 지역 미상 자료
        self.assertEqual([s["chunk_id"] for s in result["sources"]], ["식사배달::1", "sec-급식::1"])
        self.assertEqual([d["chunk_id"] for d in result["retrieval_result"]["unverified_candidates"]], ["미상자료::1"])

    def test_five_local_and_five_national_all_reach_judgement_and_answer(self):
        # 예전에는 판정·답변에 8개만 넘겨 전국 뒤쪽 2개가 잘렸다 (지역 5 + 전국 5 = 10).
        class TenDocs(FakeSearch):
            def __call__(self, question, selection, **kwargs):
                out = super().__call__(question, selection, **kwargs)
                out["local"] = [doc(f"지역{i}", "local") for i in range(5)]
                out["national"] = [doc(f"sec-{i}", "national", kind="guideline", keys=("national",)) for i in range(5)]
                return out
        llm, search = FakeLLM(judged("sufficient", list(range(1, 11)))), TenDocs()
        graph = self.graph_module.build_graph(grouped_search=search, llm_call=llm)
        result = graph.invoke({"question": "혼자 사는데 밥 갖다주는 데 없나?", "session_id": None, "region": REGION})
        self.assertEqual(search.calls[0][2]["national_k"], 5)
        self.assertEqual(len(llm.evidence_calls[0][1]["documents"]), 10)
        data = json.loads(llm.answer_prompts[0].split(chr(10), 1)[0])
        self.assertEqual([d["evidence_group"] for d in data["documents"]].count("guidebook"), 5)
        self.assertEqual(len(result["sources"]), 10)

    def test_merged_guidebook_source_keeps_every_part(self):
        merged = doc("sec-급식", "national", kind="guideline", keys=("national",))
        merged["parts"] = [{"chunk_id": "sec-급식::1", "page_start": 3, "page_end": 3},
                           {"chunk_id": "sec-급식::4", "page_start": 5, "page_end": 5}]

        class Merged(FakeSearch):
            def __call__(self, question, selection, **kwargs):
                out = super().__call__(question, selection, **kwargs)
                out["national"] = [merged]
                return out
        llm, search = FakeLLM(judged("sufficient", [1, 4])), Merged()
        graph = self.graph_module.build_graph(grouped_search=search, llm_call=llm)
        result = graph.invoke({"question": "혼자 사는데 밥 갖다주는 데 없나?", "session_id": None, "region": REGION})
        guide_source = [s for s in result["sources"] if s["source_type"] == "guideline"][0]
        self.assertEqual([p["chunk_id"] for p in guide_source["parts"]], ["sec-급식::1", "sec-급식::4"])

    def test_answer_is_told_when_no_local_policy_is_relevant(self):
        result, llm, _ = self.invoke(judged("partial", [4]))
        self.assertIn("현재 자료에서 찾지 못했습니다", llm.answer_prompts[0])
        self.assertIn("없다고 단정하지 마세요", llm.answer_prompts[0])
        self.assertEqual(result["retrieval_result"]["relevance"]["local_policy_found"], False)
        found, llm2, _ = self.invoke(judged("sufficient", [1]))
        self.assertNotIn("현재 자료에서 찾지 못했습니다", llm2.answer_prompts[0])

    def test_background_guidebook_text_is_not_read_as_a_current_benefit(self):
        # 2026-11-29 새 검증 문항: 경로우대 연혁(1982년 시내버스 무료)을 지금 혜택으로, 장기요양기관 실비 수납 기준을
        # 기저귀 비용 지원으로 안내함. 판정과 답변 지시문 모두에 막는 규칙이 있어야 한다.
        self.assertIn("과거에 시행된 제도를 지금의 혜택으로 보지 말고", EVIDENCE_PROMPT_V3)
        self.assertIn("이용자의 비용 지원으로 거꾸로 읽지 마세요", EVIDENCE_PROMPT_V3)
        # 2026-11-29: '인용 한 구간·한 줄 60자' 지시문은 조정용 58에서 판정이 여러 필드를 한 줄로 이어 붙여
        # 지역 정답이 30/30 -> 26/30 으로 떨어져 되돌렸다. 인용 형식 실패는 재질문·상위 판정이 받는다.
        self.assertNotIn("줄바꿈 없는 한 줄", EVIDENCE_PROMPT_V3)
        _, llm, _ = self.invoke(judged("sufficient", [1, 4]))
        self.assertIn("옛 제도 기록(연혁)", llm.answer_prompts[0])
        self.assertIn("비용을 지원해 준다고 바꿔 말하지 마세요", llm.answer_prompts[0])

    def test_answer_is_told_to_keep_who_the_benefit_is_for(self):
        # G003: 본인용 수당을 돌아가신 분의 배우자가 받을 수 있는 것처럼 안내함. 답변 입력에 대상자 규칙이 들어가야 한다.
        _, llm, _ = self.invoke(judged("sufficient", [1, 4]))
        self.assertIn("본인·배우자·유족·자녀처럼 정해져 있으면 그 대상을 그대로 말하세요", llm.answer_prompts[0])
        self.assertIn("그 금액을 그 사람의 혜택처럼 안내하지 마세요", llm.answer_prompts[0])

    def test_guidebook_program_is_not_called_the_regions_own_when_no_local_policy(self):
        # 옹진군 질문에 전국 무릎 수술 지원을 '옹진군에서도 … 있습니다'라고 안내함 (F002)
        _, llm, _ = self.invoke(judged("partial", [4]))
        self.assertIn("'○○군에서도 지원합니다'", llm.answer_prompts[0])
        _, llm, _ = self.invoke(judged("sufficient", [1]))
        self.assertNotIn("'○○군에서도 지원합니다'", llm.answer_prompts[0])

    def test_failed_judgement_gives_no_answer_from_evidence(self):
        result, llm, _ = self.invoke("JSON 이 아님")
        self.assertEqual(result["answer_status"], "no_evidence")
        self.assertEqual(llm.answer_prompts, [])
        self.assertEqual(result["retrieval_result"]["relevance"]["reason"], "format_error")
        self.assertNotIn("찾지 못했어요", result["answer"])   # '없음'이 아니라 '확인하기 어려움'으로 안내

    def test_judge_call_failure_tells_the_user_it_is_a_service_problem(self):
        # 2026-11-29: 판정 LLM 호출이 실패하면 '판단하기 어려워요, 더 알려 주세요'로 되묻지 않는다.
        from src.generation.llm import LLM_UNAVAILABLE_ANSWER
        with self.assertLogs("src.generation.llm", level="ERROR") as logs:
            result, llm, _ = self.invoke(RuntimeError("Incorrect API key provided: sk-secret"))
        self.assertEqual((result["answer_status"], result["answer"], result["sources"]), ("error", LLM_UNAVAILABLE_ANSWER, []))
        self.assertEqual(result["llm_error"], "evidence_check:RuntimeError")
        self.assertEqual(result["retrieval_result"]["relevance"], {"status": "failed", "reason": "llm_error"})
        self.assertEqual(llm.answer_prompts, [])
        self.assertNotIn("sk-secret", "".join(logs.output))   # 오류 본문(키 일부가 들어갈 수 있음)은 기록하지 않는다

    def test_intent_call_failure_is_not_a_clarifying_question(self):
        from src.generation.llm import LLM_UNAVAILABLE_ANSWER
        with patch("src.agents.intent_check.classify_intent", new=ORIGINAL_CLASSIFY), \
             patch("src.agents.intent_check.call_llm", side_effect=ConnectionError("down")), \
             self.assertLogs("src.generation.llm", level="ERROR"):
            result, llm, search = self.invoke(judged("sufficient", [1]))
        self.assertEqual((result["answer_status"], result["answer"], result["choices"]), ("error", LLM_UNAVAILABLE_ANSWER, []))
        self.assertEqual(result["llm_error"], "intent_check:ConnectionError")
        self.assertEqual((search.calls, llm.evidence_calls), ([], []))
        # 응답 형식만 틀린 경우는 예전처럼 되묻는다 (호출 실패와 구분)
        with patch("src.agents.intent_check.call_llm", return_value="JSON 아님"):
            out = ORIGINAL_CLASSIFY("뭐", [], REGION)
        self.assertEqual(out["intent"], "clarify")
        self.assertNotIn("llm_error", out)

    def test_unresolvable_region_ends_with_region_question(self):
        result, llm, search = self.invoke(judged("sufficient", [1]), region={"kind": "region", "sido_name": "광주"})
        self.assertIn("광주광역시인지 경기도 광주시인지", result["answer"])
        self.assertEqual((result["answer_status"], result["sources"]), ("no_evidence", []))
        self.assertEqual((search.calls, llm.evidence_calls, llm.answer_prompts), ([], [], []))

    def test_sido_only_and_nationwide_guidance(self):
        _, llm, _ = self.invoke(judged("sufficient", [1]), region={"kind": "region", "sido_name": "강원"})
        self.assertIn("시·도까지만 골랐습니다", llm.answer_prompts[0])
        data = json.loads(llm.answer_prompts[0].split("\n", 1)[0])
        self.assertIsNone(data["selected_region"])
        self.assertIn("시·군·구는 아직 모르므로 물어볼 수 있습니다", data["region_instructions"])
        _, llm, _ = self.invoke(judged("sufficient", [3]), region={"kind": "nationwide"})
        self.assertIn("사는 지역을 물어보세요", llm.answer_prompts[0])

    def test_urgent_question_never_reaches_search(self):
        result, llm, search = self.invoke(judged("sufficient", [1]), question="그만 살고 싶어.")
        self.assertEqual(result["answer_status"], "safety_response")
        self.assertEqual((search.calls, llm.evidence_calls), ([], []))

    def test_region_answer_skips_intent_and_resumes_the_original_question(self):
        intent_calls = []
        with patch("src.agents.intent_check.classify_intent",
                   side_effect=lambda question, history, region: intent_calls.append(question) or
                   {"intent": "clarify", "search_query": "", "clarification_question": "무엇이 필요하세요?\n1. 가\n2. 나"}):
            llm, search = FakeLLM(judged("sufficient", [1])), FakeSearch()
            graph = self.graph_module.build_graph(grouped_search=search, llm_call=llm, region_keys=lambda: REGION_KEYS)
            history = [{"role": "user", "content": "횡성 엄마가 밥을 못 챙겨 드세요."},
                       {"role": "assistant", "content": "화면에서 고르신 지역은 강원특별자치도 강릉시인데 … 어느 지역 기준으로 찾아 드릴까요?"}]
            out = graph.invoke({"question": "강원특별자치도 횡성군 기준", "session_id": None, "region": REGION_GN, "history": history})
            self.assertEqual(intent_calls, [])                                   # 의도 확인 LLM 을 부르지 않음
            self.assertEqual(search.calls[0][0], "횡성 엄마가 밥을 못 챙겨 드세요.")
            self.assertEqual(search.calls[0][1], R.select_region("강원", "횡성군"))
            self.assertEqual(out["answer_status"], "success")
            out = graph.invoke({"question": "모르겠어요", "session_id": None, "region": REGION_GN, "history": history})
            self.assertEqual(intent_calls, ["모르겠어요"])                       # 지역 이름이 없는 답은 평소처럼 의도 확인
            sido_only = {"kind": "region", "sido_name": "강원"}
            graph.invoke({"question": "횡성 말고요", "session_id": None, "region": sido_only, "history": history})
            self.assertEqual(intent_calls, ["모르겠어요", "횡성 말고요"])        # 거절은 선택이 아니다 (시도만 고른 화면에서도)

    def test_mode_is_chosen_when_the_graph_is_built(self):
        legacy_retriever = lambda question, mode="hybrid", k=12: {"documents": [], "graph_results": [], "has_evidence": False}  # noqa: E731
        nodes = lambda g: set(g.get_graph().nodes)  # noqa: E731
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RAG_RETRIEVAL_MODE", None)
            self.assertNotIn("region_clarify", nodes(self.graph_module.build_graph(retriever=legacy_retriever, llm_call=FakeLLM({}))))
            self.assertNotIn("region_clarify", nodes(self.graph_module.build_graph(mock=True)))
            with patch("src.retrieval.hybrid_retriever.retrieve_welfare", legacy_retriever, create=True):
                legacy = self.graph_module.build_graph(llm_call=FakeLLM({}))
            self.assertNotIn("region_clarify", nodes(legacy))
            os.environ.update({"RAG_RETRIEVAL_MODE": "v3", "QDRANT_COLLECTION": "col_a", "RAG_DATA_VERSION": "dv_a"})
            os.environ.pop("QDRANT_COLLECTION_NAME", None)
            v3 = self.graph_module.build_graph(llm_call=FakeLLM({}))
            self.assertIn("region_clarify", nodes(v3))
            self.assertNotIn("region_clarify", nodes(legacy))   # 이미 만든 그래프는 환경 변수가 바뀌어도 그대로다
            os.environ["RAG_RETRIEVAL_MODE"] = "v2"
            with self.assertRaises(RetrievalConfigError):
                self.graph_module.build_graph(llm_call=FakeLLM({}))
            os.environ["RAG_RETRIEVAL_MODE"] = "v3"
            os.environ.pop("RAG_DATA_VERSION")
            with self.assertRaises(RetrievalConfigError):       # v3 인데 데이터 버전이 없으면 그래프를 만들 때 바로 멈춘다
                self.graph_module.build_graph(llm_call=FakeLLM({}))

    def test_built_graph_keeps_searching_the_collection_it_was_built_with(self):
        seen, seen_keys = [], []

        def fake_search(question, selection, *, settings=None, **kwargs):
            seen.append((settings.collection, settings.data_version))
            return FakeSearch()(question, selection)

        env = {"RAG_RETRIEVAL_MODE": "v3", "QDRANT_COLLECTION": "col_a", "RAG_DATA_VERSION": "dv_a"}
        with patch.dict(os.environ, env, clear=False), patch("src.retrieval.grouped_search.search_grouped", fake_search),                 patch("src.retrieval.grouped_search.known_region_keys", lambda settings: seen_keys.append(settings.collection) or REGION_KEYS):
            os.environ.pop("QDRANT_COLLECTION_NAME", None)
            graph = self.graph_module.build_graph(llm_call=FakeLLM(judged("sufficient", [1])))
            os.environ.update({"QDRANT_COLLECTION": "col_b", "RAG_DATA_VERSION": "dv_b"})   # 만든 뒤에 환경 변수가 바뀜
            graph.invoke({"question": "밥 갖다주는 데 없나?", "session_id": None, "region": REGION})
            os.environ["RAG_RETRIEVAL_MODE"] = "legacy_v1"
            graph.invoke({"question": "밥 갖다주는 데 없나?", "session_id": None, "region": REGION})
        self.assertEqual(seen, [("col_a", "dv_a"), ("col_a", "dv_a")])
        self.assertEqual(seen_keys, ["col_a"])   # 지역 이름 목록도 그래프를 만들 때의 컬렉션에서, 한 번만 받는다


if __name__ == "__main__":
    unittest.main()
