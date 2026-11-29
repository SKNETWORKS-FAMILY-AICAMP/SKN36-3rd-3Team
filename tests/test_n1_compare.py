"""N1 추출 비교·추출 스크립트 시험 (LLM 호출 없이)."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import n1_check_gold as chk  # noqa: E402
import n1_compare as cmp  # noqa: E402
import n1_extract as ext  # noqa: E402

BASE = ROOT / "data/graph_n1/sample_v1"
GOLD = {g["policy_id"]: g for g in chk.load_jsonl(BASE / "gold.jsonl")}
SAMPLE = {s["policy_id"]: s for s in chk.load_jsonl(BASE / "sample_policies.jsonl")}


def run(pid, mutate):
    g = GOLD[pid]
    e = copy.deepcopy(g)
    mutate(e)
    return cmp.compare_row(g, e, SAMPLE[pid])


def kinds(r):
    return [k for k, _ in r["critical"]]


class CompareTest(unittest.TestCase):
    def test_identical_has_no_differences(self):
        for pid, g in GOLD.items():
            r = cmp.compare_row(g, copy.deepcopy(g), SAMPLE[pid])
            self.assertEqual((r["critical"], r["needs_review"], r["notes"]), ([], [], []), pid)
            self.assertTrue(all(r["agree"].values()), pid)

    def test_renamed_branch_ids_still_match(self):
        def rename(e):
            m = {"b1": "x1", "b2": "x2"}
            for b in e["branches"]["items"]:
                b["id"] = m[b["id"]]
            for f in cmp.ITEM_FIELDS:
                for it in e[f]["items"]:
                    it["branch_ids"] = [m.get(i, i) for i in it["branch_ids"]]
        r = run("local:WLF00006108", rename)
        self.assertEqual(r["critical"], [])
        self.assertTrue(all(r["agree"].values()))

    def test_spouse_read_as_self_is_c1(self):
        self.assertIn("C1", kinds(run("local:WLF00000891", lambda e: e["beneficiary"].__setitem__("roles", ["본인"]))))

    def test_unclear_recipient_confirmed_is_c1(self):
        self.assertIn("C1", kinds(run("local:WLF00000131", lambda e: e["beneficiary"].update(status="found", roles=["유족"]))))

    def test_wrong_age_is_c2(self):
        self.assertIn("C2", kinds(run("local:WLF00006717", lambda e: e["age"]["items"][0].__setitem__("min", 65))))

    def test_other_persons_condition_as_beneficiary_is_c3(self):
        def m(e):
            for it in e["target_groups"]["items"]:
                it["about"] = "beneficiary"
                it.pop("about_text", None)
        self.assertIn("C3", kinds(run("local:WLF00000891", m)))

    def test_unclear_age_confirmed_is_c4(self):
        r = run("local:WLF00000414", lambda e: e.__setitem__("age", {"status": "found", "items": [{"min": 65, "max": None, "max_inclusive": True, "branch_ids": ["all"]}]}))
        self.assertIn("C4", kinds(r))

    # Codex 검토(MARK-N1D)에서 '전부 일치'로 나오던 변형들
    def test_swapped_branch_ages_is_c5(self):
        def swap(e):
            a, b = e["age"]["items"]
            a["branch_ids"], b["branch_ids"] = b["branch_ids"], a["branch_ids"]
        self.assertIn("C5", kinds(run("local:WLF00006108", swap)))

    def test_uncertain_scope_made_certain_is_c4(self):
        def m(e):
            for it in e["age"]["items"]:
                it["scope"] = "certain"
        self.assertIn("C4", kinds(run("local:WLF00004601", m)))

    def test_income_percent_change_is_c2(self):
        self.assertIn("C2", kinds(run("local:WLF00005546", lambda e: e["income"]["items"][0].__setitem__("median_income_pct_max", 200))))

    def test_dropped_exclusion_is_c6(self):
        r = run("local:WLF00006717", lambda e: e["exclusions"]["items"].pop())
        self.assertIn("C6", kinds(r))
        self.assertFalse(r["agree"]["exclusions"])

    def test_relation_change_disagrees(self):
        r = run("local:WLF00006108", lambda e: e["branches"].__setitem__("relation", "priority"))
        self.assertFalse(r["agree"]["branches"])
        self.assertTrue(r["notes"])

    def test_changed_who_text_needs_review(self):
        def m(e):
            for it in e["target_groups"]["items"]:
                it["about_text"] = "사망한 자녀"
        r = run("local:WLF00000891", m)
        self.assertTrue(any("사망한 자녀" in x for x in r["needs_review"]))

    def test_dropped_other_condition_disagrees(self):
        r = run("local:WLF00006717", lambda e: e["other_conditions"]["items"].pop())
        self.assertFalse(r["agree"]["other_conditions"])

    # Codex 검토(MARK-N1E)에서 '전부 일치'로 나오던 변형들
    def test_ambiguous_branch_evidence_is_not_auto_matched(self):
        def m(e):
            whole = [{"field": "selection_criteria_text", "quote": SAMPLE["local:WLF00006108"]["selection_criteria_text"]}]
            for b in e["branches"]["items"]:
                b["evidence"] = whole
            a, b = e["age"]["items"]
            a["branch_ids"], b["branch_ids"] = b["branch_ids"], a["branch_ids"]
        r = run("local:WLF00006108", m)
        self.assertFalse(all(r["agree"].values()))
        self.assertTrue(r["needs_review"])

    def test_invented_number_in_detail_is_c2(self):
        def m(e):
            for it in e["target_groups"]["items"]:
                it["detail"] = "4~6급 등록 장애인"
        r = run("local:WLF00001659", m)
        self.assertIn("C2", kinds(r))
        self.assertFalse(r["agree"]["target_groups"])

    def test_invented_year_in_text_is_c2(self):
        def m(e):
            for it in e["other_conditions"]["items"]:
                it["text"] = it["text"].replace("2025", "2026")
        r = run("local:WLF00006178", m)
        self.assertIn("C2", kinds(r))
        self.assertFalse(r["agree"]["other_conditions"])

    def test_reworded_summary_needs_review_not_auto_agree(self):
        r = run("local:WLF00006717", lambda e: e["exclusions"]["items"][0].__setitem__("text", "시설에 사는 분"))
        self.assertEqual(r["critical"], [])
        self.assertFalse(r["agree"]["exclusions"])
        self.assertTrue(r["needs_review"])

    # Codex 검토(MARK-N1F)
    def test_changed_recipient_text_needs_review(self):
        r = run("local:WLF00000891", lambda e: e["beneficiary"].__setitem__("text", "사망 참전유공자 본인이 수당을 받음"))
        self.assertFalse(r["agree"]["beneficiary"])
        self.assertTrue(r["needs_review"])

    def test_swapped_branch_labels_need_review(self):
        def m(e):
            a, b = e["branches"]["items"]
            a["label"], b["label"] = b["label"], a["label"]
        r = run("local:WLF00006108", m)
        self.assertFalse(r["agree"]["branches"])
        self.assertTrue(r["needs_review"])

    def test_duplicate_and_outside_ids_reported(self):
        pid = "local:WLF00006717"
        wrong = copy.deepcopy(GOLD[pid])
        wrong["age"]["items"][0]["min"] = 65
        rep = cmp.compare_run({pid: GOLD[pid]}, {pid: SAMPLE[pid]}, [GOLD[pid], wrong, dict(GOLD[pid], policy_id="local:NOPE")])
        self.assertEqual(rep["duplicates"], [pid])
        self.assertIn(pid, rep["format_failures"])
        self.assertEqual(rep["outside_sample"], ["local:NOPE"])
        self.assertEqual(rep["compared"], 0)

    def test_malformed_rows_counted_as_failures_not_crash(self):
        pid = "local:WLF00006717"
        bad = copy.deepcopy(GOLD[pid])
        bad["age"] = ["65세"]
        rep = cmp.compare_run({pid: GOLD[pid]}, {pid: SAMPLE[pid], "local:WLF00000891": SAMPLE["local:WLF00000891"]},
                              [bad, None, "x"])
        self.assertIn(pid, rep["format_failures"])
        self.assertEqual(rep["missing"], ["local:WLF00000891"])
        self.assertEqual(rep["expected"], 2)

    def test_compare_row_survives_garbage(self):
        g = GOLD["local:WLF00006717"]
        for bad in ({}, {"age": "65세", "beneficiary": [], "branches": None, "income": {"items": "x"}}):
            r = cmp.compare_row(g, {"policy_id": g["policy_id"], **bad}, SAMPLE[g["policy_id"]])
            self.assertFalse(all(r["agree"].values()))


class ExtractTest(unittest.TestCase):
    def test_wrap_keeps_ids_and_marks_unreviewed(self):
        s = next(iter(SAMPLE.values()))
        row = ext.wrap(s, {"age": {"status": "not_stated", "items": []}}, {"run_id": "t"})
        self.assertEqual(row["source_hash"], s["source_hash"])
        self.assertEqual(row["gold_version"], chk.GOLD_VERSION)
        self.assertEqual(row["review"]["status"], "llm_extracted")
        self.assertIsNone(row["beneficiary"])  # LLM 이 빠뜨린 칸은 검사기가 잡도록 비워 둠

    def test_prompt_has_no_sample_policy_text(self):
        for s in SAMPLE.values():  # 시험 표본 원문이 프롬프트 예시로 새면 안 됨
            self.assertNotIn(s["title"], ext.SYSTEM)

    def test_preflight_passes_on_committed_files(self):
        info = ext.preflight(BASE / "sample_policies.jsonl", BASE / "gold.jsonl")
        self.assertEqual(info["policies"], 30)
        self.assertEqual(len(info["sample_sha256"]), 64)

    def test_safe_error_hides_message(self):
        class FakeErr(Exception):
            status_code = 401
        text = ext.safe_error(FakeErr("Incorrect API key provided: sk-abc123"))
        self.assertNotIn("sk-", text)
        self.assertIn("401", text)


if __name__ == "__main__":
    unittest.main()
