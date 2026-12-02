"""Directive-state manager with optional identity-aware STOP obligations.

The default behavior is the frozen round-one transition table.  Identity
handling is opt-in so reference traces can be compared without changing their
meaning.  A LOST member is retained indefinitely; disappearance is never a
release signal.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from typing import Optional

ACTIONABLE = frozenset({"STOP", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT"})
RELEASE_CLASSES = frozenset({"PROCEED", "NONE_SEEN"})
SOURCELESS = frozenset({"NO_AUTHORITY", "OTHER_TARGET"})
ALL_CLASSES = ACTIONABLE | RELEASE_CLASSES | SOURCELESS | {"UNOBSERVED"}
DETOURS = frozenset({"DETOUR_LEFT", "DETOUR_RIGHT"})


@dataclass(frozen=True)
class Params:
    alpha_max: float = 3.0
    H: float = 6.0
    W_c: float = 4.5
    H_r: float = 4.0
    theta: tuple = (("STOP", 1.0), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0),
                    ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))
    theta_rej: float = 2.0
    m_p: int = 2
    m_n: int = 3
    T_rel: float = 3.0
    duration_release: bool = False
    v_stop: float = 1.0 / 3.6
    T_ret: Optional[float] = None
    identity_aware: bool = False
    T_lost: float = 3.0
    c_alias: float = 0.8

    def th(self, cls):
        return dict(self.theta)[cls]


@dataclass(frozen=True)
class Observation:
    qid: object
    source: object
    cls: str
    tau: float
    rho: float
    q: float = 1.0
    zone_id: object = "ego"
    association_confidence: float = 1.0

    def __post_init__(self):
        if self.cls not in ALL_CLASSES:
            raise ValueError(f"unknown observation class {self.cls}")
        if self.rho < self.tau:
            raise ValueError("result available before capture (rho < tau)")
        if self.cls in ACTIONABLE | RELEASE_CLASSES and self.source is None:
            raise ValueError(f"class {self.cls} needs a source")
        if self.cls in SOURCELESS | {"UNOBSERVED"} and self.source is not None:
            raise ValueError(f"class {self.cls} must not carry a source")
        if not 0.0 <= self.association_confidence <= 1.0:
            raise ValueError("association_confidence must be in [0, 1]")


@dataclass
class _State:
    mode: str = "IDLE"
    directive: Optional[str] = None
    members: dict = field(default_factory=dict)
    candidate: Optional[tuple] = None
    release_time: float = float("-inf")
    newest_tau: float = float("-inf")
    histories: dict = field(default_factory=dict)
    sourceless: list = field(default_factory=list)
    seen_qids: set = field(default_factory=set)
    seen_src_tau: set = field(default_factory=set)
    last_tick: float = float("-inf")
    aliases: dict = field(default_factory=dict)
    track_status: dict = field(default_factory=dict)
    last_seen: dict = field(default_factory=dict)
    zones: dict = field(default_factory=dict)
    zone_confidence: dict = field(default_factory=dict)


def _qid_key(value):
    return (0, value, "") if isinstance(value, (int, float)) else (1, 0, str(value))


class DirectiveStateManager:
    def __init__(self, params: Params = Params()):
        self.p = params
        self.s = _State()
        self.records = []

    def snapshot(self):
        s = self.s
        out = dict(mode=s.mode, directive=s.directive,
                   sources=tuple(sorted(s.members, key=str)),
                   epochs=tuple(sorted(s.members.items(), key=lambda item: str(item[0]))),
                   candidate=s.candidate, release_time=s.release_time)
        if self.p.identity_aware:
            out["track_status"] = tuple(sorted(
                ((src, s.track_status.get(src, "CONFIRMED")) for src in s.members),
                key=lambda item: str(item[0])))
        return out

    def constraint(self):
        return self.s.directive if self.s.mode in ("ACTIVE", "HOLDING") else None

    def _canonical(self, source):
        while source in self.s.aliases and self.s.aliases[source] != source:
            source = self.s.aliases[source]
        return source

    def alias(self, old_track, new_track, confidence):
        """Apply a tracker reassociation without changing the original join epoch."""
        if not self.p.identity_aware:
            return False
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence must be in [0, 1]")
        old = self._canonical(old_track)
        accepted = confidence >= self.p.c_alias and old in self.s.members
        if accepted:
            self.s.aliases[new_track] = old
            self.s.track_status[old] = "CONFIRMED"
        self.records.append(dict(kind="alias", t=self.s.last_tick, old_track=old_track,
                                 new_track=new_track, confidence=confidence,
                                 row="ALIAS" if accepted else "ALIAS_REJECT"))
        return accepted

    def _support(self, cls, source, t, since):
        lo = max(since, t - self.p.H)
        return sum(o.q for o in self.s.histories.get(source, ())
                   if o.cls == cls and lo < o.tau <= t)

    def _since(self, source):
        return self.s.members.get(source, self.s.release_time)

    def _after_join(self, source, t):
        joined = self._since(source)
        return [o for o in self.s.histories.get(source, ()) if joined < o.tau <= t]

    def _released(self, source, t):
        tail = self._after_join(source, t)
        if not tail or tail[-1].tau < t - self.p.H_r:
            return False
        last_p, last_n = tail[-self.p.m_p:], tail[-self.p.m_n:]
        if len(last_p) == self.p.m_p and all(o.cls == "PROCEED" for o in last_p):
            return True
        if self.p.duration_release:
            none_tail = []
            for observation in reversed(tail):
                if observation.cls != "NONE_SEEN":
                    break
                if none_tail and none_tail[-1].tau - observation.tau > self.p.alpha_max:
                    break
                none_tail.append(observation)
            return (len(none_tail) >= 2
                    and none_tail[0].tau - none_tail[-1].tau >= self.p.T_rel)
        return (len(last_n) == self.p.m_n
                and all(o.cls == "NONE_SEEN" for o in last_n)
                and last_n[-1].tau - last_n[0].tau >= self.p.T_rel)

    def _release_covered(self, source, t):
        if self._released(source, t):
            return True
        s = self.s
        if not self.p.identity_aware or s.track_status.get(source) != "LOST":
            return False
        zone = s.zones.get(source)
        for other in s.members:
            if other == source or s.zones.get(other) != zone or not self._released(other, t):
                continue
            evidence = self._after_join(other, t)
            needed = self.p.m_p if evidence and evidence[-1].cls == "PROCEED" else self.p.m_n
            tail = evidence[-needed:]
            if tail and all(o.association_confidence >= self.p.c_alias for o in tail):
                return True
        return False

    def _outside_stop_recent(self, t):
        for source, history in self.s.histories.items():
            if source in self.s.members:
                continue
            if any(o.cls == "STOP" and t - self.p.H_r < o.tau <= t for o in history):
                return True
        return False

    def _decide(self, o):
        s, p, source, cls, t = self.s, self.p, o.source, o.cls, o.tau
        if s.mode == "IDLE":
            if cls in ACTIONABLE:
                if self._support(cls, source, t, s.release_time) >= p.th(cls):
                    return "I1", lambda: self._activate(cls, {source: t})
                return "I2", lambda: self._become_candidate(cls, source, t)
            return "NOOP", None
        if s.mode == "CANDIDATE":
            directive, candidate_source, candidate_time = s.candidate
            stop_ok = (cls == "STOP" and
                       self._support("STOP", source, t, s.release_time) >= p.th("STOP"))
            if stop_ok:
                return "C1", lambda: self._activate("STOP", {source: t})
            if (source == candidate_source and cls == directive and directive != "STOP"
                    and t - candidate_time <= p.W_c
                    and self._support(directive, source, t, s.release_time) >= p.th(directive)):
                return "C2", lambda: self._activate(directive, {source: t})
            if source == candidate_source and cls in ACTIONABLE and cls != directive:
                return "C3", lambda: setattr(s, "candidate", (cls, candidate_source, t))
            if (cls in SOURCELESS and
                    sum(x.q for x in s.sourceless if candidate_time < x.tau <= t) >= p.theta_rej):
                return "C4", self._to_idle_from_candidate
            return "NOOP", None

        member = source in s.members
        if (cls == "STOP" and (s.directive != "STOP" or not member) and source is not None
                and self._support("STOP", source, t, self._since(source)) >= p.th("STOP")):
            if s.directive != "STOP":
                return "A1", lambda: self._escalate(source, t)
            return "A1", lambda: self._add_member(source, t)
        if (source is not None and not member
                and cls in (ACTIONABLE | {"PROCEED"}) - {"STOP"}
                and self._support(cls, source, t, s.release_time) >= p.th(cls)):
            if cls == s.directive:
                return "A2", lambda: self._add_member(source, t)
            return "A2", lambda: self._escalate(source, t)
        if (member and len(s.members) == 1 and cls in ACTIONABLE - {"STOP"}
                and cls != s.directive
                and self._support(cls, source, t, self._since(source)) >= p.th(cls)):
            allowed = True
            if s.directive == "STOP":
                tail = self._after_join(source, t)[-p.m_p:]
                allowed = (len(tail) == p.m_p and all(x.cls == cls for x in tail)
                           and not self._outside_stop_recent(t))
            if allowed:
                return "A3", lambda: self._replace(cls, source, t)
        if (member and cls in RELEASE_CLASSES
                and all(self._release_covered(x, t) for x in s.members)
                and not self._outside_stop_recent(t)):
            return "A4", lambda: self._release(t)
        return "NOOP", None

    def _remember_member_metadata(self, source):
        if not self.p.identity_aware:
            return
        history = self.s.histories.get(source, ())
        if history:
            newest = history[-1]
            self.s.zones[source] = newest.zone_id
            self.s.zone_confidence[source] = newest.association_confidence
        self.s.track_status[source] = "CONFIRMED"

    def _add_member(self, source, t):
        self.s.members[source] = t
        self._remember_member_metadata(source)

    def _activate(self, directive, members):
        self.s.mode, self.s.directive = "ACTIVE", directive
        self.s.members, self.s.candidate = dict(members), None
        for source in members:
            self._remember_member_metadata(source)

    def _escalate(self, source, t):
        self.s.members[source] = t
        for member in self.s.members:
            self.s.members[member] = t
        self.s.directive = "STOP"
        self._remember_member_metadata(source)
        if self.s.mode != "HOLDING":
            self.s.mode = "ACTIVE"

    def _replace(self, cls, source, t):
        self.s.mode, self.s.directive, self.s.members = "ACTIVE", cls, {source: t}
        self._remember_member_metadata(source)

    def _release(self, t):
        self.s.mode, self.s.directive, self.s.members = "IDLE", None, {}
        self.s.candidate, self.s.release_time = None, t

    def _become_candidate(self, cls, source, t):
        self.s.mode, self.s.candidate = "CANDIDATE", (cls, source, t)

    def _to_idle_from_candidate(self):
        self.s.mode, self.s.candidate = "IDLE", None

    def step(self, t, arrivals=(), speed=0.0, detour_done=False):
        s, p = self.s, self.p
        if t <= s.last_tick:
            raise ValueError(f"tick time {t} not after previous tick {s.last_tick}")
        for observation in arrivals:
            if observation.rho > t:
                raise ValueError(f"observation {observation.qid} available after tick {t}")
        s.last_tick = t
        normalized = []
        for observation in arrivals:
            source = self._canonical(observation.source)
            normalized.append(replace(observation, source=source) if source != observation.source else observation)
        for o in sorted(normalized, key=lambda x: (x.tau, str(x.source), _qid_key(x.qid))):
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
                self.records.append(dict(kind="arrival", t=t, qid=o.qid, source=o.source,
                                         cls=o.cls, tau=o.tau, rho=o.rho, filter=reason,
                                         row="DISCARD", before=before, after=before))
                continue
            s.seen_qids.add(o.qid)
            s.seen_src_tau.add((o.source, o.tau))
            s.newest_tau = o.tau
            if o.source is None:
                s.sourceless.append(o)
            else:
                s.histories.setdefault(o.source, []).append(o)
                if p.identity_aware:
                    s.last_seen[o.source] = o.tau
                    s.track_status[o.source] = "CONFIRMED"
                    s.zones.setdefault(o.source, o.zone_id)
                    s.zone_confidence[o.source] = o.association_confidence
            row, effect = self._decide(o)
            evidence = None if o.source is None else self._support(
                o.cls, o.source, o.tau, self._since(o.source))
            if effect:
                effect()
            self.records.append(dict(kind="arrival", t=t, qid=o.qid, source=o.source,
                                     cls=o.cls, tau=o.tau, rho=o.rho, filter="ACCEPT",
                                     row=row, evidence=evidence, before=before,
                                     after=self.snapshot()))
        self._clock(t, speed, detour_done)
        return self.snapshot()

    def _clock(self, t, speed, detour_done):
        s, p = self.s, self.p
        if p.identity_aware:
            for source in s.members:
                if t - s.last_seen.get(source, s.members[source]) >= p.T_lost:
                    s.track_status[source] = "LOST"
        before, row = self.snapshot(), None
        if s.mode == "CANDIDATE" and t - s.candidate[2] > p.W_c:
            row = "K1"
            self._to_idle_from_candidate()
        elif s.mode == "ACTIVE" and s.directive == "STOP" and speed < p.v_stop:
            row = "K2"
            s.mode = "HOLDING"
        elif s.mode == "ACTIVE" and s.directive in DETOURS and detour_done:
            row = "K3"
            self._release(t)
        elif (not p.identity_aware and p.T_ret is not None
              and s.mode in ("ACTIVE", "HOLDING") and len(s.members) >= 2):
            def last_seen(source):
                history = s.histories.get(source, [])
                return max([s.members[source]] + [o.tau for o in history])
            silent = sorted((last_seen(source), str(source), source) for source in s.members
                            if t - last_seen(source) >= p.T_ret)
            if silent:
                row = "K4"
                del s.members[silent[0][2]]
        if row:
            self.records.append(dict(kind="clock", t=t, row=row, before=before,
                                     after=self.snapshot()))

    def copy(self):
        return copy.deepcopy(self)

