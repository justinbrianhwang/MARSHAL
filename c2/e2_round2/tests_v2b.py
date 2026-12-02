"""Tests for the DEV-2 fit and period-independent C7 release rule."""
from __future__ import annotations

import csv
import unittest
from pathlib import Path

from manager_v2 import DirectiveStateManager, Observation, Params

HERE = Path(__file__).resolve().parent


def release_trace(duration_release):
    manager = DirectiveStateManager(Params(theta=(("STOP", 2.0), ("SLOW", 2.0),
                                                    ("DETOUR_LEFT", 2.0),
                                                    ("DETOUR_RIGHT", 2.0),
                                                    ("PROCEED", 2.0)),
                                           alpha_max=5.0,
                                           duration_release=duration_release))
    for index in range(12):
        tick = round(0.5 + index * 0.5, 6)
        cls = "STOP" if index < 2 else "NONE_SEEN"
        manager.step(tick, [Observation(f"r{index}", "A", cls, tick, tick)], 0.0)
    return manager


class DurationRelease(unittest.TestCase):
    def test_c2_and_c4_rule_unreachable_at_half_second_period(self):
        for config in ("C2", "C4"):
            with self.subTest(config=config):
                self.assertEqual(release_trace(False).constraint(), "STOP")

    def test_c7_rule_reachable_at_half_second_period(self):
        manager = release_trace(True)
        self.assertIsNone(manager.constraint())
        releases = [record for record in manager.records if record.get("row") == "A4"]
        self.assertEqual(len(releases), 1)
        self.assertGreaterEqual(releases[0]["tau"] - 1.0, 3.0)

    def test_c7_rejects_gap_above_alpha_max(self):
        manager = DirectiveStateManager(Params(alpha_max=1.0, duration_release=True))
        manager.step(0.5, [Observation("stop", "A", "STOP", 0.5, 0.5)], 0.0)
        for tick in (1.0, 1.5, 4.0, 4.5):
            manager.step(tick, [Observation(f"n{tick}", "A", "NONE_SEEN", tick, tick)], 0.0)
        self.assertEqual(manager.constraint(), "STOP")


class Dev2Inputs(unittest.TestCase):
    def test_observation_table_is_joined_and_versioned(self):
        path = HERE / "results_dev2" / "DEV2_observation_table.csv"
        with path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1406)
        self.assertEqual({row["table_version"] for row in rows}, {"E1-DEV2-v1"})
        self.assertEqual({row["arm"] for row in rows}, {"S8M"})
        self.assertIn("FALSE_AUTHORITY", {row["truth"] for row in rows})

    def test_measured_tracking_rates(self):
        from streams_dev2 import (ALIAS_EVENT_EPISODES, ID_SWITCH_EVENTS,
                                  TRACKING_EPISODES)
        self.assertEqual((ID_SWITCH_EVENTS, ALIAS_EVENT_EPISODES, TRACKING_EPISODES),
                         (1, 3, 14))

    def test_c7_s13_deterministic_hold(self):
        from run_dev2 import r5_bound, score, simulate
        from schedules_v2 import SCHEDULES
        from streams_dev2 import deterministic_stream
        schedule = SCHEDULES["S13"]
        for period in (0.5, 1.5):
            with self.subTest(period=period):
                generated = deterministic_stream(schedule, period)
                _, timeline, bad = simulate(schedule, "C7", "qwen25", period, generated)
                self.assertEqual(bad, 0)
                self.assertFalse(score(schedule, timeline,
                                       r5_bound("qwen25", period))["unintended_release"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
