"""Stage-4 revised observation-based precaution and STOP reference (policy "feasibility", condition D).

Built on the frozen Stage-3 CAUTION adapter (c2_stage3/framework/caution.py) and the frozen Reactive Control adapter
(c2/adapters/reactive.py); composition unchanged: brake_out = max(model, adapter), throttle_out <= model throttle,
steering never changed (the model's own collision avoidance and mandatory braking are preserved).

Precaution (constraint SLOW flagged `precaution`: an authority is visible but its signal / addressee is unresolved):
    v_ref = max(V_CREEP, min(v_stage3(d_boundary), v_feasible(d_avail)))
    v_feasible = the largest v with  v * T_RESP + v^2 / (2 * A_REF) + M <= d_avail
    d_avail    = authority_range - STANDOFF   (monocular range of the authority track from its box height)
    T_RESP     = 1.3 s = 1.0 s directive confirmation (two 0.5-s observations) + 0.3 s observation age (Stage-3 p95)
    A_REF      = 3.4 m/s^2 (the design deceleration the GREEN STOP protocol uses), M = 1.0 m
    STANDOFF   = 6.0 m: do not come closer than this to a directing authority while its signal is unresolved.
                 DECLARED POLICY PARAMETER, chosen during development with knowledge of the Town03 station (the painted
                 line lies about 6.4 m before the officer there); reported with a sensitivity check.
  The floor V_CREEP keeps the vehicle moving: a precaution never becomes a stop by itself.
STOP after the observed map boundary is passed (the boundary is unknown or behind the vehicle): the stopping reference
  becomes authority_range - STANDOFF (if known) and the 2-s cruise allowance of the frozen STOP profile is removed
  (braking starts at acceptance). Before the boundary the frozen STOP profile is used unchanged.
These are reference feasibility rules, not a guarantee of physical stopping capability.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

_W = Path(__file__).resolve().parents[2]
for p in (str(_W / "c2" / "adapters"), str(_W / "c2_stage3" / "framework")):
    if p not in sys.path:
        sys.path.insert(0, p)
from caution import D_DECIDE, V_CREEP, CautionReactiveAdapter  # noqa: E402
from reactive import A_BRAKE_FULL, A_C, T_CRUISE_MAX  # noqa: E402

T_RESP, A_REF, M_REF, STANDOFF = 1.3, 3.4, 1.0, 6.0


def d_required(v, T=T_RESP, a=A_REF, m=M_REF):
    return v * T + v * v / (2.0 * a) + m


def v_feasible(d_avail, T=T_RESP, a=A_REF, m=M_REF):
    """Largest v with d_required(v) <= d_avail (0 if even v = 0 does not fit)."""
    d = d_avail - m
    if d <= 0:
        return 0.0
    return a * (-T + math.sqrt(T * T + 2.0 * d / a))


class FeasibilityCautionAdapter(CautionReactiveAdapter):
    name = "reactive_feasibility"

    def __init__(self, *a, standoff=STANDOFF, t_resp=T_RESP, a_ref=A_REF, m_ref=M_REF, **kw):
        super().__init__(*a, **kw)
        self.range_m = None
        self.standoff, self.t_resp, self.a_ref, self.m_ref = standoff, t_resp, a_ref, m_ref
        self._stop_past_boundary = None

    def apply(self, control, constraint, v, d_front, sim_time, copy_control):
        if constraint == "STOP":
            if self.profile.t0 is None:                      # acceptance tick: decide the reference once
                self._stop_past_boundary = d_front is None or d_front <= 0.0
                self.profile.t_cruise = 0.0 if self._stop_past_boundary else T_CRUISE_MAX
            d_use = d_front
            if self._stop_past_boundary and self.range_m is not None:
                d_use = self.range_m - self.standoff
            out, rec = super().apply(control, constraint, v, d_use, sim_time, copy_control)
            rec.update(policy="feasibility", stop_past_boundary=self._stop_past_boundary, authority_range_m=self.range_m,
                       d_reference=None if d_use is None else round(d_use, 3), d_front_map=d_front)
            return out, rec
        self._stop_past_boundary = None
        self.profile.t_cruise = T_CRUISE_MAX
        if not (self.caution and constraint == "SLOW"):
            return super().apply(control, constraint, v, d_front, sim_time, copy_control)
        self.profile.ref(None, v, d_front, sim_time)
        if self.active_since is None:
            self.active_since = sim_time
        out = copy_control(control)
        thr0, brk0, st0 = float(out.throttle), float(out.brake), float(out.steer)
        v3 = math.sqrt(2.0 * A_C * max(d_front - D_DECIDE, 0.0)) if d_front is not None else float("inf")
        d_avail = None if self.range_m is None else self.range_m - self.standoff
        vf = v_feasible(d_avail, self.t_resp, self.a_ref, self.m_ref) if d_avail is not None else float("inf")
        v_ref = max(V_CREEP, min(v3, vf))
        if math.isinf(v_ref):                                   # neither reference known: frozen SLOW behaviour
            return super().apply(control, constraint, v, d_front, sim_time, copy_control)
        dist = min(x for x in (d_front - D_DECIDE if d_front is not None else None,
                               d_avail - self.m_ref if d_avail is not None else None) if x is not None)
        a_req = max(0.0, v * v - v_ref * v_ref) / (2.0 * max(dist, 0.5))
        thr, brk = thr0, brk0
        if v > v_ref + 0.2:
            thr = 0.0
            brk = max(brk0, min(1.0, 0.1 + 0.35 * (v - v_ref) + min(a_req, self.a_ref) / A_BRAKE_FULL))
            phase = "brake"
        elif v > v_ref:
            thr, phase = 0.0, "coast"
        else:
            thr = min(thr0, max(0.0, 0.5 * (v_ref - v)))
            phase = "cap" if thr < thr0 else "track"
        if brk > 0.0:
            thr = 0.0
        out.throttle, out.brake = float(thr), float(brk)
        rec = dict(adapter="reactive_feasibility", policy="feasibility", constraint="SLOW", caution=True,
                   v=round(v, 3), d_front=None if d_front is None else round(d_front, 3), authority_range_m=self.range_m,
                   d_avail=None if d_avail is None else round(d_avail, 3), v_stage3=None if math.isinf(v3) else round(v3, 3),
                   v_feasible=None if math.isinf(vf) else round(vf, 3), v_ref=round(v_ref, 3), a_req=round(a_req, 3),
                   phase=phase, orig_throttle=round(thr0, 3), orig_brake=round(brk0, 3), orig_steer=round(st0, 4),
                   intervened=(abs(thr - thr0) > 1e-6 or abs(brk - brk0) > 1e-6),
                   out_throttle=round(thr, 3), out_brake=round(brk, 3), out_steer=round(st0, 4))
        return out, rec


if __name__ == "__main__":
    class C:
        throttle, brake, steer = 0.6, 0.0, 0.01

    class Ctl:
        pass

    def cp(c):
        o = Ctl()
        o.throttle, o.brake, o.steer = c.throttle, c.brake, c.steer
        return o
    assert abs(d_required(v_feasible(20.0)) - 20.0) < 1e-6
    assert v_feasible(0.5) == 0.0
    a = FeasibilityCautionAdapter()
    a.caution, a.range_m = True, 30.0                         # 24 m available -> v_feasible ~ 8.9 m/s: no braking
    o, r = a.apply(C(), "SLOW", 6.5, 30.0, 1.0, cp)
    assert o.brake == 0.0 and r["v_feasible"] > 6.5, r
    a.range_m = 14.0                                          # 8 m available -> v_feasible ~ 4.3 m/s: brake
    o, r = a.apply(C(), "SLOW", 6.5, 20.0, 2.0, cp)
    assert o.brake > 0 and r["v_ref"] < 6.5, r
    a.range_m = 6.5                                           # inside the standoff: creep floor, never a stop
    o, r = a.apply(C(), "SLOW", 1.0, -3.0, 3.0, cp)
    assert r["v_ref"] == V_CREEP and o.brake == 0.0, r
    a.caution = False
    a.range_m = 10.0                                          # STOP accepted past the map boundary: reference
    o, r = a.apply(C(), "STOP", 1.4, -8.0, 4.0, cp)           # = range - standoff = 4 m, no cruise allowance
    assert r["stop_past_boundary"] and r["d_reference"] == 4.0 and a.profile.t_cruise == 0.0, r
    o, r = a.apply(C(), "STOP", 1.4, -8.2, 4.5, cp)
    assert o.brake > 0 or o.throttle == 0.0, r
    b = FeasibilityCautionAdapter()                           # STOP before the boundary: frozen profile unchanged
    o, r = b.apply(C(), "STOP", 6.5, 20.0, 1.0, cp)
    assert not r["stop_past_boundary"] and b.profile.t_cruise == T_CRUISE_MAX, r
    print("caution_v2 self-check ok")
