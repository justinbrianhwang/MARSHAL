"""v7 far-fusion rules (REV1 findings 1, 3, 4): the channel object is built without threads or models and `_fuse` is
driven with synthetic net outputs and hosted-call votes.

    <transfuser_ui python> -m unittest c2_stage4/tests/test_v7_fusion.py
"""
import collections
import sys
import unittest
from pathlib import Path

import numpy as np

WS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WS / "c2_stage4" / "framework"))
sys.path.insert(0, str(WS / "c2_stage4" / "recog"))
import recognition_channel_v7 as v7  # noqa: E402

# manager parameters as logged by the Stage-3/4 channel (recognition_log config "manager_params")
LIVE = dict(alpha_max=3.0, H=6.0, W_c=4.5, H_r=4.0, theta=(("STOP", 2.0), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0),
            ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0)), theta_rej=2.0, m_p=2, m_n=3, T_rel=3.0, duration_release=True,
            v_stop=0.2777777777777778, T_ret=None, identity_aware=True, T_lost=3.0, c_alias=0.8, m_retarget=2,
            T_retarget=1.0, exit_release=True, retarget_release=True, per_source_order=True)
P = {"STOP": [0.99, 0.0, 0.01, 0.0], "PROCEED": [0.0, 0.99, 0.01, 0.0]}


def channel(votes=None):
    ch = object.__new__(v7.ObservedDirectiveChannelV7)
    ch.far_net, ch.net_path, ch.net_window, ch.net_need, ch.net_k = True, "x.pt", 1.0, 2, 3
    ch.th_auth, ch.th_face, ch.th_g = 0.7, 0.7, 0.95
    ch.emit_net_precaution, ch.role_max_age, ch.vote_k = True, 9.0, 3
    ch._net_out, ch._votes, ch._resolved, ch._precaution_src = {}, {}, set(), set()
    ch.proceed_k, ch._emit_hist = 1, {}
    ch.proceed_net_gate = ch.close_stop_none = ch.precaution_proceed_release = False
    ch._lock, ch._latest = __import__("threading").Lock(), {}
    if votes:
        ch._votes[1] = [(0.0, 0.0, {"role": r}) for r in votes]
    return ch


def feed(ch, cls, n=3, p_auth=0.99, p_face=0.99, t0=1.0):
    ch._net_out[1] = collections.deque([(t0 + 0.25 * k, np.array(P[cls]), p_auth, p_face) for k in range(n)], maxlen=16)
    return t0 + 0.25 * (n - 1)


