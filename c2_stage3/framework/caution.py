"""Approach caution for an unresolved authority signal (stage 3): a Reactive Control envelope used only while the
directive state is a PRECAUTION (the observed channel has seen an authority at the junction ahead but cannot yet
read its gesture: below ~80 px the gesture is not resolvable from the camera).

Physical reasoning (Town03 GREEN STOP geometry, 1280 x 720 / 90 deg camera): the learned gesture model needs the
director at >= 80 px, i.e. within about 14 m of the officer, about 9.7 m before the stopping boundary; it then needs
about 1.8 s (1-s pose window, two 0.5-s observations, latency) to confirm STOP or PROCEED. To still stop 1 m before
the boundary at 3 m/s^2 after that, the vehicle must be at <= ~3.6 m/s when the officer becomes readable. The frozen
SLOW envelope (10 km/h floor, envelope to the boundary itself) allows ~7 m/s there. CAUTION therefore follows
    v_ref(d) = max(V_CREEP, sqrt(2 * A_C * max(d - D_DECIDE, 0)))
reaching the creep speed V_CREEP D_DECIDE metres before the boundary and creeping on until the near-range recogniser
resolves the signal (STOP -> stop at the boundary; PROCEED / no signal / other addressee / passed -> released).
Without a known boundary, CAUTION falls back to the frozen SLOW behaviour.
D_DECIDE is set for the observed stopping boundary (the first junction entry on the road map), which in the Town03
GREEN STOP station lies about 9.7 m before the painted stop line (development episodes e4/dev6: d_front 10.3 m at a
painted-line distance of 20.0 m): the officer becomes readable (>= 80 px) about where the vehicle reaches that
boundary, so creep speed is reached 1 m before it and KEPT after the boundary until the signal is resolved (the first
values, 7.5 m with a fallback to the 10 km/h SLOW once past the boundary, made the vehicle creep from about 17 m before
the line and then cross the painted line at 9 km/h before the STOP was read; e4/dev6).

Composition is the frozen one: brake_out = max(model, adapter), throttle_out <= model throttle, steering unchanged.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

_A = Path(__file__).resolve().parents[2] / "c2" / "adapters"
if str(_A) not in sys.path:
    sys.path.insert(0, str(_A))
from reactive import A_BRAKE_FULL, A_C, ReactiveControlAdapter  # noqa: E402

V_CREEP = 1.5       # m/s (5.4 km/h)
D_DECIDE = 1.0      # m before the OBSERVED boundary at which the creep speed is reached (see below)


class CautionReactiveAdapter(ReactiveControlAdapter):
    """ReactiveControlAdapter + the CAUTION envelope when `self.caution` is True and the constraint is SLOW."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.caution = False

    def apply(self, control, constraint, v, d_front, sim_time, copy_control):
        if not (self.caution and constraint == "SLOW" and d_front is not None):
            return super().apply(control, constraint, v, d_front, sim_time, copy_control)   # unknown boundary
        self.profile.ref(None, v, d_front, sim_time)
        if self.active_since is None:
            self.active_since = sim_time
        out = copy_control(control)
        thr0, brk0, st0 = float(out.throttle), float(out.brake), float(out.steer)
        v_ref = max(V_CREEP, math.sqrt(2.0 * A_C * max(d_front - D_DECIDE, 0.0)))   # past the boundary: creep
        a_req = max(0.0, v * v - v_ref * v_ref) / (2.0 * max(d_front - D_DECIDE, 0.5))
        thr, brk = thr0, brk0
        if v > v_ref + 0.2:
            thr = 0.0
            brk = max(brk0, min(1.0, 0.1 + 0.35 * (v - v_ref) + min(a_req, A_C) / A_BRAKE_FULL))
            phase = "brake"
        elif v > v_ref:
            thr, phase = 0.0, "coast"
        else:
            thr = min(thr0, max(0.0, 0.5 * (v_ref - v)))
            phase = "cap" if thr < thr0 else "track"
        if brk > 0.0:
            thr = 0.0
        out.throttle, out.brake = float(thr), float(brk)
        rec = dict(adapter="reactive_caution", constraint="SLOW", caution=True, v=round(v, 3),
                   d_front=round(d_front, 3), past_boundary=d_front <= 0.0, v_ref=round(v_ref, 3), a_req=round(a_req, 3), phase=phase,
                   orig_throttle=round(thr0, 3), orig_brake=round(brk0, 3), orig_steer=round(st0, 4),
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
    a = CautionReactiveAdapter()
    a.caution = True
    o, r = a.apply(C(), "SLOW", 6.4, 20.0, 1.0, cp)          # far: envelope above current speed -> pass/track
    assert r["phase"] in ("track", "cap") and o.brake == 0.0, r
    o, r = a.apply(C(), "SLOW", 6.4, 4.0, 2.0, cp)           # near the decision point: must brake
    assert r["phase"] == "brake" and o.brake > 0 and o.throttle == 0.0, r
    o, r = a.apply(C(), "SLOW", 1.4, 3.0, 3.0, cp)           # creeping below V_CREEP: throttle capped, no brake
    assert o.brake == 0.0 and o.throttle <= 0.6, r
    o, r = a.apply(C(), "SLOW", 3.0, -2.0, 3.5, cp)          # past the boundary, unresolved: keep creeping
    assert r["adapter"] == "reactive_caution" and o.brake > 0, r
    a.caution = False
    o, r = a.apply(C(), "SLOW", 6.4, 4.0, 4.0, cp)           # frozen SLOW when not a precaution
    assert r["adapter"] == "reactive", r
    print("caution self-check ok")
