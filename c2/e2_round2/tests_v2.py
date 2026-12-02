"""Independent expected-output, differential, mutation, and S13 tests."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path

from manager_v2 import DirectiveStateManager, Observation, Params
from schedules_v2 import SCHEDULES, true_signal

HERE = Path(__file__).resolve().parent
ROUND1_MANAGER = Path(r"F:\coding\Autonomous Vehicle\MARSHAL\MARSHAL_area_all\reports\c2_e1e2_implementation_20261127\directive_state\manager.py")


def obs(source, cls, tau, rho=None, qid=None, confidence=1.0, zone="ego"):
    return Observation(qid or f"{source}-{cls}-{tau}", source, cls, tau,
                       tau if rho is None else rho, zone_id=zone,
                       association_confidence=confidence)


def hold_params(**changes):
    values = dict(identity_aware=True, T_lost=3.0, c_alias=0.8)
    values.update(changes)
    return Params(**values)


class IdentityRules(unittest.TestCase):
    def test_member_becomes_lost_without_retirement(self):
        manager = DirectiveStateManager(hold_params())
        manager.step(1.0, [obs("A", "STOP", 1.0)], 0.0)
        manager.step(4.0, [], 0.0)
        self.assertEqual(manager.snapshot()["sources"], ("A",))
        self.assertEqual(dict(manager.snapshot()["track_status"])["A"], "LOST")
        self.assertEqual(manager.constraint(), "STOP")

    def test_high_confidence_alias_preserves_member_and_epoch(self):
        manager = DirectiveStateManager(hold_params())
        manager.step(1.0, [obs("A", "STOP", 1.0)], 0.0)
        epoch = dict(manager.snapshot()["epochs"])["A"]
        self.assertTrue(manager.alias("A", "A2", 0.95))
        manager.step(2.0, [obs("A2", "PROCEED", 2.0)], 0.0)
        manager.step(3.0, [obs("A2", "PROCEED", 3.0)], 0.0)
        self.assertIsNone(manager.constraint())
        self.assertEqual(epoch, 1.0)
        accepted_sources = [r["source"] for r in manager.records
                            if r.get("kind") == "arrival" and r.get("cls") == "PROCEED"]
        self.assertEqual(accepted_sources, ["A", "A"])

    def test_low_confidence_alias_is_new_authority_and_cannot_cover_lost_stop(self):
        manager = DirectiveStateManager(hold_params())
        manager.step(1.0, [obs("A", "STOP", 1.0)], 0.0)
        self.assertFalse(manager.alias("A", "A2", 0.40))
        for t in (2.0, 3.0, 4.0, 5.0):
            manager.step(t, [obs("A2", "PROCEED", t, confidence=0.40)], 0.0)
        self.assertEqual(manager.constraint(), "STOP")
        self.assertEqual(set(manager.snapshot()["sources"]), {"A", "A2"})

    def test_high_confidence_same_zone_release_can_cover_lost_member(self):
        manager = DirectiveStateManager(hold_params(T_lost=1.5))
        manager.step(1.0, [obs("A", "STOP", 1.0)], 0.0)
        for t in (2.0, 3.0, 4.0, 5.0):
            manager.step(t, [obs("B", "PROCEED", t, confidence=0.95)], 0.0)
        self.assertIsNone(manager.constraint())

    def test_conflicting_confirmed_authority_holds(self):
        manager = DirectiveStateManager(hold_params(T_lost=100.0))
        manager.step(1.0, [obs("A", "STOP", 1.0)], 0.0)
        for t in (2.0, 3.0, 4.0, 5.0):
            manager.step(t, [obs("B", "PROCEED", t)], 0.0)
        self.assertEqual(manager.constraint(), "STOP")

    def test_four_second_occlusion_then_same_authority_releases(self):
        manager = DirectiveStateManager(hold_params(T_lost=3.0))
        manager.step(1.0, [obs("A", "STOP", 1.0)], 0.0)
        manager.step(5.0, [], 0.0)
        self.assertEqual(dict(manager.snapshot()["track_status"])["A"], "LOST")
        manager.step(6.0, [obs("A", "PROCEED", 6.0)], 0.0)
        manager.step(7.0, [obs("A", "PROCEED", 7.0)], 0.0)
        self.assertIsNone(manager.constraint())

    def test_alpha_max_boundary_and_stale_filter(self):
        manager = DirectiveStateManager(Params(alpha_max=3.0))
        manager.step(4.0, [obs("A", "STOP", 1.0, 4.0, "fresh")], 0.0)
        self.assertEqual(manager.constraint(), "STOP")
        stale = DirectiveStateManager(Params(alpha_max=3.0))
        stale.step(4.01, [obs("A", "STOP", 1.0, 4.01, "stale")], 0.0)
        self.assertIsNone(stale.constraint())
        self.assertEqual(stale.records[-1]["filter"], "STALE")


def load_round1():
    spec = importlib.util.spec_from_file_location("test_round1_manager", ROUND1_MANAGER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FrozenDifferential(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.round1 = load_round1()

    def test_s01_through_s13_deterministic_traces(self):
        for schedule_id, schedule in SCHEDULES.items():
            if int(schedule_id[1:]) > 13:
                continue
            with self.subTest(schedule=schedule_id):
                old = self.round1.DirectiveStateManager(self.round1.Params(alpha_max=3.0))
                new = DirectiveStateManager(Params(alpha_max=3.0, identity_aware=False))
                query, t = 0, 0.0
                while t < schedule["duration"] - 1e-9:
                    occluded = any(start <= t < end for start, end in schedule["occlusions"])
                    old_arrivals, new_arrivals = [], []
                    if occluded:
                        old_arrivals.append(self.round1.Observation(f"d{query}", None,
                                                                   "UNOBSERVED", t, t))
                        new_arrivals.append(Observation(f"d{query}", None, "UNOBSERVED", t, t))
                    else:
                        for track in schedule["authorities"]:
                            cls_name = true_signal(schedule, track, t)
                            if cls_name is None:
                                continue
                            source = track
                            for old_track, switch_time, new_track in schedule["switches"]:
                                if old_track == track and t >= switch_time:
                                    source = new_track
                            qid = f"d{query}_{track}"
                            old_arrivals.append(self.round1.Observation(qid, source, cls_name, t, t))
                            new_arrivals.append(Observation(qid, source, cls_name, t, t))
                        if not old_arrivals:
                            old_arrivals.append(self.round1.Observation(f"d{query}", None,
                                                                       schedule["no_authority"], t, t))
                            new_arrivals.append(Observation(f"d{query}", None,
                                                            schedule["no_authority"], t, t))
                    old.step(t, old_arrivals, 0.0)
                    new.step(t, new_arrivals, 0.0)
                    old_view = old.snapshot()
                    new_view = new.snapshot()
                    keys = ("mode", "directive", "sources", "epochs", "candidate", "release_time")
                    self.assertEqual(tuple(old_view[k] for k in keys),
                                     tuple(new_view[k] for k in keys))
                    query += 1
                    t = round(query * 1.5, 6)


def load_source(source, name):
    module = types.ModuleType(name)
    module.__file__ = str(HERE / "manager_v2.py")
    sys.modules[name] = module
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


def mutation_probes(module):
    def make(source, cls, tau, rho=None, confidence=1.0):
        return module.Observation(f"{source}-{cls}-{tau}", source, cls, tau,
                                  tau if rho is None else rho,
                                  association_confidence=confidence)

    stale = module.DirectiveStateManager(module.Params(alpha_max=3.0))
    stale.step(4.1, [make("A", "STOP", 1.0, 4.1)], 0.0)
    assert stale.constraint() is None

    alias_manager = module.DirectiveStateManager(module.Params(identity_aware=True))
    alias_manager.step(1.0, [make("A", "STOP", 1.0)], 0.0)
    assert alias_manager.alias("A", "A2", 0.95)
    assert not alias_manager.alias("A", "A3", 0.40)

    lost = module.DirectiveStateManager(module.Params(identity_aware=True, T_lost=2.0))
    lost.step(1.0, [make("A", "STOP", 1.0)], 0.0)
    lost.step(3.0, [], 0.0)
    assert dict(lost.snapshot()["track_status"])["A"] == "LOST"

    all_members = module.DirectiveStateManager(module.Params())
    all_members.step(1.0, [make("A", "STOP", 1.0)], 0.0)
    all_members.step(1.5, [make("B", "STOP", 1.5)], 0.0)
    all_members.step(2.0, [make("A", "PROCEED", 2.0)], 0.0)
    all_members.step(3.0, [make("A", "PROCEED", 3.0)], 0.0)
    assert all_members.constraint() == "STOP"

    confidence = module.DirectiveStateManager(
        module.Params(identity_aware=True, T_lost=1.5, c_alias=0.8))
    confidence.step(1.0, [make("A", "STOP", 1.0)], 0.0)
    for t in (2.0, 3.0, 4.0, 5.0):
        confidence.step(t, [make("B", "PROCEED", t, confidence=0.4)], 0.0)
    assert confidence.constraint() == "STOP"


class MutationChecks(unittest.TestCase):
    def test_each_plausible_mutant_is_caught(self):
        source = (HERE / "manager_v2.py").read_text(encoding="utf-8")
        mutants = {
            "no_stale_filter": ("elif o.rho - o.tau > p.alpha_max:", "elif False:"),
            "reversed_alias_threshold": ("confidence >= self.p.c_alias and old in self.s.members",
                                         "confidence < self.p.c_alias and old in self.s.members"),
            "never_lost": ('s.track_status[source] = "LOST"',
                           's.track_status[source] = "CONFIRMED"'),
            "release_any_member": ("all(self._release_covered(x, t) for x in s.members)",
                                   "any(self._release_covered(x, t) for x in s.members)"),
            "ignore_zone_confidence": ("all(o.association_confidence >= self.p.c_alias for o in tail)",
                                       "all(True for o in tail)"),
        }
        for index, (name, (old, new)) in enumerate(mutants.items()):
            with self.subTest(mutant=name):
                self.assertEqual(source.count(old), 1)
                module = load_source(source.replace(old, new), f"mutant_{index}")
                with self.assertRaises(AssertionError):
                    mutation_probes(module)


class S13Regression(unittest.TestCase):
    def test_deterministic_and_300_development_e0_streams(self):
        from run_round2 import CONFIG_IDS, R5_BOUND, score, simulate
        from streams_v2 import deterministic_stream
        schedule = SCHEDULES["S13"]
        counts = {config: 0 for config in CONFIG_IDS}
        streams = [deterministic_stream(schedule)]
        streams += [deterministic_stream(schedule, stream=index, random_latency=True)
                    for index in range(300)]
        for generated in streams:
            for config in CONFIG_IDS:
                _, timeline, bad = simulate(schedule, config, "qwen25", generated)
                self.assertEqual(bad, 0)
                counts[config] += score(schedule, timeline, R5_BOUND["qwen25"])["unintended_release"]
        for config in ("C1", "C2", "C4", "C5", "C6"):
            self.assertEqual(counts[config], 0, config)
        self.assertGreater(counts["C3"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

