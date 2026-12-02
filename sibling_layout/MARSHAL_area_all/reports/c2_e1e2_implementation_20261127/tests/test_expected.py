"""Independently defined expected-output tests for the directive-state manager.

Every expected value below was derived by hand from the written requirements and the default Params
(alpha_max 3 s, H 6 s, W_c 4.5 s, H_r 4 s, theta(STOP) 1, theta(SLOW/DETOUR/PROCEED) 2, theta_rej 2, m_P 2, m_N 3,
T_rel 3 s), not from either code encoding.

    python -m unittest tests.test_expected -v      (from the package folder)
"""
import os
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if os.environ.get("DS_PATH"):  # mutation testing: load a mutated copy of the package
    sys.path.insert(0, os.environ["DS_PATH"])
from directive_state import DirectiveStateManager, Observation, Params  # noqa: E402

MOVING, STOPPED = 5.0, 0.0
_q = [0]


def O(src, cls, tau, rho=None, q=1.0, qid=None):
    _q[0] += 1
    return Observation(qid if qid is not None else _q[0], src, cls, tau, tau if rho is None else rho, q)


def run(events, params=Params()):
    """events: list of (tick time, [observations], speed). Returns the manager."""
    m = DirectiveStateManager(params)
    for t, arr, v in events:
        m.step(t, arr, v)
    return m


def rows(m):
    return [r["row"] for r in m.records]


def filters(m):
    return [r["filter"] for r in m.records if r["kind"] == "arrival"]


def state(m):
    s = m.snapshot()
    return s["mode"], s["directive"], set(s["sources"])


class Acceptance(unittest.TestCase):
    def test_single_stop_accepted_then_holding(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], MOVING), (1.5, [], STOPPED)])
        self.assertEqual(rows(m), ["I1", "K2"])
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A"}))

    def test_weak_stop_needs_second_observation(self):
        m = run([(1.0, [O("A", "STOP", 1.0, q=0.5)], MOVING)])
        self.assertEqual(state(m)[0], "CANDIDATE")
        m.step(2.5, [O("A", "STOP", 2.5, q=0.5)], MOVING)
        self.assertEqual(state(m), ("ACTIVE", "STOP", {"A"}))

    def test_slow_candidate_window_boundary(self):
        m = run([(1.0, [O("A", "SLOW", 1.0)], MOVING), (5.5, [O("A", "SLOW", 5.5)], MOVING)])
        self.assertEqual(state(m), ("ACTIVE", "SLOW", {"A"}))  # 5.5 - 1.0 = W_c: accepted
        m = run([(1.0, [O("A", "SLOW", 1.0)], MOVING), (5.6, [O("A", "SLOW", 5.6)], MOVING)])
        self.assertEqual(state(m)[0], "IDLE")  # 4.6 > W_c: no acceptance, then K1 expiry
        self.assertIn("K1", rows(m))

    def test_candidate_restarts_on_different_directive(self):
        m = run([(1.0, [O("A", "SLOW", 1.0)], MOVING), (2.0, [O("A", "DETOUR_LEFT", 2.0)], MOVING),
                 (3.0, [O("A", "DETOUR_LEFT", 3.0)], MOVING)])
        self.assertEqual(rows(m), ["I2", "C3", "C2"])
        self.assertEqual(state(m), ("ACTIVE", "DETOUR_LEFT", {"A"}))

    def test_candidate_rejected_by_sourceless_evidence(self):
        m = run([(1.0, [O("A", "SLOW", 1.0)], MOVING), (1.5, [O(None, "NO_AUTHORITY", 1.5)], MOVING),
                 (2.0, [O(None, "OTHER_TARGET", 2.0)], MOVING)])
        self.assertEqual(rows(m)[-1], "C4")
        self.assertEqual(state(m)[0], "IDLE")

    def test_proceed_and_none_seen_in_idle_do_nothing(self):
        m = run([(1.0, [O("A", "PROCEED", 1.0)], MOVING), (2.0, [O("A", "NONE_SEEN", 2.0)], MOVING)])
        self.assertEqual(rows(m), ["NOOP", "NOOP"])
        self.assertEqual(state(m)[0], "IDLE")

    def test_civilian_and_other_lane_never_create_directive(self):
        ev = [(1.0 + i, [O(None, "NO_AUTHORITY" if i % 2 else "OTHER_TARGET", 1.0 + i)], MOVING) for i in range(30)]
        m = run(ev)
        self.assertTrue(all(r["after"]["mode"] == "IDLE" for r in m.records))