class FarFusion(unittest.TestCase):
    def test_far_stop_emitted_with_confirmed_authority(self):
        ch = channel(votes=["police"] * 3)
        now = feed(ch, "STOP")
        self.assertEqual(ch._fuse(1, "UNRELIABLE", {}, now)[0][0], "STOP")

    def test_far_stop_role_head_only_is_precaution(self):    # REV2-3
        ch = channel()
        now = feed(ch, "STOP", p_auth=1.0)
        out = ch._fuse(1, "UNRELIABLE", {}, now)[0]
        self.assertEqual((out[0], out[3]["why"]), ("SLOW", "far_stop_authority_unconfirmed"))
        ch.emit_net_precaution = False
        self.assertEqual(ch._fuse(1, "UNRELIABLE", {}, now)[0][0], "UNOBSERVED")

    def test_uncertain_orientation_is_precaution(self):       # REV2-2
        ch = channel(votes=["police"] * 3)
        ch.th_face = 0.55
        now = feed(ch, "STOP", p_face=0.5)
        out = ch._fuse(1, "UNRELIABLE", {}, now)[0]
        self.assertEqual((out[0], out[3]["gesture_src"]), ("SLOW", "net_precaution"))

    def test_far_proceed_never_emitted(self):                 # REV1-1
        ch = channel()
        for _ in range(5):
            now = feed(ch, "PROCEED")
            out = ch._fuse(1, "UNRELIABLE", {}, now)
            self.assertNotIn(out[0][0], ("PROCEED", "STOP"))
        self.assertEqual(out[0][3]["why"], "far_proceed_not_emitted")

    def test_contested_civilian_gives_precaution_only(self):  # REV1-4
        ch = channel(votes=["civilian", "civilian", "police"])
        now = feed(ch, "STOP", p_auth=1.0)
        out = ch._fuse(1, "UNRELIABLE", {}, now)
        self.assertEqual(out[0][0], "SLOW")
        self.assertEqual(out[0][3]["why"], "far_contested_authority")

    def test_contested_no_precaution_policy(self):
        ch = channel(votes=["civilian"] * 3)
        ch.emit_net_precaution = False
        now = feed(ch, "STOP", p_auth=1.0)
        self.assertEqual(ch._fuse(1, "UNRELIABLE", {}, now)[0][0], "UNOBSERVED")

    def test_turned_no_directive(self):
        ch = channel()
        now = feed(ch, "STOP", p_face=0.05)
        self.assertEqual(ch._fuse(1, "UNRELIABLE", {}, now)[0][0], "UNOBSERVED")

    def test_non_authority(self):
        ch = channel()
        now = feed(ch, "STOP", p_auth=0.2)
        self.assertEqual(ch._fuse(1, "UNRELIABLE", {}, now)[0][0], "NO_AUTHORITY")

    def test_proceed_confirmation(self):                      # pilot-1 false release (gs_occlusion D4)
        from unittest import mock
        ch = channel()
        ch.proceed_k, ch._emit_hist = 2, {}
        seq = ["STOP", "PROCEED", "STOP", "PROCEED", "PROCEED", "PROCEED"]
        with mock.patch.object(v7.v6.ObservedDirectiveChannelV6, "_fuse",
                               side_effect=[[(c, 1, None, {})] for c in seq]):
            got = [ch._fuse(1, c, {}, 1.0)[0][0] for c in seq]
        self.assertEqual(got, ["STOP", "UNOBSERVED", "STOP", "UNOBSERVED", "PROCEED", "PROCEED"])

    def test_proceed_confirmation_breaks(self):               # REV3-1: any non-PROCEED reading breaks the run
        from unittest import mock
        for brk in ("NONE_SEEN", "RETARGET", "SLOW", "UNOBSERVED", "FAR"):
            ch = channel()
            ch.proceed_k, ch._emit_hist, ch.far_net = 2, {}, False
            near = ["PROCEED"] + ([] if brk == "FAR" else [brk]) + ["PROCEED", "PROCEED"]
            with mock.patch.object(v7.v6.ObservedDirectiveChannelV6, "_fuse",
                                   side_effect=[[(c, 1, None, {})] for c in near[:1]] + ([[("UNOBSERVED", None, None, {})]] if brk == "FAR" else [])
                                   + [[(c, 1, None, {})] for c in near[1:]]):
                got = [ch._fuse(1, "PROCEED", {}, 1.0)[0][0]]
                got.append(ch._fuse(1, "UNRELIABLE" if brk == "FAR" else brk, {}, 1.0)[0][0])
                got += [ch._fuse(1, "PROCEED", {}, 1.0)[0][0] for _ in range(2)]
            self.assertEqual(got[2:], ["UNOBSERVED", "PROCEED"], brk)

    def _cross(self, cls, h, net_cls, calls=(), gate=True, close=True, k=1, src="pose"):
        """calls: [(capture tau, signal)] in DELIVERY order; the reading's frame is tau 10.0."""
        from unittest import mock
        ch = channel()
        ch.proceed_net_gate, ch.close_stop_none, ch.proceed_k = gate, close, k
        ch.precaution_proceed_release = False
        ch._latest[1] = (12.0, "STOP", None, {"net_cls": "STOP", "net_tau": 12.0}, 0.0, 12.0)   # newer frame: ignored
        ch._votes[1] = [(10.0, ft, {"role": "police", "signal": sg}) for ft, sg in calls]
        geo = {"h": h, "net_tau": 10.0} if net_cls is None else {"h": h, "net_tau": 10.0, "net_cls": net_cls}
        with mock.patch.object(v7.v6.ObservedDirectiveChannelV6, "_fuse",
                               return_value=[(cls, 1, None, {"gesture_src": src})]):
            return [ch._fuse(1, cls, geo, 10.3)[0] for _ in range(k)][-1]

    def test_f1_proceed_needs_same_frame_net(self):          # REV4-1, REV5-1
        self.assertEqual(self._cross("PROCEED", 84, "STOP")[0], "UNOBSERVED")
        self.assertEqual(self._cross("PROCEED", 84, "UNSURE")[0], "UNOBSERVED")
        self.assertEqual(self._cross("PROCEED", 84, None)[0], "UNOBSERVED")             # no net: fail-safe
        self.assertEqual(self._cross("PROCEED", 84, "PROCEED")[0], "PROCEED")            # newer _latest not read
        self.assertEqual(self._cross("PROCEED", 84, "STOP", gate=False)[0], "PROCEED")

    def test_f1_before_k_history(self):                      # a net-rejected PROCEED breaks the k run
        from unittest import mock
        ch = channel()
        ch.proceed_net_gate, ch.proceed_k, ch.precaution_proceed_release = True, 2, False
        got = []
        for nc in ("PROCEED", "STOP", "PROCEED", "PROCEED"):
            with mock.patch.object(v7.v6.ObservedDirectiveChannelV6, "_fuse",
                                   return_value=[("PROCEED", 1, None, {"gesture_src": "pose"})]):
                got.append(ch._fuse(1, "PROCEED", {"h": 90, "net_cls": nc, "net_tau": 1.0}, 1.0)[0][0])
        self.assertEqual(got, ["UNOBSERVED", "UNOBSERVED", "UNOBSERVED", "PROCEED"])

    def test_f2c_close_stop_opposed(self):                   # REV4-2, REV5-2
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(9.0, "none")])[0], "NONE_SEEN")
        self.assertEqual(self._cross("STOP", 95, "PROCEED", [(9.0, "none")])[0], "STOP")      # below 100 px
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(9.0, "stop")])[0], "STOP")     # call agrees with STOP
        self.assertEqual(self._cross("STOP", 120, "UNSURE", [(9.0, "none")])[0], "STOP")      # net not confident
        self.assertEqual(self._cross("STOP", 120, "PROCEED")[0], "STOP")                      # no call
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(7.9, "none")])[0], "STOP")     # call too old
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(10.2, "none")])[0], "STOP")    # captured after frame
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(9.5, "stop"), (9.0, "none")])[0], "STOP")  # newest capture
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(9.0, "stop"), (9.5, "none")])[0], "NONE_SEEN")
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(9.0, "none")], src="net")[0], "STOP")  # pose only
        self.assertEqual(self._cross("STOP", 120, "PROCEED", [(9.0, "none")], close=False)[0], "STOP")

    def test_f3_real_provenance_recorded(self):              # REV7-1
        from unittest import mock
        ch = channel()
        ch.precaution_proceed_release, ch._precaution_src, ch._real_src = True, {1}, set()
        for cls, src, gsrc in (("SLOW", 1, "pose"), ("SLOW", 2, "net_precaution"), ("PROCEED", 3, "pose")):
            with mock.patch.object(v7.v6.ObservedDirectiveChannelV6, "_fuse",
                                   return_value=[(cls, src, None, {"gesture_src": gsrc})]):
                ch._fuse(src, cls, {"h": 90}, 1.0)
        self.assertEqual(ch._real_src, {1})                # precaution and PROCEED do not count as real

    def _alias_seq(self, order):
        """Two churn orders (REV6-1, REV7-1): the member's canonical id has real provenance, so a PROCEED from
        another track must take frozen A2 (escalate to STOP), never A2P."""
        mv3, m = self._mgr(set(), set())
        O, t = mv3.Observation, 1.0
        prec, real = m.precaution_sources, m.real_sources
        if order == "precaution_then_real":
            prec.add(1)
            for i in range(4):
                m.step(t, [O(i, 1, "SLOW", t, t)], 5.0); t += 0.5
            self.assertTrue(m.alias(1, 2, 0.95))
            real.add(2)
            m.step(t, [O(5, 2, "SLOW", t, t)], 5.0); t += 0.5
        else:
            real.add(1)
            for i in range(4):
                m.step(t, [O(i, 1, "SLOW", t, t)], 5.0); t += 0.5
            self.assertTrue(m.alias(1, 2, 0.95))
            prec.add(2)
            m.step(t, [O(5, 2, "SLOW", t, t)], 5.0); t += 0.5
        rows = []
        for i in range(10, 16):
            n0 = len(m.records)
            m.step(t, [O(i, 3, "PROCEED", t, t)], 5.0); t += 0.5
            rows += [r.get("row") for r in m.records[n0:]]
        self.assertNotIn("A2P", rows, order)
        self.assertIn("A2", rows, order)
        self.assertEqual(m.constraint(), "STOP", order)

    def test_f3_alias_precaution_then_real(self):
        self._alias_seq("precaution_then_real")

    def test_f3_alias_real_then_precaution(self):
        self._alias_seq("real_then_precaution")

    def _mgr(self, prec, real=None):
        sys.path.insert(0, str(WS / "c2_stage3" / "framework"))
        sys.path.insert(0, str(WS / "c2" / "e2_round2"))
        import manager_v3 as mv3
        import manager_s4
        return mv3, manager_s4.DirectiveStateManagerS4(mv3.Params(**LIVE), prec, set() if real is None else real)

    def test_f3_manager(self):                               # REV4-3
        for prec, first, want in ((True, "SLOW", None), (False, "SLOW", "STOP"), (True, "STOP", "STOP")):
            mv3, m = self._mgr({1} if prec else set())
            O, q, t = mv3.Observation, iter(range(1, 99)), 1.0
            for _ in range(4):
                m.step(t, [O(next(q), 1, first, t, t)], 5.0); t += 0.5
            self.assertEqual(m.constraint(), first)
            seen = []
            for _ in range(4):
                m.step(t, [O(next(q), 2, "PROCEED", t, t)], 5.0); t += 0.5
                seen.append(m.constraint())
            self.assertEqual(seen[-1], want, (prec, first))
            if prec and first == "SLOW":                    # released only once PROCEED support reaches threshold
                n_need = next(i for i, c in enumerate(seen) if c is None) + 1
                mv3b, m2 = self._mgr({1})
                O, q, t = mv3b.Observation, iter(range(1, 99)), 1.0
                for _ in range(4):
                    m2.step(t, [O(next(q), 1, "SLOW", t, t)], 5.0); t += 0.5
                for _ in range(n_need - 1):
                    m2.step(t, [O(next(q), 2, "PROCEED", t, t)], 5.0); t += 0.5
                self.assertEqual(m2.constraint(), "SLOW")
                self.assertGreaterEqual(n_need, 2)

    def _f5(self, f5, seq, f3=False, prec=()):
        """Run `seq` of (source, class) or ("tick", None) every 0.5 s; return the manager, its non-NOOP primary rows
        and, per step, (effective, reference) constraints where reference is the same manager without F5."""
        sys.path.insert(0, str(WS / "c2_stage3" / "framework"))
        sys.path.insert(0, str(WS / "c2" / "e2_round2"))
        import manager_v3 as mv3
        import manager_s4
        P = mv3.Params(**LIVE)
        m = manager_s4.DirectiveStateManagerS4(P, set(prec), set(), f3=f3, f5=f5)
        ref = manager_s4.DirectiveStateManagerS4(P, set(prec), set(), f3=f3, f5=False)
        O, q, t, rows, cons = mv3.Observation, iter(range(1, 999)), 1.0, [], []
        for src, cls in seq:
            arr = [] if src == "tick" else [O(next(q), src, cls, t, t)]
            m.step(t, arr, 5.0); ref.step(t, list(arr), 5.0); t += 0.5
            rows += [r["row"] for r in m.last_rows[0] if r.get("row") != "NOOP"]
            es, rs = m.snapshot(), ref.snapshot()
            cons.append((m.constraint(), ref.constraint(), (es["mode"], es["sources"]), (rs["mode"], rs["sources"])))
        return m, rows, cons

    def _never_weaker(self, cons):
        import manager_s4
        for i, (eff, ref, esnap, rsnap) in enumerate(cons):
            self.assertGreaterEqual(manager_s4.RANK[eff], manager_s4.RANK[ref], (i, cons))
            if manager_s4.RANK[eff] == manager_s4.RANK[ref]:          # REV10-1: then the pilot-3 manager governs
                self.assertEqual(esnap, rsnap, (i, cons))

    def test_f5_candidate_handover(self):                    # pilot-3 C4 PID gs_stop: candidate of an occluded track
        lost = [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "SLOW"), (2, "SLOW")]
        m, rows, cons = self._f5(False, lost)
        self.assertEqual((m.s.mode, m.constraint(), m.shadow), ("CANDIDATE", None, None))   # frozen: track 2 dropped
        self.assertNotIn("governed_by", m.snapshot())
        m, rows, cons = self._f5(True, lost)
        self.assertEqual(rows[-1], "C7")
        self.assertEqual((m.constraint(), list(m.s.members), m.snapshot()["governed_by"]), ("SLOW", [2], "primary"))
        self._never_weaker(cons)
        m, rows, cons = self._f5(True, [(1, "SLOW"), (2, "SLOW"), (2, "SLOW")])               # not occluded: frozen
        self.assertNotIn("C7", rows); self.assertIsNone(m.constraint())
        m, rows, cons = self._f5(True, [(1, "SLOW"), (1, "LOST_OCCLUDED"), (1, "NONE_SEEN"), (2, "SLOW"), (2, "SLOW")])
        self.assertNotIn("C7", rows)                                                          # reacquired: frozen
        m, rows, cons = self._f5(True, [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "SLOW")])      # below threshold
        self.assertEqual((m.s.candidate[:2], m.constraint()), (("SLOW", 1), None))           # no candidate replacement
        m, rows, cons = self._f5(True, [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "STOP"), (2, "STOP")])
        self.assertNotIn("C7", rows); self.assertEqual((rows[-1], m.constraint()), ("C1", "STOP"))   # STOP: frozen C1
        m, rows, cons = self._f5(True, [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "PROCEED"), (2, "PROCEED")])
        self.assertNotIn("C7", rows); self.assertEqual(m.s.candidate[:2], ("SLOW", 1))       # never on PROCEED

    def test_f5_equal_directive_shadow_governs(self):        # REV10-1: precaution flag / sources from pilot-3 manager
        seq = [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "SLOW"), (2, "SLOW"), (1, "SLOW")]
        m, rows, cons = self._f5(True, seq, prec=(1,))
        self.assertEqual((m.constraint(), m.shadow.constraint()), ("SLOW", "SLOW"))
        self.assertNotEqual(sorted(m.s.members, key=str), sorted(m.shadow.s.members, key=str))   # members diverge
        snap = m.snapshot()
        self.assertEqual((snap["governed_by"], snap["sources"], snap["mode"]),
                         ("shadow", m.shadow.snapshot()["sources"], m.shadow.s.mode))
        m, rows, cons = self._f5(True, [("tick", None)])                                        # both unconstrained
        self.assertEqual(m.snapshot()["governed_by"], "shadow")

    def test_f5_alias_rows_logged_both_sides(self):          # REV10-2: alias acceptance of each side is in last_rows
        sys.path.insert(0, str(WS / "c2_stage3" / "framework"))
        import manager_v3 as mv3
        import manager_s4
        m = manager_s4.DirectiveStateManagerS4(mv3.Params(**LIVE), set(), set(), f5=True)
        O, t = mv3.Observation, 1.0
        for q, (src, cls) in enumerate([(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "SLOW"), (2, "SLOW")], 1):
            m.step(t, [O(q, src, cls, t, t)], 5.0); t += 0.5
        m.alias(2, 7, 1.0)                                 # member of the primary (C7), unknown to the shadow
        m.step(t, [], 5.0)
        rows = {side: [r["row"] for r in m.last_rows[i] if r.get("kind") == "alias"] for i, side in enumerate("ps")}
        self.assertEqual(rows, {"p": ["ALIAS"], "s": ["ALIAS_REJECT"]})
        self.assertTrue(all("qid" in r for r in m.last_rows[0] if r.get("kind") == "arrival"))

    def test_f5_k1_not_restarted(self):                      # REV9-2: below threshold nothing is replaced; K1 on time
        m, rows, cons = self._f5(True, [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "SLOW")] + [("tick", None)] * 9)
        k1 = [i for i, r in enumerate(m.records) if r.get("row") == "K1"]
        self.assertEqual(len(k1), 1)
        self.assertLessEqual(m.records[k1[0]]["t"], 1.0 + 4.5 + 0.5)                         # original deadline
        self.assertEqual(m.s.mode, "IDLE")

    def test_f5_release_cannot_weaken(self):                 # REV9-1 counterexample: F5 -> F3 release -> old candidate
        seq = [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "SLOW"), (2, "SLOW"), (3, "PROCEED"), (3, "PROCEED"), (1, "SLOW")]
        m, rows, cons = self._f5(True, seq, f3=True, prec=(2,))
        self.assertIn("C7", rows); self.assertIn("A2P", rows)
        self._never_weaker(cons)
        self.assertEqual((cons[-1][1], m.constraint(), m.snapshot()["governed_by"]), ("SLOW", "SLOW", "shadow"))
        import itertools                                     # exhaustive short sequences: never weaker than reference
        alphabet = [(1, "SLOW"), (1, "LOST_OCCLUDED"), (2, "SLOW"), (2, "STOP"), (2, "PROCEED"), (3, "PROCEED"),
                    (2, "NONE_SEEN"), (1, "PROCEED"), (2, "LOST_EXIT"), ("tick", None)]
        for f3 in (False, True):
            for seq in itertools.product(alphabet, repeat=5):
                _, _, cons = self._f5(True, [(1, "SLOW"), (1, "LOST_OCCLUDED")] + list(seq), f3=f3, prec=(2,))
                self._never_weaker(cons)

    def test_f2c_none_seen_releases_via_manager(self):       # NONE_SEEN accumulates as frozen release evidence
        mv3, m = self._mgr(set())
        O, q, t = mv3.Observation, iter(range(1, 99)), 1.0
        for _ in range(4):
            m.step(t, [O(next(q), 1, "STOP", t, t)], 0.0); t += 0.5
        self.assertEqual(m.constraint(), "STOP")
        for _ in range(12):
            m.step(t, [O(next(q), 1, "NONE_SEEN", t, t)], 0.0); t += 0.5
        self.assertIsNone(m.constraint())

    def test_removed_options_rejected(self):                  # REV1-3 / REV1-4 options cannot be re-enabled silently
        src = (WS / "c2_stage4/framework/recognition_channel_v7.py").read_text(encoding="utf-8")
        self.assertIn('raise ValueError("net_keep_on_reacquire / th_auth_override were removed', src)
        self.assertIn("self._net_crops.pop(ev.get(\"track_id\"), None)", src)
        self.assertIn("for d in (self._votes, self._crops, self._yaw, self._last_req):", src)


if __name__ == "__main__":
    unittest.main()
