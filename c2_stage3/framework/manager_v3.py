"""Directive-state manager v3: the frozen round-2 manager (c2/e2_round2/manager_v2.py, identity-aware C7) plus three
source-bearing observation classes for target-association changes and for how an authority left the camera view.

Unchanged: every transition of manager_v2 for its own classes (verified by running the frozen manager_v2 test suites,
including the S01-S13 differential traces and the 300-stream S13 regression, against this class:
c2_stage3/framework/test_manager_v3.py). Disappearance alone is still never a release signal.

New classes (all carry a source = track id):
  RETARGET      the source is an authority whose signal is addressed to another road user (observed association
                change: body / gesture turned away from this lane). Rejects a pending candidate of that source when its
                last `m_retarget` observations are RETARGET; a
                member's obligation is released only when its last `m_retarget` observations are all RETARGET over at
                least `T_retarget` seconds, the source made no ego-addressed STOP in that span, and no other authority
                made a recent STOP (row A5).
  LOST_OCCLUDED the source's track ended inside the image (not at an edge): the authority is assumed to be still there.
                Recorded only; the obligation persists (no release, no timeout).
  LOST_EXIT     the source's track ended at the lateral image edge after moving outward while the ego advanced: the
                vehicle has drawn level with / passed the authority, so it is no longer ahead of the vehicle.
                A member that exits is marked EXITED. When EVERY member of an obligation has EXITED and none has been
                re-acquired (a later observation of that source or an accepted alias clears EXITED), the obligation is
                released (row A6). A6 needs geometric exit evidence for every member; an authority that is merely not
                visible (occluded, out of frame without exit evidence, or stale) keeps the obligation.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from pathlib import Path

_V2 = Path(__file__).resolve().parents[2] / "c2" / "e2_round2"
if str(_V2) not in sys.path:
    sys.path.insert(0, str(_V2))
import manager_v2 as _m2  # noqa: E402

NEW_CLASSES = frozenset({"RETARGET", "LOST_OCCLUDED", "LOST_EXIT"})
ALL_CLASSES = _m2.ALL_CLASSES | NEW_CLASSES
Params2 = _m2.Params


@dataclass(frozen=True)
class Params(_m2.Params):
    m_retarget: int = 2
    T_retarget: float = 1.0
    exit_release: bool = True
    retarget_release: bool = True
    per_source_order: bool = False   # opt-in (REV15-2): out-of-order filter per source instead of global


@dataclass(frozen=True)
class Observation(_m2.Observation):
    def __post_init__(self):
        if self.cls in NEW_CLASSES:
            if self.source is None:
                raise ValueError(f"class {self.cls} needs a source")
            if self.rho < self.tau:
                raise ValueError("result available before capture (rho < tau)")
            if not 0.0 <= self.association_confidence <= 1.0:
                raise ValueError("association_confidence must be in [0, 1]")
            return
        super().__post_init__()


class DirectiveStateManager(_m2.DirectiveStateManager):
    def __init__(self, params=Params()):
        super().__init__(params)
        self.exited = set()
        self._src_newest = {}

    def step(self, t, arrivals=(), speed=0.0, detour_done=False):
        """With per_source_order: an observation is out of order only if it is older than the newest ACCEPTED
        capture time of the SAME source (sourceless observations form one stream). Duplicate, staleness and every
        transition are the frozen ones; with per_source_order False this is the frozen step unchanged."""
        if not getattr(self.p, "per_source_order", False):
            return super().step(t, arrivals, speed, detour_done)
        keep = []
        for o in arrivals:
            src = self._canonical(o.source)
            if o.cls != "UNOBSERVED" and o.tau < self._src_newest.get(src, float("-inf")):
                snap = self.snapshot()
                self.records.append(dict(kind="arrival", t=t, qid=o.qid, source=o.source, cls=o.cls, tau=o.tau,
                                         rho=o.rho, filter="OUT_OF_ORDER_SOURCE", row="DISCARD", before=snap,
                                         after=snap))
                continue
            keep.append(o)
        self.s.newest_tau = float("-inf")       # the frozen global check never fires; per-source check above
        n0 = len(self.records)
        out = super().step(t, keep, speed, detour_done)
        for r in self.records[n0:]:
            if r.get("kind") == "arrival" and r.get("filter") == "ACCEPT":
                src = self._canonical(r["source"])
                self._src_newest[src] = max(self._src_newest.get(src, float("-inf")), r["tau"])
        return out

    # an observation of a source (other than an exit) or an accepted alias re-acquires it
    def alias(self, old_track, new_track, confidence):
        ok = super().alias(old_track, new_track, confidence)
        if ok:
            self.exited.discard(self._canonical(old_track))
        return ok

    def snapshot(self):
        out = super().snapshot()
        if self.exited:
            out["exited"] = tuple(sorted(self.exited, key=str))
        return out

    def _retarget_confirmed(self, source, t):
        """The CURRENT run of consecutive RETARGET observations of this source (its suffix) has at least m_retarget
        members and spans at least T_retarget from its first member (REV16-3: measuring only the last m_retarget
        made the rule unreachable at a 0.5-s emission cadence)."""
        p = self.p
        hist = self._after_join(source, t)
        suffix = []
        for o in reversed(hist):
            if o.cls != "RETARGET":
                break
            suffix.append(o)
        if len(suffix) < p.m_retarget:
            return False
        return suffix[0].tau - suffix[-1].tau >= p.T_retarget

    def _decide(self, o):
        s, p, source, cls, t = self.s, self.p, o.source, o.cls, o.tau
        if cls not in NEW_CLASSES:
            if source is not None:
                self.exited.discard(source)
            return super()._decide(o)
        if cls == "LOST_OCCLUDED":
            return "OCC", None
        if cls == "LOST_EXIT":
            if source in s.members or (s.mode == "CANDIDATE" and s.candidate[1] == source):
                self.exited.add(source)
            if (s.mode == "CANDIDATE" and s.candidate[1] == source):
                return "C5", self._to_idle_from_candidate
            if (p.exit_release and s.mode in ("ACTIVE", "HOLDING") and s.members
                    and all(m in self.exited for m in s.members) and not self._outside_stop_recent(t)):
                return "A6", lambda: self._release_v3(t)
            return "EXIT", None
        # RETARGET
        if s.mode == "CANDIDATE" and s.candidate[1] == source:
            tail = self.s.histories.get(source, [])[-p.m_retarget:]
            if len(tail) == p.m_retarget and all(x.cls == "RETARGET" for x in tail):
                return "C6", self._to_idle_from_candidate
            return "NOOP", None
        if (p.retarget_release and s.mode in ("ACTIVE", "HOLDING") and source in s.members
                and self._retarget_confirmed(source, t) and not self._outside_stop_recent(t)):
            if len(s.members) == 1:
                return "A5", lambda: self._release_v3(t)
            return "A5m", lambda: self._drop_member(source)
        return "NOOP", None

    def _drop_member(self, source):
        self.s.members.pop(source, None)
        self.exited.discard(source)

    def _release_v3(self, t):
        self._release(t)
        self.exited.clear()


def make_observation(*args, **kw):
    return Observation(*args, **kw)


if __name__ == "__main__":
    th = (("STOP", 2.0), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0), ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))
    P = Params(theta=th, duration_release=True, identity_aware=True)
    O = Observation
    # occlusion keeps a STOP; exit of the only member releases it
    m = DirectiveStateManager(P)
    m.step(1.0, [O(1, "A", "STOP", 1.0, 1.0)], 5.0)
    m.step(1.5, [O(2, "A", "STOP", 1.5, 1.5)], 5.0)
    assert m.constraint() == "STOP"
    m.step(2.0, [O(3, "A", "LOST_OCCLUDED", 2.0, 2.0)], 0.0)
    m.step(9.0, [], 0.0)
    assert m.constraint() == "STOP"
    m.step(9.5, [O(4, "A", "LOST_EXIT", 9.5, 9.5)], 0.0)
    assert m.constraint() is None
    # re-acquisition after an exit clears it; a second member that has not exited keeps the obligation
    m = DirectiveStateManager(P)
    m.step(1.0, [O(1, "A", "STOP", 1.0, 1.0), O(2, "B", "STOP", 1.0, 1.0)], 5.0)
    m.step(1.5, [O(3, "A", "STOP", 1.5, 1.5), O(4, "B", "STOP", 1.5, 1.5)], 5.0)
    m.step(2.0, [O(5, "A", "LOST_EXIT", 2.0, 2.0)], 1.0)
    assert m.constraint() == "STOP"
    # retarget: two RETARGET >= 1 s apart release a single-member STOP
    m = DirectiveStateManager(P)
    m.step(1.0, [O(1, "A", "STOP", 1.0, 1.0)], 5.0)
    m.step(1.5, [O(2, "A", "STOP", 1.5, 1.5)], 5.0)
    m.step(2.0, [O(3, "A", "RETARGET", 2.0, 2.0)], 1.0)
    assert m.constraint() == "STOP"
    m.step(3.0, [O(4, "A", "RETARGET", 3.0, 3.0)], 1.0)
    assert m.constraint() is None
    # per-source order: an older observation of another source is not discarded
    P2 = Params(theta=th, duration_release=True, identity_aware=True, per_source_order=True)
    m = DirectiveStateManager(P2)
    m.step(10.0, [O(1, "B", "NONE_SEEN", 10.0, 10.0)], 5.0)
    m.step(10.1, [O(2, "A", "STOP", 9.5, 10.1)], 5.0)
    m.step(10.2, [O(3, "A", "STOP", 9.6, 10.2)], 5.0)
    assert m.constraint() == "STOP", m.snapshot()
    m.step(10.3, [O(4, "A", "STOP", 9.0, 10.3)], 5.0)     # older than A's newest -> discarded
    assert m.records[-1]["filter"] == "OUT_OF_ORDER_SOURCE" or any(
        r.get("filter") == "OUT_OF_ORDER_SOURCE" for r in m.records[-3:])
    m = DirectiveStateManager(P)                             # frozen global rule (default) discards it
    m.step(10.0, [O(1, "B", "NONE_SEEN", 10.0, 10.0)], 5.0)
    m.step(10.1, [O(2, "A", "STOP", 9.5, 10.1)], 5.0)
    m.step(10.2, [O(3, "A", "STOP", 9.6, 10.2)], 5.0)
    assert m.constraint() is None
    print("manager_v3 self-check ok")
