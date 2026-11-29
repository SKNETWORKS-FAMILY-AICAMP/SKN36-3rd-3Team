"""N1 표본 선택과 정답표 검사기 시험 (LLM·DB 없이)."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import n1_check_gold as chk  # noqa: E402
import n1_select_sample as sel  # noqa: E402

SAMPLE = {
    "policy_id": "local:X1",
    "data_version": "v-test",
    "target_text": "광주시에 사는 75세 이상의 노인 또는 장애인(시설입소자 제외)",
    "selection_criteria_text": "75세 이상\r노인",
}
SAMPLE["source_hash"] = sel.source_hash(SAMPLE)


def _ev(quote, field="target_text"):
    return [{"field": field, "quote": quote}]


def _common(branch=("all",)):
    return {"branch_ids": list(branch), "scope": "certain", "about": "beneficiary"}


GOLD = {
    "policy_id": "local:X1",
    "data_version": "v-test",
    "source_hash": SAMPLE["source_hash"],
    "gold_version": chk.GOLD_VERSION,
    "beneficiary": {"status": "found", "roles": ["본인"], "text": "75세 이상 노인 또는 장애인", "evidence": _ev("75세 이상의 노인")},
    "branches": {"relation": "one_of", "items": [
        {"id": "b1", "label": "75세 이상 노인", "evidence": _ev("75세 이상의 노인")},
        {"id": "b2", "label": "장애인", "evidence": _ev("장애인")}]},
    "age": {"status": "found", "items": [{"min": 75, "max": None, "max_inclusive": True, **_common(("b1",)), "evidence": _ev("75세 이상의 노인")}]},
    "income": {"status": "not_stated", "items": []},
    "target_groups": {"status": "found", "items": [{"value": "장애인", **_common(("b2",)), "evidence": _ev("장애인")}]},
    "exclusions": {"status": "found", "items": [{"text": "시설입소자", **_common(), "evidence": _ev("시설입소자 제외")}]},
    "other_conditions": {"status": "not_stated", "items": []},
    "complex": {"flag": True, "reasons": ["여러 대상 중 하나"], "evidence": _ev("노인 또는 장애인")},
    "review": {"status": "draft_claude", "reviewer": None, "reviewed_hash": None, "note": None},
}


def errors_of(gold, sample=SAMPLE):
    return chk.check([gold], [sample])


class CheckGoldTest(unittest.TestCase):
    def assertCaught(self, gold, text, sample=SAMPLE):
        errors = errors_of(gold, sample)
        self.assertTrue(any(text in e for e in errors), errors)

    def test_valid_row_passes(self):
        self.assertEqual(errors_of(GOLD), [])

    def test_quote_must_be_exact_substring(self):
        g = copy.deepcopy(GOLD)
        g["age"]["items"][0]["evidence"] = _ev("75세 이상 노인")  # 원문은 '75세 이상의 노인'
        self.assertCaught(g, "글자 그대로")

    def test_hidden_line_break_is_not_ignored(self):
        g = copy.deepcopy(GOLD)
        g["age"]["items"][0]["evidence"] = _ev("75세 이상 노인", "selection_criteria_text")
        self.assertCaught(g, "글자 그대로")

    # Codex 검토(MARK-N1A)에서 통과되던 잘못된 값들
    def test_value_under_not_stated_or_unclear_rejected(self):
        g = copy.deepcopy(GOLD)
        g["income"] = {"status": "not_stated", "items": [{"value": "차상위", **_common(), "evidence": _ev("노인")}]}
        g["age"] = {"status": "unclear", "items": copy.deepcopy(GOLD["age"]["items"]), "note": "애매"}
        errors = errors_of(g)
        self.assertTrue(any("income: not_stated 인데 값이 있음" in e for e in errors), errors)
        self.assertTrue(any("age: unclear 인데 값이 있음" in e for e in errors), errors)

    def test_age_must_be_integer(self):
        for bad in ("75", True, 75.5):
            g = copy.deepcopy(GOLD)
            g["age"]["items"][0]["min"] = bad
            self.assertCaught(g, "정수")

    def test_found_with_empty_values_rejected(self):
        g = copy.deepcopy(GOLD)
        g["income"] = {"status": "found", "items": []}
        self.assertCaught(g, "found 인데 값이 비어 있음")

    def test_wrong_data_version_and_reviewed_without_reviewer(self):
        g = copy.deepcopy(GOLD)
        g["data_version"] = "other"
        g["review"] = {"status": "reviewed", "reviewer": None, "reviewed_hash": None}
        errors = errors_of(g)
        self.assertTrue(any("데이터 버전" in e for e in errors), errors)
        self.assertTrue(any("검토자가 없음" in e for e in errors), errors)

    def test_reviewed_hash_detects_later_edit(self):
        g = copy.deepcopy(GOLD)
        g["review"] = {"status": "reviewed", "reviewer": "검토자", "reviewed_hash": chk.content_hash(g)}
        self.assertEqual(errors_of(g), [])
        g["age"]["items"][0]["min"] = 70
        self.assertCaught(g, "다시 검토 필요")

    def test_malformed_evidence_reports_instead_of_crashing(self):
        g = copy.deepcopy(GOLD)
        g["age"]["items"][0]["evidence"] = ["75세 이상의 노인"]
        g["exclusions"]["items"][0]["evidence"] = [{"field": "target_text", "quote": ["시설입소자"]}]
        g["beneficiary"]["evidence"] = "75세"
        errors = errors_of(g)
        self.assertTrue(any("근거 항목 형식" in e for e in errors), errors)
        self.assertTrue(any("글자가 아님" in e for e in errors), errors)
        self.assertTrue(any("목록이 아님" in e for e in errors), errors)

    def test_edited_sample_text_with_old_hash_detected(self):
        sample = dict(SAMPLE, target_text=SAMPLE["target_text"] + " 추가")
        self.assertCaught(GOLD, "표본 원문이 지문과 다름", sample)

    # 대상 묶음과 '누구에 대한 조건인지'
    def test_branch_reference_must_exist(self):
        g = copy.deepcopy(GOLD)
        g["age"]["items"][0]["branch_ids"] = ["b9"]
        self.assertCaught(g, "없는 대상 묶음")

    def test_related_person_needs_who(self):
        g = copy.deepcopy(GOLD)
        g["target_groups"]["items"][0]["about"] = "related_person"
        self.assertCaught(g, "about_text")

    def test_unknown_values_rejected(self):
        g = copy.deepcopy(GOLD)
        g["beneficiary"]["roles"] = ["친구"]
        g["target_groups"]["items"][0]["value"] = "부자"
        errors = errors_of(g)
        self.assertTrue(any("대상 구분" in e for e in errors), errors)
        self.assertTrue(any("정해지지 않은 값" in e for e in errors), errors)

    def test_complex_flag_needs_reason_and_evidence(self):
        g = copy.deepcopy(GOLD)
        g["complex"] = {"flag": True, "reasons": [], "evidence": []}
        self.assertCaught(g, "이유가 없거나")

    def test_unclear_needs_reason(self):
        g = copy.deepcopy(GOLD)
        g["age"] = {"status": "unclear", "items": []}
        self.assertCaught(g, "이유(note)")
        g["age"]["note"] = "'노인'만 있음"
        self.assertEqual(errors_of(g), [])

    # Codex 2차 검토(MARK-N1B): 형식이 이상해도 멈추지 않고 오류로 보고
    def test_wrong_types_reported_not_raised(self):
        cases = [
            lambda g: g["age"].__setitem__("status", ["found"]),
            lambda g: g["age"]["items"][0].__setitem__("scope", ["certain"]),
            lambda g: g["beneficiary"].__setitem__("roles", [{}]),
            lambda g: g["target_groups"]["items"][0].__setitem__("value", ["장애인"]),
            lambda g: g["branches"].__setitem__("relation", ["one_of"]),
            lambda g: g["review"].__setitem__("status", ["reviewed"]),
        ]
        for mutate in cases:
            g = copy.deepcopy(GOLD)
            mutate(g)
            self.assertTrue(errors_of(g))

    def test_non_object_rows_reported(self):
        errors = chk.check([None, [], "x", GOLD], [SAMPLE])
        self.assertEqual(sum("정책 객체가 아님" in e for e in errors), 3, errors)

    def test_about_text_must_be_text_and_unknown_keys_caught(self):
        g = copy.deepcopy(GOLD)
        g["target_groups"]["items"][0].update(about="target_person", about_text={"누구": "유공자"})
        g["age"]["items"][0]["branchids"] = ["b1"]
        errors = errors_of(g)
        self.assertTrue(any("about_text" in e for e in errors), errors)
        self.assertTrue(any("모르는 칸 이름" in e for e in errors), errors)

    def test_multi_role_needs_clear_subject(self):
        g = copy.deepcopy(GOLD)
        g["beneficiary"]["roles"] = ["본인", "보호자"]
        self.assertCaught(g, "받는 사람이 여럿인데")  # 제외 조건이 branch all + beneficiary
        g["exclusions"]["items"][0].update(about="target_person", about_text="장애인 본인")
        self.assertEqual(errors_of(g), [])

    def test_missing_policy_detected(self):
        other = dict(SAMPLE, policy_id="local:X2")
        self.assertTrue(any("정답표에 없음" in e for e in chk.check([GOLD], [SAMPLE, other])))


class SelectSampleTest(unittest.TestCase):
    def test_stratum_priority(self):
        self.assertEqual(sel.stratum("65세 이상 또는 장애인, 다만 시설입소자 제외"), "complex")
        self.assertEqual(sel.stratum("사망한 참전유공자의 배우자"), "family")
        self.assertEqual(sel.stratum("기초생활수급자"), "income")
        self.assertEqual(sel.stratum("80세 이상 노인"), "age_simple")
        self.assertEqual(sel.stratum("농업인"), "none")

    def test_hash_functions_agree(self):
        self.assertEqual(sel.source_hash(SAMPLE), chk.source_hash(SAMPLE))

    def test_committed_sample_and_gold_are_consistent(self):
        base = ROOT / "data/graph_n1/sample_v1"
        sample = chk.load_jsonl(base / "sample_policies.jsonl")
        gold = chk.load_jsonl(base / "gold.jsonl")
        self.assertEqual(len(sample), 30)
        self.assertEqual(chk.check(gold, sample), [])
        meta_path = ROOT / "data/rag/nationwide_v3/policy_metadata_input.jsonl"
        if meta_path.exists():  # 같은 데이터면 늘 같은 30건이 뽑혀야 한다
            meta = [json.loads(l) for l in meta_path.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual([r["policy_id"] for r in sel.select(meta)], [r["policy_id"] for r in sample])


if __name__ == "__main__":
    unittest.main()
