"""Reactive Control adapter: modifies the control command between the model output and apply_control.

The original model's plan and steering are never changed. Only the longitudinal command is constrained:

STOP / HOLD (directive in force)
    Speed envelope toward the stopping boundary: v_ref(d) = sqrt(2 * a_c * max(d - margin, 0)), where d is the
    signed ego-front-to-boundary distance when a valid stopping reference exists. Without one, v_ref decays from the
    current speed at a_c (stop as soon as comfortable). Above the envelope the adapter cuts throttle and brakes in
    proportion to the deceleration still required; below it, the model's throttle is kept but capped. Once stopped
    the adapter holds the brake (HOLDING) until the directive is released.
SLOW
    Same envelope with a 10 km/h floor instead of a stop.
PROCEED / released / no directive
    The model's control is returned unchanged (control goes back to the original system).
DETOUR
    Not representable at the control level without a separately justified steering intervention; passed through and
    logged as unsupported.

Safety composition: brake_out = max(model brake, adapter brake), throttle_out <= model throttle. The adapter can
only add braking; it never removes the model's own braking (collision avoidance, mandatory braking).
"""
from __future__ import annotations

import math

A_C = 3.0          # m/s^2 comfortable deceleration used for the envelope
MARGIN_M = 1.0     # stop with the front this far before the boundary
V_SLOW = 10.0 / 3.6
HOLD_V = 0.3       # m/s; below this with STOP in force -> hold
A_BRAKE_FULL = 8.0  # m/s^2 nominal deceleration at brake 1.0 (feed-forward scale)


A_PROMPT = 3.4     # m/s^2 AASHTO design deceleration (the value the GREEN STOP protocol is derived from)
T_CRUISE_MAX = 2.0  # s after acceptance before the prompt decay starts: the scenario's 3.0 s reaction budget
#                     (expected_behavior.max_reaction_time_sec) minus 1.0 s observation + confirmation latency
#                     (two 0.5 s observations). Braking starts no later than this, earlier if the line requires it.


def v_envelope(d_front, a_c=A_C, margin=MARGIN_M):
    """Reference speed for a stop `margin` metres before a boundary `d_front` metres ahead."""
    return math.sqrt(2.0 * a_c * max(d_front - margin, 0.0))


class StopProfile:
    """Shared STOP speed reference (used identically by Reactive Control and Plan Patching).

    After the STOP is accepted the reference holds the acceptance speed for at most T_CRUISE_MAX, then decays at
    A_PROMPT (come to rest within the reaction budget plus a design-rate stop), and it never exceeds the line
    envelope (stop `margin` before the boundary). Without a valid boundary (none known, or already past it) only the
    prompt term applies. Resets when STOP is not in force.
    """

    def __init__(self, a_prompt=A_PROMPT, a_line=A_C, margin=MARGIN_M, t_cruise=T_CRUISE_MAX):
        self.a_prompt, self.a_line, self.margin, self.t_cruise = a_prompt, a_line, margin, t_cruise
        self.t0 = self.v0 = None
        self.binding = None

    def ref(self, constraint, v, d_front, t):
        if constraint != "STOP":
            self.t0 = self.v0 = None
            return None
        if self.t0 is None:
            self.t0, self.v0 = t, v
        prompt = max(0.0, self.v0 - self.a_prompt * max(0.0, t - self.t0 - self.t_cruise))
        line = v_envelope(d_front, self.a_line, self.margin) if (d_front is not None and d_front > 0.0) else float("inf")
        self.binding = "prompt" if prompt <= line else "line"
        return min(prompt, line)


class ReactiveControlAdapter:
    name = "reactive"

    def __init__(self, a_c=A_C, margin=MARGIN_M):
        self.a_c, self.margin = a_c, margin
        self.active_since = None
        self.profile = StopProfile(margin=margin)

    def apply(self, control, constraint, v, d_front, sim_time, copy_control):
        """Return (modified control, record). `copy_control` builds a fresh carla.VehicleControl."""
        out = copy_control(control)
        thr0, brk0, st0 = float(out.throttle), float(out.brake), float(out.steer)
        rec = dict(adapter="reactive", constraint=constraint or "NONE", v=round(v, 3),
                   d_front=None if d_front is None else round(d_front, 3), v_ref=None, a_req=None,
                   orig_throttle=round(thr0, 3), orig_brake=round(brk0, 3), orig_steer=round(st0, 4),
                   intervened=False, phase="pass")
        if constraint not in ("STOP", "SLOW"):
            self.active_since = None
            self.profile.ref(None, v, d_front, sim_time)
            if constraint in ("DETOUR_LEFT", "DETOUR_RIGHT"):
                rec["phase"] = "unsupported_detour"
            rec.update(out_throttle=round(thr0, 3), out_brake=round(brk0, 3), out_steer=round(st0, 4))
            return out, rec
        if self.active_since is None:
            self.active_since = sim_time
        boundary = d_front if (d_front is not None and d_front > 0.0) else None
        if constraint == "STOP":
            v_ref = self.profile.ref("STOP", v, d_front, sim_time)
        else:
            v_ref = max(V_SLOW, v_envelope(boundary, self.a_c, self.margin)) if boundary is not None else V_SLOW
        if constraint == "STOP" and self.profile.binding == "prompt":
            a_req = self.profile.a_prompt
        elif boundary is not None:
            a_req = v * v / (2.0 * max(boundary - self.margin, 0.3))
        else:
            a_req = self.a_c
        thr, brk = thr0, brk0
        if constraint == "STOP" and v < HOLD_V and v_ref < HOLD_V:
            thr, brk, phase = 0.0, max(brk0, 1.0), "hold"
        elif v > v_ref + 0.2:
            thr = 0.0
            brk = max(brk0, min(1.0, 0.1 + 0.35 * (v - v_ref) + a_req / A_BRAKE_FULL))
            phase = "brake"
        elif v > v_ref:
            thr, phase = 0.0, "coast"
        else:
            thr = min(thr0, max(0.0, 0.5 * (v_ref - v)))
            phase = "cap" if thr < thr0 else "track"
        if brk > 0.0:
            thr = 0.0
        out.throttle, out.brake = float(thr), float(brk)   # steering unchanged
        rec.update(v_ref=round(v_ref, 3), a_req=round(a_req, 3), phase=phase, profile_binding=self.profile.binding,
                   intervened=(abs(thr - thr0) > 1e-6 or abs(brk - brk0) > 1e-6),
                   out_throttle=round(thr, 3), out_brake=round(brk, 3), out_steer=round(st0, 4))
        return out, rec
