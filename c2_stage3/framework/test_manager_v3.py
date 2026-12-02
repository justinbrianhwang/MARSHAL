"""Regression + new-rule tests for manager_v3.

1. The frozen manager_v2 suites (c2/e2_round2/tests_v2.py: identity rules, S01-S13 differential traces against the
   round-1 manager, mutation probes, the 300-stream S13 regression; tests_v2b.py: C7 duration release, observation
   table, measured tracking rates, C7 S13 hold) are executed unchanged with `manager_v2` resolved to manager_v3.
2. New-rule tests: occlusion never releases; exit releases only when every member exited; re-acquisition and alias
   clear an exit; retarget needs m_retarget consecutive observations spanning T_retarget with no STOP in between;
   another authority's recent STOP blocks A5/A6; a retarget rejects a pending candidate of that source.

    PYTHONDONTWRITEBYTECODE=1 <python> c2_stage3/framework/test_manager_v3.py
"""
from __future__ import annotations

import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
V2DIR = HERE.parents[1] / "c2" / "e2_round2"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(V2DIR))
import manager_v3 as m3  # noqa: E402  (loads the real manager_v2 first)

real = sys.modules["manager_v2"]
shim = types.ModuleType("manager_v2")
shim.__dict__.update({k: v for k, v in real.__dict__.items() if not k.startswith("__")})
shim.DirectiveStateManager, shim.Observation, shim.Params = m3.DirectiveStateManager, m3.Observation, m3.Params
shim.__file__ = real.__file__
sys.modules["manager_v2"] = shim


def _load(name):
    spec = importlib.util.spec_from_file_location(name, V2DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


TH = (("STOP", 2.0), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0), ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))
P = m3.Params(theta=TH, duration_release=True, identity_aware=True)


def O(q, src, cls, t):
    return m3.Observation(q, src, cls, t, t)


def stop_two(m, src="A", t0=1.0):
    m.step(t0, [O(f"{src}1", src, "STOP", t0)], 5.0)
    m.step(t0 + 0.5, [O(f"{src}2", src, "STOP", t0 + 0.5)], 5.0)


