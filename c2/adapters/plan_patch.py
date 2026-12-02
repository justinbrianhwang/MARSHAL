"""Plan Patching adapters: insert behavioural constraints INTO each model's own planning representation, so that the
model's own controller produces the control. Kept separate from Reactive Control (no control command is touched).

Per-model intervention representation (from the model-interface analysis):

  PID   lane-follow controller: plan = (route of map transforms, target speed).
        STOP/SLOW -> target-speed profile with a stopping-point constraint; DETOUR -> route patch (segment shifted
        to the adjacent lane). The route is regenerated every ~25 m, so the route patch is re-applied after every
        regeneration (wrapped `_refresh_route`).
  NEAT  learned waypoint model: plan = 4 future waypoints predicted EVERY tick (0.5 s spacing) + route target point.
        STOP/SLOW -> every newly predicted waypoint set is shortened so its implied speed follows the envelope and no
        waypoint passes the boundary (wrapped `net.plan`, so the constraint persists across re-planning);
        DETOUR -> route patch (as PID), which moves NEAT's route target point into the adjacent lane.
  VLM   VLM decision + BasicAgent local planner: plan = (global waypoint queue, target speed, discrete action).
        STOP/SLOW -> planner target speed (BasicAgent and the controller's own target used by its GO rule) follows
        the envelope; DETOUR -> global plan segment replaced by adjacent-lane waypoints.

Speed envelope (same as Reactive Control, for a like-for-like comparison):
    v_ref(d) = sqrt(2 * a_c * max(d - margin, 0)); without a boundary: decay at a_c from the current speed.
"""
from __future__ import annotations

import math

from reactive import A_C, MARGIN_M, V_SLOW, StopProfile, v_envelope


V_DETOUR = 15.0 / 3.6     # target-speed constraint while a detour is in force


def _target_speed(constraint, v, d_front, base_mps, a_c=A_C, margin=MARGIN_M, prev=None, stop_ref=None):
    """Plan-level target speed. STOP uses `stop_ref`, computed once per tick by the adapter's StopProfile (the same
    profile class as Reactive Control)."""
    if constraint in ("DETOUR_LEFT", "DETOUR_RIGHT"):
        return min(base_mps, V_DETOUR)
    boundary = d_front if (d_front is not None and d_front > 0.0) else None
    if constraint == "STOP":
        return min(base_mps, stop_ref)
    if constraint == "SLOW":
        return min(base_mps, max(V_SLOW, v_envelope(boundary, a_c, margin)) if boundary is not None else V_SLOW)
    return base_mps


class RoutePatch:
    """Lateral shift of a route segment ([s_start, s_end] metres ahead of the ego at activation) into the adjacent
    lane, with linear ramps. Works on lists of (carla.Transform, option) used by PID and NEAT."""

    def __init__(self, carla, world, side="LEFT", ramp_m=10.0):
        self.carla, self.world, self.side, self.ramp_m = carla, world, side, ramp_m
        self.segment = None      # (start_xy, fwd_xy, s0, s1, offset_vec)

    def activate(self, ego_tf, hazard_forward_m, lane_width):
        if self.segment is not None or hazard_forward_m is None:
            return
        f = ego_tf.get_forward_vector()
        r = ego_tf.get_right_vector()
        sgn = -1.0 if self.side == "LEFT" else 1.0
        near, far = hazard_forward_m if isinstance(hazard_forward_m, tuple) else (hazard_forward_m, hazard_forward_m)
        s0 = max(2.0, near - 12.0)          # complete the lane change before the nearest blocking actor
        s1 = far + 8.0
        self.segment = ((ego_tf.location.x, ego_tf.location.y), (f.x, f.y), s0, s1,
                        (sgn * r.x * lane_width, sgn * r.y * lane_width))

    def weight(self, x, y):
        (x0, y0), (fx, fy), s0, s1, _ = self.segment
        s = (x - x0) * fx + (y - y0) * fy
        if s < s0 - self.ramp_m or s > s1 + self.ramp_m:
            return 0.0
        if s < s0:
            return (s - (s0 - self.ramp_m)) / self.ramp_m
        if s > s1:
            return ((s1 + self.ramp_m) - s) / self.ramp_m
        return 1.0

    def apply(self, route):
        if self.segment is None:
            return route, 0
        ox, oy = self.segment[4]
        out, n = [], 0
        for tf, opt in route:
            w = self.weight(tf.location.x, tf.location.y)
            if w > 0.0:
                loc = self.carla.Location(tf.location.x + w * ox, tf.location.y + w * oy, tf.location.z)
                tf = self.carla.Transform(loc, tf.rotation)
                n += 1
            out.append((tf, opt))
        return out, n


