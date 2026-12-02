"""Stage-4 manager: the frozen Stage-3 manager plus two switchable rules.

F3 (REV4-3, `f3`): while the active directive is a precaution SLOW held only by precaution sources (tracks that produced
a net_precaution / vlm_precaution SLOW), a threshold-confirmed PROCEED from a non-member releases the precaution instead
of being read as a second authority (frozen row A2 escalates to STOP; with track churn the "second authority" is the
same officer under a new id). Any STOP directive keeps the frozen rules, so an accepted STOP is never released here.
F3 never applies when any current member is (by manager canonical id, so across aliases in either order) a source
that has ever given a real STOP / SLOW / DETOUR in the episode (REV7-1): provenance is conservative, never cleared.

F5 (pilot 3, REV9, `f5`): candidate handover with a frozen shadow.
- Defect: a pending candidate ignores actionable readings of any other source (NOOP) until K1 unless they reach the
  STOP threshold (C1), and the frozen manager never aliases a candidate. With track churn the officer's new id is
  "another source", so its readings are dropped for up to W_c.
- Rule C7: while the candidate's source is occluded (its latest accepted reading is LOST_OCCLUDED), a SLOW / DETOUR
  reading of a different canonical source whose own support reaches the class threshold activates that directive.
  Below threshold the frozen rows apply unchanged (no candidate replacement, so K1 is never restarted).
- Shadow: the manager without F5 (same F3 setting) runs on the identical inputs. The effective constraint is the more
  restrictive of the two (STOP > DETOUR > SLOW > none). The shadow governs unless the primary is strictly more
  restrictive (REV10-1), so mode, sources, precaution flag and range are the pilot-3 manager's whenever the primary
  adds nothing; F5 can never be less restrictive than the pilot-3 manager at any tick, whatever releases follow.
- Attribution (REV10-2): `last_rows` holds, per side, every manager record since the previous tick (alias rows
  included, as aliases are applied between ticks) as compact dicts.
"""
import manager_v3 as mv3

ACTIONABLE = mv3._m2.ACTIONABLE
RANK = {None: 0, "SLOW": 1, "DETOUR_LEFT": 2, "DETOUR_RIGHT": 2, "STOP": 3}
_Base = mv3.DirectiveStateManager
_KEYS = ("kind", "qid", "source", "cls", "tau", "row", "old_track", "new_track", "confidence")


def _compact(records):
    return tuple({k: r[k] for k in _KEYS if r.get(k) is not None} for r in records)


class DirectiveStateManagerS4(_Base):
    def __init__(self, params, precaution_sources, real_sources, f3=True, f5=False):
        super().__init__(params)
        self.precaution_sources = precaution_sources       # live sets owned by the channel
        self.real_sources = real_sources
        self.f3, self.f5 = f3, f5
        self._lost_occ = set()                             # canonical sources whose latest reading is LOST_OCCLUDED
        self._raw = False
        self.last_rows = ((), ())
        self._mark = [0, 0]                                # record counts at the end of the previous tick
        self.shadow = DirectiveStateManagerS4(params, precaution_sources, real_sources, f3=f3) if f5 else None

    # -------------------------------------------------------------- composition (F5 only)
    def _governing(self):
        if self.shadow is None:
            return self
        own, sh = _Base.constraint(self), self.shadow.constraint()
        return self.shadow if RANK[sh] >= RANK[own] else self

    def constraint(self):
        g = self._governing()
        return _Base.constraint(g)

    def snapshot(self):
        if self._raw or self.shadow is None:
            return super().snapshot()
        g = self._governing()
        out = _Base.snapshot(g) if g is self else g.snapshot()
        out["governed_by"] = "primary" if g is self else "shadow"
        return out

    def alias(self, old_track, new_track, confidence):
        if self.shadow is not None:
            self.shadow.alias(old_track, new_track, confidence)
        return super().alias(old_track, new_track, confidence)

    def step(self, t, arrivals=(), speed=0.0, detour_done=False):
        if self.shadow is not None:
            self.shadow.step(t, arrivals, speed, detour_done)
        self._raw = True
        try:
            super().step(t, arrivals, speed, detour_done)
        finally:
            self._raw = False
        if self.shadow is not None:
            self.last_rows = (_compact(self.records[self._mark[0]:]), _compact(self.shadow.records[self._mark[1]:]))
            self._mark = [len(self.records), len(self.shadow.records)]
        return self.snapshot()

    # -------------------------------------------------------------- rules
    def _decide(self, o):
        s = self.s
        if o.source is not None:
            c = self._canonical(o.source)
            (self._lost_occ.add if o.cls == "LOST_OCCLUDED" else self._lost_occ.discard)(c)
        if (self.f3 and s.mode == "ACTIVE" and s.directive == "SLOW" and o.cls == "PROCEED" and o.source is not None
                and s.members and o.source not in s.members
                and {self._canonical(m) for m in s.members} <= {self._canonical(x) for x in self.precaution_sources}
                and not {self._canonical(m) for m in s.members} & {self._canonical(x) for x in self.real_sources}
                and self._support("PROCEED", o.source, o.tau, s.release_time) >= self.p.th("PROCEED")):
            return "A2P", lambda: self._release(o.tau)
        if (self.f5 and s.mode == "CANDIDATE" and o.cls in ACTIONABLE - {"STOP"} and o.source is not None
                and self._canonical(o.source) != self._canonical(s.candidate[1])
                and self._canonical(s.candidate[1]) in self._lost_occ
                and self._support(o.cls, o.source, o.tau, s.release_time) >= self.p.th(o.cls)):
            self.exited.discard(o.source)              # as the frozen path does for a source-bearing reading
            return "C7", lambda: self._activate(o.cls, {o.source: o.tau})
        return super()._decide(o)