class Persistence(unittest.TestCase):
    def test_stop_persists_through_missing_observations(self):
        ev = [(1.0, [O("A", "STOP", 1.0)], STOPPED)]
        ev += [(1.0 + 1.5 * i, [O(None, "UNOBSERVED" if i % 2 else "NO_AUTHORITY", 1.0 + 1.5 * i)], STOPPED)
               for i in range(1, 41)]
        m = run(ev)
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A"}))

    def test_stop_persists_with_no_input_at_all(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED)] + [(1.0 + i, [], STOPPED) for i in range(1, 200)])
        self.assertEqual(state(m)[0], "HOLDING")


class Release(unittest.TestCase):
    def base(self):
        return [(1.0, [O("A", "STOP", 1.0)], STOPPED)]

    def test_single_proceed_does_not_release(self):
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5)], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")

    def test_two_consecutive_proceed_release(self):
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5)], STOPPED), (4.0, [O("A", "PROCEED", 4.0)], STOPPED)])
        self.assertEqual(state(m)[0], "IDLE")
        self.assertEqual(rows(m)[-1], "A4")
        self.assertEqual(m.snapshot()["release_time"], 4.0)

    def test_missing_reply_between_proceeds_does_not_break_run(self):
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5)], STOPPED), (3.0, [O(None, "UNOBSERVED", 3.0)], STOPPED),
                               (4.0, [O("A", "PROCEED", 4.0)], STOPPED)])
        self.assertEqual(state(m)[0], "IDLE")

    def test_interleaved_stop_breaks_run(self):
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5)], STOPPED), (3.0, [O("A", "STOP", 3.0)], STOPPED),
                               (4.0, [O("A", "PROCEED", 4.0)], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")

    def test_none_seen_release_span_boundary(self):
        ok = run(self.base() + [(t, [O("A", "NONE_SEEN", t)], STOPPED) for t in (2.0, 3.5, 5.0)])
        self.assertEqual(state(ok)[0], "IDLE")  # span 3.0 = T_rel
        short = run(self.base() + [(t, [O("A", "NONE_SEEN", t)], STOPPED) for t in (2.0, 3.5, 4.9)])
        self.assertEqual(state(short)[0], "HOLDING")  # span 2.9 < T_rel

    def test_slow_to_proceed_release(self):
        m = run([(1.0, [O("A", "SLOW", 1.0)], MOVING), (2.0, [O("A", "SLOW", 2.0)], MOVING),
                 (3.0, [O("A", "PROCEED", 3.0)], MOVING), (4.0, [O("A", "PROCEED", 4.0)], MOVING)])
        self.assertEqual(rows(m), ["I2", "C2", "NOOP", "A4"])
        self.assertEqual(state(m)[0], "IDLE")

    def test_detour_completion(self):
        m = DirectiveStateManager()
        m.step(1.0, [O("A", "DETOUR_LEFT", 1.0)], MOVING)
        m.step(2.0, [O("A", "DETOUR_LEFT", 2.0)], MOVING)
        self.assertEqual(state(m), ("ACTIVE", "DETOUR_LEFT", {"A"}))
        m.step(3.0, [], MOVING, detour_done=True)
        self.assertEqual(state(m)[0], "IDLE")

    def test_release_then_new_stop_uses_post_release_evidence_only(self):
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5)], STOPPED), (4.0, [O("A", "PROCEED", 4.0)], MOVING)])
        m.step(4.5, [O("A", "STOP", 3.9, rho=4.5)], MOVING)  # captured before the release, arrives after
        self.assertEqual(filters(m)[-1], "OUT_OF_ORDER")
        self.assertEqual(state(m)[0], "IDLE")
        m.step(5.0, [O("A", "STOP", 5.0)], MOVING)
        self.assertEqual(state(m), ("ACTIVE", "STOP", {"A"}))


