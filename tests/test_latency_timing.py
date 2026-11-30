"""답변 속도 측정 기록·데우기 시험 (LLM·DB 없이)."""
import logging
import os
import unittest
from unittest import mock

from src.agents import timing as T
from src.agents import warmup as W


class TimingLogTest(unittest.TestCase):
    def test_stage_llm_and_total_share_trace_without_text(self):
        def node(state):
            T.record_llm_call("gpt-4.1-mini", 0.5, True)
            return {"answer": "비밀 답변"}

        wrapped = T.timed_node("evidence_check", node)
        with self.assertLogs("silvertalk.timing", level="INFO") as cm, T.request_trace() as trace:
            self.assertEqual(wrapped({"question": "엄마 기초연금 질문 원문"}), {"answer": "비밀 답변"})
        joined = "\n".join(cm.output)
        self.assertIn(f"trace={trace} llm stage=evidence_check model=gpt-4.1-mini", joined)
        self.assertIn(f"trace={trace} stage=evidence_check seconds=", joined)
        self.assertIn("total seconds=", joined)
        self.assertIn("llm_calls=1", joined)
        self.assertNotIn("질문 원문", joined)
        self.assertNotIn("비밀 답변", joined)

    def test_node_error_still_logged_and_raised(self):
        def bad(state):
            raise RuntimeError("x")

        with self.assertLogs("silvertalk.timing", level="INFO") as cm, self.assertRaises(RuntimeError):
            with T.request_trace():
                T.timed_node("welfare_answer", bad)({})
        self.assertTrue(any("ok=False" in line for line in cm.output))

    def test_can_disable(self):
        with mock.patch.dict(os.environ, {"CHAT_TIMING_LOG": "false"}):
            logger = logging.getLogger("silvertalk.timing")
            with mock.patch.object(logger, "info") as info:
                with T.request_trace():
                    T.timed_node("safety", lambda s: s)({})
            info.assert_not_called()

    def test_wrapped_node_keeps_signature_name(self):
        def safety_node(state):
            return state
        self.assertEqual(T.timed_node("safety", safety_node).__name__, "safety_node")


class WarmupTest(unittest.TestCase):
    def setUp(self):
        W._started = False

    def tearDown(self):
        W._started = False

    def test_disabled_does_nothing(self):
        with mock.patch.dict(os.environ, {"WARMUP_ON_START": "false"}), mock.patch.object(W, "run_warmup") as run:
            self.assertFalse(W.start_warmup(1))
        run.assert_not_called()

    def test_runs_once_and_skips_outside_v3(self):
        with mock.patch("src.retrieval.config.resolve_mode", return_value=("legacy_v1", True)):
            self.assertEqual(W.run_warmup(), {"skipped": "not v3"})
            self.assertEqual(W.run_warmup(), {})   # 두 번째는 돌지 않음

    def test_step_failure_recorded_without_message(self):
        results = {}
        W._step("neo4j", lambda: (_ for _ in ()).throw(ConnectionError("password=abc")), results)
        self.assertTrue(results["neo4j"].startswith("failed ConnectionError"))
        self.assertNotIn("password", results["neo4j"])


if __name__ == "__main__":
    unittest.main()
