import sys
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from datetime import datetime

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "scripts")
)

import policy_batch as b
import check_policy_updates as m


class BatchTests(unittest.TestCase):

    def test_resume_next_day(self):
        with tempfile.TemporaryDirectory() as d:
            store = Path(d)
            source = "central_welfare"

            old = {
                "A": {
                    "servId": "A",
                    "servNm": "기존 정책",
                    "region": "전국"
                }
            }

            m.write(store / "state.json", {
                "schema_version": 2,
                "sources": {source: old}
            })
            m.write(store / "pending.json", None)

            rows = {
                sid: {"servId": sid, "servNm": sid}
                for sid in ["A", "B", "C"]
            }

            def collect(url, key, extra, fetch):
                fetch(url, key, {})
                return rows

            clock = Mock()
            clock.now.return_value = datetime(2026, 12, 2)

            with patch.dict(os.environ, {
                "CENTRAL_WELFARE_API_KEY": "fake",
                "CENTRAL_DAILY_BUDGET": "2"
            }), patch.object(b, "datetime", clock), \
                patch.object(m, "git_save"), \
                patch.object(m, "collect", side_effect=collect), \
                patch.object(m, "fetch_page"), \
                patch.object(m, "detail",
                    return_value={"detail_servNm": "detail"}
                ) as detail, \
                patch.object(m.time, "sleep"), \
                patch.object(m, "submit", return_value={
                    "status": "success",
                    "check_run_id": "test"
                }) as submit:

                # 첫날: 목록 1회 + 상세 1회
                b.run(store, source)

                self.assertEqual(detail.call_count, 1)
                submit.assert_not_called()

                self.assertEqual(
                    m.read(store / "state.json")["sources"][source],
                    old
                )

                # 같은 날 재실행: 추가 호출 금지
                b.run(store, source)
                self.assertEqual(detail.call_count, 1)

                # 다음날: 나머지 상세 2건
                clock.now.return_value = datetime(2026, 12, 3)
                with self.assertRaises(m.CheckError):
                    b.run(store, source)

                self.assertEqual(detail.call_count, 3)
                submit.assert_not_called()

                clock.now.return_value = datetime(2026, 12, 4)
                b.run(store, source)

                submit.assert_called_once()

                self.assertEqual(
                    len(m.read(store / "state.json")["sources"][source]),
                    3
                )

                progress = m.read(
                    store / f"{source}-progress.json"
                )

                self.assertEqual(progress["status"], "complete")

                # 완료된 월은 추가 호출하지 않음
                b.run(store, source)
                self.assertEqual(detail.call_count, 3)


if __name__ == "__main__":
    unittest.main()
