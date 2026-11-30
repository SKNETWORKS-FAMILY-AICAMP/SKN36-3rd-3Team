"""함께 받기·다시 받기 제한 문장 읽기 (LLM·DB 없이)."""
import json
import tempfile
import unittest
from pathlib import Path

from backend.src.services import benefit_restrictions as br


class RestrictionsForTest(unittest.TestCase):
    def setUp(self):
        br._load.cache_clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        (self.base / "v1").mkdir()
        rows = [{"policy_id": "local:A", "data_version": "v1", "restrictions": [
            {"field": "target_text", "quote": "보훈예우수당과 중복 불가", "kind": "중복 불가"},
            {"field": "target_text", "quote": "원문에 없는 문장", "kind": "기타"},
        ]}]
        (self.base / "v1" / "accepted.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

    def tearDown(self):
        br._load.cache_clear()
        self.tmp.cleanup()

    def test_only_quotes_present_in_current_text(self):
        texts = {"target_text": "사망한 참전유공자의 배우자\r\n(보훈예우수당과 중복 불가)"}
        got = br.restrictions_for("local:A", "v1", texts, base_dir=self.base)
        self.assertEqual([g["quote"] for g in got], ["보훈예우수당과 중복 불가"])

    def test_text_changed_drops_quote(self):
        self.assertEqual(br.restrictions_for("local:A", "v1", {"target_text": "바뀐 원문"}, base_dir=self.base), [])

    def test_other_version_or_missing_file_is_empty(self):
        self.assertEqual(br.restrictions_for("local:A", "v2", {"target_text": "보훈예우수당과 중복 불가"}, base_dir=self.base), [])

    def test_broken_file_is_empty_not_error(self):
        (self.base / "v1" / "accepted.jsonl").write_text("{깨진 줄", encoding="utf-8")
        br._load.cache_clear()
        self.assertEqual(br.restrictions_for("local:A", "v1", {"target_text": "보훈예우수당과 중복 불가"}, base_dir=self.base), [])

    def _write(self, rows):
        (self.base / "v1" / "accepted.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        br._load.cache_clear()

    def test_malformed_rows_disable_whole_file(self):
        good = {"policy_id": "local:A", "data_version": "v1", "restrictions": [{"field": "target_text", "quote": "보훈예우수당과 중복 불가", "kind": "중복 불가"}]}
        texts = {"target_text": "보훈예우수당과 중복 불가"}
        for bad in (["목록 줄"], {"policy_id": "local:B", "data_version": "v1", "restrictions": ["문자열 항목"]},
                    {"policy_id": "local:B", "data_version": "v1", "restrictions": "목록 아님"},
                    {"policy_id": "local:B", "data_version": "v1", "restrictions": [{"field": "nope", "quote": "x", "kind": "기타"}]},
                    {"policy_id": "local:B", "data_version": "v1", "restrictions": [{"field": "target_text", "quote": "x", "kind": "이상한 종류"}]}):
            self._write([good, bad])
            self.assertEqual(br.restrictions_for("local:A", "v1", texts, base_dir=self.base), [], bad)

    def test_row_with_other_version_disables_file(self):
        self._write([{"policy_id": "local:A", "data_version": "v0", "restrictions": [{"field": "target_text", "quote": "보훈예우수당과 중복 불가", "kind": "중복 불가"}]}])
        self.assertEqual(br.restrictions_for("local:A", "v1", {"target_text": "보훈예우수당과 중복 불가"}, base_dir=self.base), [])

    def test_real_file_matches_policy_text(self):
        # 실제 생성 파일: 인용이 원문(policy_metadata_input) 칸에 있어야 함
        root = Path(__file__).resolve().parents[1]
        acc = root / "data/derived/benefit_restrictions/nationwide_2026_11_26_6efc3b7671b3/accepted.jsonl"
        meta = root / "data/rag/nationwide_v3/policy_metadata_input.jsonl"
        if not (acc.exists() and meta.exists()):
            self.skipTest("데이터 없음")
        src = {json.loads(l)["policy_id"]: json.loads(l) for l in meta.read_text(encoding="utf-8").splitlines() if l.strip()}
        for line in acc.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            self.assertEqual(row["data_version"], "nationwide_2026_11_26_6efc3b7671b3")
            for it in row["restrictions"]:
                self.assertNotIn("원칙", it["quote"])
                self.assertIn(it["quote"], src[row["policy_id"]][it["field"]], row["policy_id"])
                self.assertLessEqual(len(it["quote"]), 200)


if __name__ == "__main__":
    unittest.main()