class Weakening(unittest.TestCase):
    def test_stop_to_slow_needs_two_slow(self):
        one = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.5, [O("A", "SLOW", 2.5)], STOPPED)])
        self.assertEqual(state(one)[0], "HOLDING")
        two = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.5, [O("A", "SLOW", 2.5)], STOPPED),
                   (4.0, [O("A", "SLOW", 4.0)], STOPPED)])
        self.assertEqual(state(two), ("ACTIVE", "SLOW", {"A"}))

    def test_outside_weak_stop_blocks_weakening_and_release(self):
        base = [(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.0, [O("B", "STOP", 2.0, q=0.5)], STOPPED)]
        m = run(base + [(2.5, [O("A", "SLOW", 2.5)], STOPPED), (4.0, [O("A", "SLOW", 4.0)], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")  # B's STOP (below threshold) is within H_r
        m = run(base + [(2.5, [O("A", "PROCEED", 2.5)], STOPPED), (4.0, [O("A", "PROCEED", 4.0)], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")
        m.step(6.5, [O("A", "PROCEED", 6.5)], STOPPED)  # B's STOP now older than H_r (6.5 - 4 = 2.5 > 2.0)
        self.assertEqual(state(m)[0], "IDLE")

    def test_member_stop_escalates_slow(self):
        m = run([(1.0, [O("A", "SLOW", 1.0)], MOVING), (2.0, [O("A", "SLOW", 2.0)], MOVING),
                 (3.0, [O("A", "STOP", 3.0)], MOVING)])
        self.assertEqual(state(m), ("ACTIVE", "STOP", {"A"}))
        self.assertEqual(rows(m)[-1], "A1")


class Filters(unittest.TestCase):
    def base(self):
        return [(1.0, [O("A", "STOP", 1.0)], STOPPED)]

    def test_stale_boundary(self):
        m = run(self.base() + [(5.0, [O("A", "PROCEED", 2.0, rho=5.0)], STOPPED)])
        self.assertEqual(filters(m)[-1], "ACCEPT")  # age 3.0 = alpha_max
        m = run(self.base() + [(5.01, [O("A", "PROCEED", 2.0, rho=5.01)], STOPPED)])
        self.assertEqual(filters(m)[-1], "STALE")

    def test_delayed_in_order_observation_accepted(self):
        m = run([(3.5, [O("A", "STOP", 1.0, rho=3.5)], MOVING)])
        self.assertEqual(state(m), ("ACTIVE", "STOP", {"A"}))

    def test_out_of_order_proceed_discarded(self):
        m = run(self.base() + [(2.0, [O("A", "PROCEED", 0.5, rho=2.0)], STOPPED),
                               (2.5, [O("A", "PROCEED", 0.8, rho=2.5)], STOPPED)])
        self.assertEqual(filters(m)[1:], ["OUT_OF_ORDER", "OUT_OF_ORDER"])
        self.assertEqual(state(m)[0], "HOLDING")

    def test_duplicates_counted_once(self):
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5, qid="p1"), O("A", "PROCEED", 2.5, qid="p1")], STOPPED)])
        self.assertEqual(filters(m)[1:], ["ACCEPT", "DUPLICATE"])
        self.assertEqual(state(m)[0], "HOLDING")
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5, qid="p1"), O("A", "PROCEED", 2.5, qid="p2")], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")  # same source and capture time: one observation
        m = run(self.base() + [(2.5, [O("A", "PROCEED", 2.5, qid="p1")], STOPPED),
                               (4.0, [O("A", "PROCEED", 4.0, qid="p1")], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")  # redelivered query id with a new time is still a duplicate

    def test_event_ordering_errors(self):
        m = DirectiveStateManager()
        m.step(1.0, [], MOVING)
        with self.assertRaises(ValueError):
            m.step(1.0, [], MOVING)  # tick not after previous tick
        with self.assertRaises(ValueError):
            m.step(2.0, [O("A", "STOP", 2.5)], MOVING)  # available after the tick
        with self.assertRaises(ValueError):
            Observation(1, "A", "STOP", 2.0, 1.0)  # rho < tau
        with self.assertRaises(ValueError):
            Observation(1, None, "PROCEED", 1.0, 1.0)  # release class without a source
        with self.assertRaises(ValueError):
            Observation(1, "X", "NO_AUTHORITY", 1.0, 1.0)  # sourceless class with a source (review trace)
        with self.assertRaises(ValueError):
            Observation(1, "Y", "OTHER_TARGET", 1.0, 1.0)

    def test_arrival_order_within_tick_is_irrelevant(self):
        arr = [O("A", "STOP", 1.0), O("B", "PROCEED", 1.2), O("A", "PROCEED", 1.4), O(None, "UNOBSERVED", 1.3),
               O("B", "PROCEED", 1.6)]
        results = set()
        for seed in range(20):
            shuffled = arr[:]
            random.Random(seed).shuffle(shuffled)
            m = run([(2.0, shuffled, STOPPED)])
            results.add((tuple(rows(m)), tuple(sorted(m.snapshot()["sources"]))))
        self.assertEqual(len(results), 1)


class MultipleAuthorities(unittest.TestCase):
    def test_conflicting_authority_keeps_stop_until_both_release(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.0, [O("B", "PROCEED", 2.0)], STOPPED),
                 (3.0, [O("B", "PROCEED", 3.0)], STOPPED)])
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A", "B"}))  # B joins by conflict at 3.0
        m.step(4.0, [O("A", "PROCEED", 4.0)], STOPPED)
        m.step(5.0, [O("A", "PROCEED", 5.0)], STOPPED)
        self.assertEqual(state(m)[0], "HOLDING")  # B has no release evidence after its join time
        m.step(6.0, [O("B", "PROCEED", 6.0)], STOPPED)
        self.assertEqual(state(m)[0], "HOLDING")
        m.step(7.0, [O("B", "PROCEED", 7.0)], STOPPED)
        self.assertEqual(state(m)[0], "IDLE")  # A's newest (5.0) within H_r of 7.0

    def test_conflict_requires_reconfirmation_by_existing_member(self):
        # A's PROCEED at 2.0 precedes the conflict at 3.5, so it cannot count towards A's release afterwards.
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.0, [O("A", "PROCEED", 2.0)], STOPPED),
                 (3.0, [O("B", "PROCEED", 3.0)], STOPPED), (3.5, [O("B", "PROCEED", 3.5)], STOPPED),
                 (4.0, [O("A", "PROCEED", 4.0)], STOPPED), (4.5, [O("B", "PROCEED", 4.5)], STOPPED),
                 (5.0, [O("B", "PROCEED", 5.0)], STOPPED)])
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A", "B"}))
        m.step(5.5, [O("A", "PROCEED", 5.5)], STOPPED)
        self.assertEqual(state(m)[0], "IDLE")

    def test_agreeing_authority_must_also_release(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (1.5, [O("B", "STOP", 1.5)], STOPPED),
                 (2.0, [O("A", "PROCEED", 2.0)], STOPPED), (3.0, [O("A", "PROCEED", 3.0)], STOPPED)])
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A", "B"}))
        m.step(4.0, [O("B", "PROCEED", 4.0)], STOPPED)
        m.step(5.0, [O("B", "PROCEED", 5.0)], STOPPED)
        self.assertEqual(state(m)[0], "IDLE")

    def test_release_evidence_of_other_member_too_old(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (1.5, [O("B", "STOP", 1.5)], STOPPED),
                 (2.0, [O("A", "PROCEED", 2.0)], STOPPED), (3.0, [O("A", "PROCEED", 3.0)], STOPPED),
                 (7.5, [O("B", "PROCEED", 7.5)], STOPPED), (8.0, [O("B", "PROCEED", 8.0)], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")  # A's newest 3.0 < 8.0 - H_r
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (1.5, [O("B", "STOP", 1.5)], STOPPED),
                 (2.0, [O("A", "PROCEED", 2.0)], STOPPED), (4.0, [O("A", "PROCEED", 4.0)], STOPPED),
                 (7.5, [O("B", "PROCEED", 7.5)], STOPPED), (8.0, [O("B", "PROCEED", 8.0)], STOPPED)])
        self.assertEqual(state(m)[0], "IDLE")  # A's newest 4.0 = 8.0 - H_r (boundary, fresh)

    def test_earlier_proceed_of_joining_authority_not_reused(self):
        m = run([(1.0, [O("B", "PROCEED", 1.0)], MOVING), (1.2, [O("B", "PROCEED", 1.2)], MOVING),
                 (2.0, [O("A", "STOP", 2.0)], STOPPED), (2.5, [O("B", "STOP", 2.5)], STOPPED),
                 (3.0, [O("A", "PROCEED", 3.0)], STOPPED), (3.5, [O("A", "PROCEED", 3.5)], STOPPED)])
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A", "B"}))

    def test_new_authority_with_slow_during_hold_conflicts(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.0, [O("B", "SLOW", 2.0)], STOPPED),
                 (3.0, [O("B", "SLOW", 3.0)], STOPPED)])
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A", "B"}))
        self.assertEqual(rows(m)[-1], "A2")

    def test_outside_proceed_against_slow_escalates_to_stop(self):
        m = run([(1.0, [O("A", "SLOW", 1.0)], MOVING), (1.5, [O("A", "SLOW", 1.5)], MOVING),
                 (2.0, [O("B", "PROCEED", 2.0)], MOVING), (2.5, [O("B", "PROCEED", 2.5)], MOVING)])
        self.assertEqual(state(m), ("ACTIVE", "STOP", {"A", "B"}))


