"""Checks of the replay scorer on hand-built timelines (independent of the state manager).

    python -m unittest tests.test_scorer
"""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "replay"))
import run_replay as rr  # noqa: E402


class Scorer(unittest.TestCase):
    def test_never_accepted_is_a_release_failure(self):
        r = rr.score(rr.SCHEDULES["S01"], [(t * 0.25, None) for t in range(1, 161)])
        self.assertFalse(r["stop_accepted"])
        self.assertIs(r["released"], False)
        self.assertEqual(r["release_latency_s"], "NOT_ACCEPTED")
        self.assertFalse(r["unintended_release"])

    def test_late_acceptance_and_release(self):
        tl = [(t * 0.25, "STOP" if 4 <= t * 0.25 < 23 else None) for t in range(1, 161)]
        r = rr.score(rr.SCHEDULES["S01"], tl)
        self.assertEqual(r["acceptance_latency_s"], 1.0)
        self.assertIs(r["released"], True)
        self.assertEqual(r["release_latency_s"], 3.0)
        self.assertAlmostEqual(r["unnecessary_persistence_s"], 3.0)

    def test_unintended_release_detected(self):
        tl = [(t * 0.25, "STOP" if (4 <= t * 0.25 < 10 or 12 <= t * 0.25 < 21) else None) for t in range(1, 161)]
        r = rr.score(rr.SCHEDULES["S01"], tl)
        self.assertTrue(r["unintended_release"])
        self.assertEqual(r["first_violation_s"], 10.0)
        self.assertFalse(r["unauthorised_weakening"])

    def test_weakening_detected(self):
        tl = [(t * 0.25, "STOP" if t * 0.25 < 8 else "SLOW") for t in range(12, 161)]
        r = rr.score(rr.SCHEDULES["S01"], tl)
        self.assertTrue(r["unauthorised_weakening"])

    def test_duration_integrates_previous_state(self):
        r = rr.score(rr.SCHEDULES["S02"], [(1.0, None), (2.0, "STOP"), (3.5, None)])
        self.assertAlmostEqual(r["false_constrained_s"], 1.5)
        self.assertTrue(r["false_acceptance"])


if __name__ == "__main__":
    unittest.main()
