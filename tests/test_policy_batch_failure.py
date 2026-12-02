
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "scripts")
)

import policy_batch as batch
import check_policy_updates as m


class FailureTests(unittest.TestCase):

    def test_failure_report_preserves_snapshot(self):

        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)

            original = {
                "schema_version": 2,
                "sources": {
                    "central_welfare": {
                        "A": {
                            "servId": "A",
                            "servNm": "기존 정책",
                            "region": "전국"
                        }
                    }
                }
            }

            m.write(store / "state.json", original)
            m.write(store / "pending.json", None)

            sent = []

            def fake_submit(data, *args):
                sent.append(data)
                return {
                    "status": "success",
                    "check_run_id": "test-failure"
                }

            with patch.dict(
                "os.environ",
                {"CENTRAL_WELFARE_API_KEY": "test-key"}
            ), patch.object(
                m, "git_save"
            ), patch.object(
                m, "collect",
                side_effect=m.CheckError("API transport failure")
            ), patch.object(
                m, "submit", side_effect=fake_submit
            ):
                with self.assertRaises(m.CheckError):
                    batch.run(store, "central_welfare")

            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["status"], "failed")
            self.assertFalse(sent[0]["collection_complete"])
            self.assertEqual(sent[0]["changes"], [])

            for field in [
                "added_count",
                "modified_count",
                "deleted_count"
            ]:
                self.assertEqual(sent[0][field], 0)

            self.assertEqual(
                m.read(store / "state.json"),
                original
            )

            self.assertIsNone(
                m.read(store / "pending.json")
            )

            self.assertEqual(
                len(list((store / "runs").glob("*.json"))),
                1
            )



    def test_failure_report_recovery(self):

        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)

            original = {
                "schema_version": 2,
                "sources": {
                    "central_welfare": {}
                }
            }

            m.write(store / "state.json", original)
            m.write(store / "pending.json", None)

            with patch.dict(
                "os.environ",
                {"CENTRAL_WELFARE_API_KEY": "test-key"}
            ), patch.object(
                m, "git_save"
            ), patch.object(
                m, "collect",
                side_effect=m.CheckError("API failure")
            ), patch.object(
                m, "submit",
                side_effect=m.CheckError("Django unavailable")
            ):
                with self.assertRaises(m.CheckError):
                    batch.run(store, "central_welfare")

            pending = m.read(store / "pending.json")

            self.assertIsNotNone(pending)
            self.assertEqual(
                pending["payload"]["status"], "failed"
            )

            sent = []

            def recovered_submit(data, *args):
                sent.append(data)
                return {
                    "status": "success",
                    "check_run_id": "recovered"
                }

            with patch.dict(
                "os.environ",
                {"CENTRAL_WELFARE_API_KEY": "test-key"}
            ), patch.object(
                m, "git_save"
            ), patch.object(
                m, "submit",
                side_effect=recovered_submit
            ), patch.object(
                m, "collect"
            ) as collector:

                batch.run(store, "central_welfare")
                collector.assert_not_called()

            self.assertEqual(sent, [pending["payload"]])
            self.assertIsNone(
                m.read(store / "pending.json")
            )
            self.assertEqual(
                m.read(store / "state.json"), original
            )


if __name__ == "__main__":
    unittest.main()