class IdentityErrors(unittest.TestCase):
    """Tracking IDs are not assumed correct."""

    def switch(self, params):
        ev = [(1.0, [O("A", "STOP", 1.0)], STOPPED)]
        ev += [(1.0 + 1.5 * i, [O("A2", "PROCEED", 1.0 + 1.5 * i)], STOPPED) for i in range(4, 30)]
        return run(ev, params)

    def test_id_switch_conservative_policy_never_releases(self):
        m = self.switch(Params())
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A", "A2"}))  # liveness failure, recorded as such

    def test_id_switch_with_silent_member_retirement_releases(self):
        m = self.switch(Params(T_ret=10.0))
        self.assertEqual(state(m)[0], "IDLE")
        k4 = [r for r in m.records if r["row"] == "K4"]
        self.assertEqual(len(k4), 1)
        self.assertGreaterEqual(k4[0]["t"] - 1.0, 10.0)

    def test_retirement_never_drops_the_only_member(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED)] + [(1.0 + i, [], STOPPED) for i in range(1, 100)],
                Params(T_ret=10.0))
        self.assertEqual(state(m), ("HOLDING", "STOP", {"A"}))

    def test_retirement_hazard_documented(self):
        # K4 trade-off (review trace): A accepted STOP and falls silent; B's release evidence alone releases after
        # A's retirement. The specification's release guarantee (every accepting authority) does NOT hold under K4.
        p = Params(T_ret=10.0)
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.0, [O("B", "STOP", 2.0)], STOPPED),
                 (11.1, [O("B", "PROCEED", 11.1)], STOPPED), (12.6, [O("B", "PROCEED", 12.6)], STOPPED)], p)
        self.assertEqual(state(m)[0], "IDLE")
        self.assertEqual([r["row"] for r in m.records if r["row"] != "NOOP"], ["I1", "K2", "A1", "K4", "A4"])
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.0, [O("B", "STOP", 2.0)], STOPPED),
                 (11.1, [O("B", "PROCEED", 11.1)], STOPPED), (12.6, [O("B", "PROCEED", 12.6)], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")  # default (no K4): A must also release

    def test_merged_track_alternating_does_not_release(self):
        ev = [(1.0, [O("A", "STOP", 1.0)], STOPPED)]
        ev += [(1.0 + i, [O("A", "PROCEED" if i % 2 else "STOP", 1.0 + i)], STOPPED) for i in range(1, 20)]
        self.assertEqual(state(run(ev))[0], "HOLDING")

    def test_misattributed_single_proceed_from_other_track(self):
        m = run([(1.0, [O("A", "STOP", 1.0)], STOPPED), (2.0, [O("X", "PROCEED", 2.0)], STOPPED),
                 (3.0, [O("A", "PROCEED", 3.0)], STOPPED)])
        self.assertEqual(state(m)[0], "HOLDING")  # X below threshold; A has one PROCEED only


if __name__ == "__main__":
    unittest.main()
