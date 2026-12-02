"""Persistent authority-aware directive-state manager (E2 implementation).

Implements the transition tables of
../contribution2_research_design_20261126/02_FRAMEWORK_SPECIFICATION.md, section 2 (filters F1-F4, observation rows
I1-A4 with default NOOP, clock rows K1-K3), plus one optional policy evaluated in this stage:

    K4 (silent-member retirement, off by default): in ACTIVE/HOLDING with |src| >= 2, a member whose newest accepted
       observation (or join time) is older than T_ret is removed from src. It never releases on its own; release
       still needs row A4 for every remaining member. K4 does NOT preserve the specification's release guarantee:
       after retirement, a STOP accepted from the retired authority can be released on the remaining authorities'
       evidence alone (an occluded authority that still signals STOP is indistinguishable from a lost track).

Written independently of directive_state_spec.py (a different data layout: per-source observation histories and an
explicit decision record) so that the differential test compares two encodings of the same table.

No simulator, model or evaluator dependency. State-level only: a release means the framework's constraint is removed;
it says nothing about vehicle motion or physical safety.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Optional

ACTIONABLE = frozenset({"STOP", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT"})
RELEASE_CLASSES = frozenset({"PROCEED", "NONE_SEEN"})
SOURCELESS = frozenset({"NO_AUTHORITY", "OTHER_TARGET"})
ALL_CLASSES = ACTIONABLE | RELEASE_CLASSES | SOURCELESS | {"UNOBSERVED"}
DETOURS = frozenset({"DETOUR_LEFT", "DETOUR_RIGHT"})


@dataclass(frozen=True)
class Params:
    alpha_max: float = 3.0  # s, maximum age rho - tau
    H: float = 6.0  # s, evidence horizon
    W_c: float = 4.5  # s, candidate window
    H_r: float = 4.0  # s, release freshness horizon
    theta: tuple = (("STOP", 1.0), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0), ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))
    theta_rej: float = 2.0
    m_p: int = 2
    m_n: int = 3
    T_rel: float = 3.0  # s
    v_stop: float = 1.0 / 3.6  # m/s (benchmark full-stop threshold, 1 km/h)
    T_ret: Optional[float] = None  # s; K4 off when None

    def th(self, c):
        return dict(self.theta)[c]


@dataclass(frozen=True)
class Observation:
    qid: object
    source: object  # track id; None for sourceless classes and UNOBSERVED
    cls: str
    tau: float  # capture time (s)
    rho: float  # time the result became available (s)
    q: float = 1.0

    def __post_init__(self):
        if self.cls not in ALL_CLASSES:
            raise ValueError(f"unknown observation class {self.cls}")
        if self.rho < self.tau:
            raise ValueError("result available before capture (rho < tau)")
        if self.cls in ACTIONABLE | RELEASE_CLASSES and self.source is None:
            raise ValueError(f"class {self.cls} needs a source")
        if self.cls in SOURCELESS | {"UNOBSERVED"} and self.source is not None:
            raise ValueError(f"class {self.cls} must not carry a source")


@dataclass
class _State:
    mode: str = "IDLE"
    directive: Optional[str] = None
    members: dict = field(default_factory=dict)  # source -> join time (epoch)
    candidate: Optional[tuple] = None  # (directive, source, tau_c)
    release_time: float = float("-inf")  # g_epoch
    newest_tau: float = float("-inf")
    histories: dict = field(default_factory=dict)  # source -> list[Observation] (accepted, capture order)
    sourceless: list = field(default_factory=list)  # accepted NO_AUTHORITY / OTHER_TARGET observations
    seen_qids: set = field(default_factory=set)
    seen_src_tau: set = field(default_factory=set)
    last_tick: float = float("-inf")


def _qid_key(q):
    """Deterministic order of query ids: numbers in numeric order, then other ids as text."""
    return (0, q, "") if isinstance(q, (int, float)) else (1, 0, str(q))


class DirectiveStateManager:
    def __init__(self, params: Params = Params()):
        self.p = params
        self.s = _State()
        self.records = []  # immutable decision records (dicts), one per arrival and per fired clock row

    # ------------------------------------------------------------------ public view
    def snapshot(self):
        s = self.s
        return dict(mode=s.mode, directive=s.directive, sources=tuple(sorted(s.members, key=str)),
                    epochs=tuple(sorted(s.members.items(), key=lambda kv: str(kv[0]))),
                    candidate=s.candidate, release_time=s.release_time)

    def constraint(self):
        """'STOP', 'SLOW', 'DETOUR_*' or None: what the adapter would enforce."""
        return self.s.directive if self.s.mode in ("ACTIVE", "HOLDING") else None

    # ------------------------------------------------------------------ evidence helpers
    def _support(self, cls, source, t, since):
        lo = max(since, t - self.p.H)
        return sum(o.q for o in self.s.histories.get(source, ()) if o.cls == cls and lo < o.tau <= t)

    def _since(self, source):
        return self.s.members.get(source, self.s.release_time)

    def _after_join(self, source, t):
        j = self._since(source)
        return [o for o in self.s.histories.get(source, ()) if j < o.tau <= t]

    def _released(self, source, t):
        tail = self._after_join(source, t)
        if not tail or tail[-1].tau < t - self.p.H_r:
            return False
        last_p, last_n = tail[-self.p.m_p:], tail[-self.p.m_n:]
        if len(last_p) == self.p.m_p and all(o.cls == "PROCEED" for o in last_p):
            return True
        return (len(last_n) == self.p.m_n and all(o.cls == "NONE_SEEN" for o in last_n)
                and last_n[-1].tau - last_n[0].tau >= self.p.T_rel)

    def _outside_stop_recent(self, t):
        for src, hist in self.s.histories.items():
            if src in self.s.members:
                continue
            if any(o.cls == "STOP" and t - self.p.H_r < o.tau <= t for o in hist):
                return True
        return False

    # ------------------------------------------------------------------ table
    def _decide(self, o):
        """Return (row, effect) for an accepted observation; effect is a callable or None (NOOP)."""
        s, p, k, c, t = self.s, self.p, o.source, o.cls, o.tau
        if s.mode == "IDLE":
            if c in ACTIONABLE:
                if self._support(c, k, t, s.release_time) >= p.th(c):
                    return "I1", lambda: self._activate(c, {k: t})
                return "I2", lambda: self._become_candidate(c, k, t)
            return "NOOP", None
        if s.mode == "CANDIDATE":
            d, kc, tc = s.candidate
            stop_ok = c == "STOP" and self._support("STOP", k, t, s.release_time) >= p.th("STOP")
            if stop_ok:
                return "C1", lambda: self._activate("STOP", {k: t})
            if k == kc and c == d and d != "STOP" and t - tc <= p.W_c and \
                    self._support(d, k, t, s.release_time) >= p.th(d):
                return "C2", lambda: self._activate(d, {k: t})
            if k == kc and c in ACTIONABLE and c != d:
                return "C3", lambda: setattr(s, "candidate", (c, kc, t))
            if c in SOURCELESS and sum(x.q for x in s.sourceless if tc < x.tau <= t) >= p.theta_rej:
                return "C4", self._to_idle_from_candidate
            return "NOOP", None
        # ACTIVE or HOLDING
        member = k in s.members
        if c == "STOP" and (s.directive != "STOP" or not member) and k is not None and \
                self._support("STOP", k, t, self._since(k)) >= p.th("STOP"):
            if s.directive != "STOP":
                return "A1", lambda: self._escalate(k, t)
            return "A1", lambda: s.members.__setitem__(k, t)
        if k is not None and not member and c in (ACTIONABLE | {"PROCEED"}) - {"STOP"} and \
                self._support(c, k, t, s.release_time) >= p.th(c):
            if c == s.directive:
                return "A2", lambda: s.members.__setitem__(k, t)
            return "A2", lambda: self._escalate(k, t)
        if member and len(s.members) == 1 and c in ACTIONABLE - {"STOP"} and c != s.directive and \
                self._support(c, k, t, self._since(k)) >= p.th(c):
            ok = True
            if s.directive == "STOP":  # weakening a STOP: release-grade evidence for the new directive
                tail = self._after_join(k, t)[-p.m_p:]
                ok = len(tail) == p.m_p and all(x.cls == c for x in tail) and not self._outside_stop_recent(t)
            if ok:
                return "A3", lambda: self._replace(c, k, t)
        if member and c in RELEASE_CLASSES and all(self._released(x, t) for x in s.members) and \
                not self._outside_stop_recent(t):
            return "A4", lambda: self._release(t)
        return "NOOP", None

    # ------------------------------------------------------------------ effects
    def _activate(self, d, members):
        s = self.s
        s.mode, s.directive, s.members, s.candidate = "ACTIVE", d, dict(members), None

    def _escalate(self, k, t):
        s = self.s
        s.members[k] = t
        for x in s.members:
            s.members[x] = t
        s.directive = "STOP"
        if s.mode != "HOLDING":
            s.mode = "ACTIVE"

    def _replace(self, c, k, t):
        s = self.s
        s.mode, s.directive, s.members = "ACTIVE", c, {k: t}

    def _release(self, t):
        s = self.s
        s.mode, s.directive, s.members, s.candidate, s.release_time = "IDLE", None, {}, None, t

    def _become_candidate(self, c, k, t):
        self.s.mode, self.s.candidate = "CANDIDATE", (c, k, t)

    def _to_idle_from_candidate(self):
        self.s.mode, self.s.candidate = "IDLE", None

    # ------------------------------------------------------------------ tick
    def step(self, t, arrivals=(), speed=0.0, detour_done=False):
        """Process one control tick. Arrivals must have rho <= t; ticks must strictly increase."""
        s, p = self.s, self.p
        if t <= s.last_tick:
            raise ValueError(f"tick time {t} not after previous tick {s.last_tick}")
        for o in arrivals:
            if o.rho > t:
                raise ValueError(f"observation {o.qid} available at {o.rho} after tick {t}")
        s.last_tick = t
        for o in sorted(arrivals, key=lambda o: (o.tau, str(o.source), _qid_key(o.qid))):
            before = self.snapshot()
            reason = None
            if o.cls == "UNOBSERVED":
                reason = "UNOBSERVED"
            elif o.rho - o.tau > p.alpha_max:
                reason = "STALE"
            elif o.tau < s.newest_tau:
                reason = "OUT_OF_ORDER"
            elif o.qid in s.seen_qids or (o.source, o.tau) in s.seen_src_tau:
                reason = "DUPLICATE"
            if reason:
                self.records.append(dict(kind="arrival", t=t, qid=o.qid, source=o.source, cls=o.cls, tau=o.tau,
                                         rho=o.rho, filter=reason, row="DISCARD", before=before, after=before))
                continue
            s.seen_qids.add(o.qid)
            s.seen_src_tau.add((o.source, o.tau))
            s.newest_tau = o.tau
            if o.source is None:
                s.sourceless.append(o)
            else:
                s.histories.setdefault(o.source, []).append(o)
            row, effect = self._decide(o)
            evidence = None if o.source is None else self._support(o.cls, o.source, o.tau, self._since(o.source))
            if effect:
                effect()
            self.records.append(dict(kind="arrival", t=t, qid=o.qid, source=o.source, cls=o.cls, tau=o.tau,
                                     rho=o.rho, filter="ACCEPT", row=row, evidence=evidence, before=before,
                                     after=self.snapshot()))
        self._clock(t, speed, detour_done)
        return self.snapshot()

    def _clock(self, t, speed, detour_done):
        s, p = self.s, self.p
        before = self.snapshot()
        row = None
        if s.mode == "CANDIDATE" and t - s.candidate[2] > p.W_c:
            row = "K1"
            self._to_idle_from_candidate()
        elif s.mode == "ACTIVE" and s.directive == "STOP" and speed < p.v_stop:
            row = "K2"
            s.mode = "HOLDING"
        elif s.mode == "ACTIVE" and s.directive in DETOURS and detour_done:
            row = "K3"
            self._release(t)
        elif p.T_ret is not None and s.mode in ("ACTIVE", "HOLDING") and len(s.members) >= 2:
            def last_seen(k):
                h = self.s.histories.get(k, [])
                return max([s.members[k]] + [o.tau for o in h])
            silent = sorted((last_seen(k), str(k), k) for k in s.members if t - last_seen(k) >= p.T_ret)
            if silent:
                row = "K4"
                del s.members[silent[0][2]]
        if row:
            self.records.append(dict(kind="clock", t=t, row=row, before=before, after=self.snapshot()))

    def copy(self):
        return copy.deepcopy(self)