class _Base:
    name = "plan_patch"

    def __init__(self):
        self.last = {}

    @staticmethod
    def lane_width(world, ego, side):
        """Width of the adjacent DRIVING lane on `side`, or None when there is none (patch then unsupported)."""
        import carla as _carla
        try:
            wp = world.get_map().get_waypoint(ego.get_location())
            adj = wp.get_left_lane() if side == "LEFT" else wp.get_right_lane()
            if adj is None or adj.lane_type != _carla.LaneType.Driving:
                return None
            return float(adj.lane_width)
        except Exception:  # noqa: BLE001
            return None


class RouteModelPatch(_Base):
    """PID / NEAT: target-speed (PID) or waypoint (NEAT) patch plus a persistent route patch."""

    def __init__(self, inner, kind):
        super().__init__()
        self.inner, self.kind = inner, kind
        self.constraint, self.v, self.d_front = None, 0.0, None
        self.route = None
        self._v_prev = None
        self.base_target = None
        self.route_points_shifted = 0
        self.profile = StopProfile()
        self.stop_ref = None

    def install(self, carla, world):
        inner = self.inner
        self.carla, self.world = carla, world
        orig_refresh = inner._refresh_route

        def refresh(sim_time):
            orig_refresh(sim_time)
            if self.route is not None and self.route.segment is not None:
                inner._route, self.route_points_shifted = self.route.apply(inner._route)
        inner._refresh_route = refresh
        if self.kind == "pid":
            self.base_target = float(inner.target_speed_mps)
        elif self.kind == "neat":
            net = inner.net
            orig_plan = net.plan

            def plan(*args, **kwargs):
                wps, red = orig_plan(*args, **kwargs)
                return self._patch_waypoints(wps), red
            net.plan = plan

    # ----------------------------------------------------------- per tick
    def update(self, constraint, v, d_front, hazard_forward_m, sim_time):
        self.constraint, self.v, self.d_front = constraint, v, d_front
        self.stop_ref = self.profile.ref(constraint, v, d_front, sim_time)
        rec = dict(adapter="plan_patch", model=self.kind, constraint=constraint or "NONE", v=round(v, 3),
                   d_front=None if d_front is None else round(d_front, 3))
        if constraint in ("DETOUR_LEFT", "DETOUR_RIGHT"):
            rec["patched_v_ref"] = round(min(self.base_target or 1e9, V_DETOUR), 3)
            if self.route is None:
                side = "LEFT" if constraint == "DETOUR_LEFT" else "RIGHT"
                self.route = RoutePatch(self.carla, self.world, side)
                width = self.lane_width(self.world, self.inner.ego, side)
                if width is None:
                    rec["route_patch_unsupported"] = "no adjacent driving lane"
                else:
                    self.route.activate(self.inner.ego.get_transform(), hazard_forward_m, width)
                    self.inner._refresh_route(sim_time)      # re-plan now; the wrapper re-applies the shift
            rec["route_patch_points"] = self.route_points_shifted
            rec["route_segment"] = None if self.route.segment is None else [round(x, 2) for x in self.route.segment[2:4]]
        if self.kind == "pid":
            tgt = _target_speed(constraint, v, d_front, self.base_target, stop_ref=self.stop_ref)
            self._v_prev = tgt if constraint == "STOP" else None
            rec.update(orig_target_speed=round(self.base_target, 3), patched_target_speed=round(tgt, 3),
                       plan_changed=bool(abs(tgt - self.base_target) > 1e-6 or self.route_points_shifted > 0))
            self.inner.target_speed_mps = tgt
        self.last = rec
        return rec

    def _patch_waypoints(self, wps):
        """NEAT: wps tensor (1, T, 2) ego frame, x lateral, y forward NEGATIVE. Future points start at seq_len."""
        c = self.constraint
        rec = self.last
        try:
            seq = int(getattr(self.inner.model_config, "seq_len", 1))
            raw = wps[0].detach().cpu().numpy().copy()
            rec["orig_waypoints"] = [[round(float(a), 3), round(float(b), 3)] for a, b in raw[seq:]]
            if c not in ("STOP", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT"):
                rec["patched_waypoints"] = rec["orig_waypoints"]
                rec["plan_changed"] = bool(self.route_points_shifted > 0)
                return wps
            v_ref = _target_speed(c, self.v, self.d_front, 1e9, stop_ref=self.stop_ref)
            self._v_prev = v_ref if c == "STOP" else None
            limit = None
            if c in ("STOP", "SLOW") and self.d_front is not None and self.d_front > 0.0:
                limit = max(self.d_front - MARGIN_M, 0.0)
            out = wps.clone()
            for k in range(seq, raw.shape[0]):
                x, y = float(raw[k, 0]), float(raw[k, 1])
                dist = math.hypot(x, y)
                if dist < 1e-6:
                    continue
                kk = k - seq + 1
                want = min(dist, v_ref * 0.5 * kk)
                if limit is not None:
                    want = min(want, limit)
                s = want / dist
                out[0, k, 0] = x * s
                out[0, k, 1] = y * s
            rec["patched_waypoints"] = [[round(float(a), 3), round(float(b), 3)]
                                        for a, b in out[0].detach().cpu().numpy()[seq:]]
            rec["patched_v_ref"] = round(v_ref, 3)
            rec["plan_changed"] = bool(rec["patched_waypoints"] != rec["orig_waypoints"] or self.route_points_shifted > 0)
            return out
        except Exception as exc:  # noqa: BLE001
            rec["patch_error"] = repr(exc)
            return wps


class VLMPatch(_Base):
    """VLM controller: BasicAgent target speed + the controller's own target (GO rule) + global-plan detour."""

    def __init__(self, inner):
        super().__init__()
        self.inner = inner
        self.base_kmh = None
        self._v_prev = None
        self.detour_done_install = False
        self.profile = StopProfile()

    def install(self, carla, world):
        self.carla, self.world = carla, world
        self.base_kmh = float(self.inner._target_kmh)

    def update(self, constraint, v, d_front, hazard_forward_m, sim_time):
        inner = self.inner
        rec = dict(adapter="plan_patch", model="vlm", constraint=constraint or "NONE", v=round(v, 3),
                   d_front=None if d_front is None else round(d_front, 3),
                   orig_target_kmh=round(self.base_kmh, 2), vlm_action=str(inner._decision.get("action")))
        stop_ref = self.profile.ref(constraint, v, d_front, sim_time)
        tgt = _target_speed(constraint, v, d_front, self.base_kmh / 3.6, stop_ref=stop_ref)
        self._v_prev = tgt if constraint == "STOP" else None
        inner._target_kmh = tgt * 3.6
        try:
            inner._agent.set_target_speed(tgt * 3.6)
        except Exception:  # noqa: BLE001
            pass
        rec["patched_target_kmh"] = round(tgt * 3.6, 2)
        rec["plan_changed"] = bool(abs(tgt * 3.6 - self.base_kmh) > 1e-6 or self.detour_done_install)
        if constraint in ("DETOUR_LEFT", "DETOUR_RIGHT") and not self.detour_done_install:
            rec["global_plan_patch"] = self._detour_plan("LEFT" if constraint == "DETOUR_LEFT" else "RIGHT",
                                                         hazard_forward_m)
            self.detour_done_install = True
        self.last = rec
        return rec

    def _detour_plan(self, side, hazard_forward_m, step=2.0, horizon=160.0):
        """Replace the BasicAgent global plan by one that uses the adjacent lane around the blocking scene."""
        inner = self.inner
        m = inner._map
        wp = m.get_waypoint(inner.ego.get_location(), project_to_road=True)
        near, far = hazard_forward_m if isinstance(hazard_forward_m, tuple) else (hazard_forward_m or 30.0,) * 2
        s0 = max(2.0, near - 12.0)
        s1 = far + 8.0
        plan, s, used = [], 0.0, 0
        while s < horizon and wp is not None:
            w = wp
            if s0 <= s <= s1:
                adj = wp.get_left_lane() if side == "LEFT" else wp.get_right_lane()
                if adj is not None and adj.lane_type == self.carla.LaneType.Driving:
                    w, used = adj, used + 1
            plan.append((w, inner._road_option))
            nxt = wp.next(step)
            wp = nxt[0] if nxt else None
            s += step
        inner._agent.set_global_plan(plan, stop_waypoint_creation=True, clean_queue=True)
        return {"waypoints": len(plan), "adjacent_lane_waypoints": used, "segment_m": [round(s0, 1), round(s1, 1)]}