class NewRules(unittest.TestCase):
    def test_occlusion_never_releases(self):
        m = m3.DirectiveStateManager(P)
        stop_two(m)
        m.step(2.0, [O("o", "A", "LOST_OCCLUDED", 2.0)], 0.0)
        for t in range(3, 120):
            m.step(float(t), [], 0.0)
        self.assertEqual(m.constraint(), "STOP")

    def test_exit_of_only_member_releases(self):
        m = m3.DirectiveStateManager(P)
        stop_two(m)
        m.step(3.0, [O("e", "A", "LOST_EXIT", 3.0)], 0.0)
        self.assertIsNone(m.constraint())

    def test_exit_needs_every_member(self):
        m = m3.DirectiveStateManager(P)
        m.step(1.0, [O(1, "A", "STOP", 1.0), O(2, "B", "STOP", 1.0)], 5.0)
        m.step(1.5, [O(3, "A", "STOP", 1.5), O(4, "B", "STOP", 1.5)], 5.0)
        m.step(2.0, [O(5, "A", "LOST_EXIT", 2.0)], 0.0)
        self.assertEqual(m.constraint(), "STOP")
        m.step(2.5, [O(6, "B", "LOST_OCCLUDED", 2.5)], 0.0)
        self.assertEqual(m.constraint(), "STOP")

    def test_reacquired_after_exit_is_not_released(self):
        m = m3.DirectiveStateManager(P)
        m.step(1.0, [O(1, "A", "STOP", 1.0), O(2, "B", "STOP", 1.0)], 5.0)
        m.step(1.5, [O(3, "A", "STOP", 1.5), O(4, "B", "STOP", 1.5)], 5.0)
        m.step(2.0, [O(5, "A", "LOST_EXIT", 2.0)], 0.0)
        m.step(2.5, [O(6, "A", "STOP", 2.5)], 0.0)          # A seen again
        m.step(3.0, [O(7, "B", "LOST_EXIT", 3.0)], 0.0)
        self.assertEqual(m.constraint(), "STOP")

    def test_alias_clears_exit(self):
        m = m3.DirectiveStateManager(P)
        m.step(1.0, [O(1, "A", "STOP", 1.0), O(2, "B", "STOP", 1.0)], 5.0)
        m.step(1.5, [O(3, "A", "STOP", 1.5), O(4, "B", "STOP", 1.5)], 5.0)
        m.step(2.0, [O(5, "A", "LOST_EXIT", 2.0)], 0.0)
        self.assertTrue(m.alias("A", "A2", 0.95))
        m.step(3.0, [O(7, "B", "LOST_EXIT", 3.0)], 0.0)
        self.assertEqual(m.constraint(), "STOP")

    def test_retarget_requires_consecutive_span(self):
        m = m3.DirectiveStateManager(P)
        stop_two(m)
        m.step(2.0, [O("r1", "A", "RETARGET", 2.0)], 0.0)
        m.step(2.5, [O("r2", "A", "RETARGET", 2.5)], 0.0)     # span 0.5 s < 1.0 s
        self.assertEqual(m.constraint(), "STOP")
        m.step(3.0, [O("s", "A", "STOP", 3.0)], 0.0)          # contradiction resets the run
        m.step(3.5, [O("r3", "A", "RETARGET", 3.5)], 0.0)
        self.assertEqual(m.constraint(), "STOP")
        m.step(4.5, [O("r4", "A", "RETARGET", 4.5)], 0.0)
        self.assertIsNone(m.constraint())

    def test_retarget_release_reachable_at_half_second_cadence(self):   # REV16-3
        m = m3.DirectiveStateManager(P)
        stop_two(m)
        for k, t in enumerate((2.0, 2.5)):
            m.step(t, [O(f"r{k}", "A", "RETARGET", t)], 0.0)
        self.assertEqual(m.constraint(), "STOP")                   # 0.5 s span: not yet
        m.step(3.0, [O("r2", "A", "RETARGET", 3.0)], 0.0)
        self.assertIsNone(m.constraint())                          # suffix 2.0-3.0 spans 1.0 s

    def test_other_authority_recent_stop_blocks_release(self):
        m = m3.DirectiveStateManager(P)
        stop_two(m)
        m.step(2.0, [O("b1", "B", "STOP", 2.0)], 0.0)          # B outside the member set, single STOP (< theta)
        m.step(2.2, [O("e", "A", "LOST_EXIT", 2.2)], 0.0)
        self.assertEqual(m.constraint(), "STOP")

    def test_retarget_rejects_candidate(self):
        m = m3.DirectiveStateManager(P)
        m.step(1.0, [O(1, "A", "STOP", 1.0)], 5.0)
        self.assertEqual(m.snapshot()["mode"], "CANDIDATE")
        m.step(1.5, [O(2, "A", "RETARGET", 1.5)], 5.0)
        self.assertEqual(m.snapshot()["mode"], "CANDIDATE")      # one RETARGET is not enough
        m.step(2.0, [O(3, "A", "RETARGET", 2.0)], 5.0)
        self.assertEqual(m.snapshot()["mode"], "IDLE")

    def test_new_classes_need_a_source(self):
        with self.assertRaises(ValueError):
            m3.Observation(1, None, "LOST_EXIT", 1.0, 1.0)


if __name__ == "__main__":
    os.chdir(V2DIR)
    t2, t2b = _load("tests_v2"), _load("tests_v2b")
    # the frozen suites must exercise manager_v3, not the original class
    assert t2.DirectiveStateManager is m3.DirectiveStateManager and t2b.DirectiveStateManager is m3.DirectiveStateManager
    assert sys.modules["run_round2"].__dict__.get("DirectiveStateManager", m3.DirectiveStateManager) is m3.DirectiveStateManager \
        if "run_round2" in sys.modules else True
    suite = unittest.TestSuite()
    L = unittest.defaultTestLoader
    for mod in (t2, t2b):
        suite.addTests(L.loadTestsFromModule(mod))
    suite.addTests(L.loadTestsFromTestCase(NewRules))
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
