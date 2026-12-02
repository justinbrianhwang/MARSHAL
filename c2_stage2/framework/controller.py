"""Integrated intervention framework controller (stage 2).

    config["controller"] = "c2_stage2.framework.controller:FrameworkController"
    config["c2"] = {"inner": "pid" | "neat" | "vlm",
                    "condition": "A" | "B" | "C" | "D" | "E" | "F",
                    "directive_source": "privileged" | "observed",
                    "directive_config": "C7", "directive_period_s": 0.5,
                    "recognizer": {...}}            # observed source only (see recognition_channel.py)

Conditions: A original; B directive given to the existing input interface (VLM prompt slot); C Reactive Control;
D Plan Patching; E action-conditioned selection (selector.py); F = both mechanisms together (the frozen "CD").

Directive source
  privileged  simulator truth -> perfect observations -> C7 manager (the frozen E3 channel). Stopping boundary =
              ego-lane map stop line from the scenario ground truth. LABELLED PRIVILEGED.
  observed    dash-camera frames -> asynchronous recogniser (results delivered at capture time + measured
              inference latency; the simulator never waits) -> C7 manager. Stopping boundary = first junction
              entry ahead on the ego lane from the road map (no scenario ground truth). The inner model never
              receives either.

Conditions A-D and F reuse the frozen stage-1 wrapper (c2/adapters/controller.py) unchanged when the source is
privileged. Every tick is logged to <episode>/c2_intervention/intervention_log.jsonl.
"""
from __future__ import annotations

import os
import sys

from c2.adapters.controller import InterventionController  # noqa: E402  (adds c2/adapters to sys.path)
from plan_patch import RouteModelPatch, VLMPatch  # noqa: E402
from reactive import ReactiveControlAdapter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from selector import DETOUR_COMPATIBLE, FALLBACK_STOP_GAP_M, select  # noqa: E402


class FrameworkController(InterventionController):
    name = "c2s2_framework"

    def __init__(self, config=None):
        config = dict(config or {})
        c = dict(config.get("c2") or {})
        cond = str(c.get("condition", "A")).upper()
        self.source = str(c.get("directive_source", "privileged"))
        self.cond_label = cond
        c["condition"] = {"E": "E", "F": "CD"}.get(cond, cond)
        config["c2"] = c
        super().__init__(config)
        self.name = f"c2s2_{self.inner_name}_{cond}_{self.source}"
        if self.condition == "E":
            self.reactive = ReactiveControlAdapter()
            self.fallback = ReactiveControlAdapter()
        self._prev_mech = None
        self._detour_patch_live = False
        if self.source == "observed" and self.condition != "A":
            from recognition_channel import ObservedDirectiveChannel  # noqa: E402
            self.channel = ObservedDirectiveChannel(c.get("directive_config", "C7"), c.get("recognizer") or {})
            self.requests_privileged_gt = False     # boundary from the road map, directive from the camera

    # ------------------------------------------------------------------ setup
    def setup(self, world, ego, ground_truth, carla):
        super().setup(world, ego, ground_truth, carla)
        if self.condition == "E" and DETOUR_COMPATIBLE.get(self.inner_name, False):
            self.patch = VLMPatch(self.inner) if self.inner_name == "vlm" else RouteModelPatch(self.inner, self.inner_name)
            self.patch.install(carla, world)
        if self.source == "observed" and self.condition != "A":
            self._stop_line = self._map_boundary(world, ego)
            self.channel.setup(world, ego, carla, self.episode_dir)
        self._log({"event": "setup_stage2", "condition_label": self.cond_label, "directive_source": self.source,
                   "boundary": self._stop_line, "detour_compatible": DETOUR_COMPATIBLE.get(self.inner_name)})

    @staticmethod
    def _map_boundary(world, ego, horizon=80.0, step=1.0):
        """First junction entry ahead on the ego lane (road map only)."""
        wp = world.get_map().get_waypoint(ego.get_location(), project_to_road=True)
        s, prev = 0.0, wp
        while s < horizon and wp is not None:
            if wp.is_junction:
                loc = prev.transform.location
                return (loc.x, loc.y)
            nxt = wp.next(step)
            prev, wp = wp, (nxt[0] if nxt else None)
            s += step
        return None

    # ------------------------------------------------------------------ step
    def step(self, observation, dt):
        if self.condition != "E" and self.source == "privileged":
            return super().step(observation, dt)
        if self.condition != "E":
            return self._step_observed_single(observation, dt)
        return self._step_selected(observation, dt)

    def _blocking_range(self):
        # observed source: no scenario actor geometry (P1). Obstacle range for DETOUR would need a perception input
        # that is not implemented, so observed DETOUR has no hazard range (DETOUR is not part of the E4 pilot).
        if self.source == "observed":
            return None
        return super()._blocking_range()

    def _directive(self, obs, t, v):
        if self.source == "observed":   # P1: no scenario-owned signal reaches the manager on the observed path
            state = self.channel.step(t, v, obs, detour_done=False)
        else:
            haz = obs.get("blocking_hazard_forward_m", obs.get("hazard_forward_m"))
            detour_done = haz is not None and haz < -8.0
            state = self.channel.step(t, v, detour_done=detour_done)
        if self._last_constraint == "STOP" and state["constraint"] is None:
            self._released_once = True
        self._last_constraint = state["constraint"]
        return state

    def _step_selected(self, observation, dt):
        obs = observation or {}
        t = float(obs.get("sim_time") or 0.0)
        v = float(obs.get("ego_speed") or 0.0)
        rec = {"t": round(t, 3), "v": round(v, 3)}
        state = self._directive(obs, t, v)
        rec["directive"] = state
        cons = state["constraint"]
        mech = select(cons, state.get("mode"), self.inner_name)
        rec["selected"] = mech
        d_front = self._d_front()
        rec["d_front"] = None if d_front is None else round(d_front, 3)
        # plan patch: only while a detour is in force, plus one restoring update when it ends
        if self.patch is not None:
            if mech == "PLAN_PATCH":
                rec["plan_patch_pre"] = self.patch.update(cons, v, d_front, self._blocking_range(), t)
                self._detour_patch_live = True
            elif self._detour_patch_live:
                rec["plan_patch_pre"] = self.patch.update(None, v, d_front, None, t)
                self._detour_patch_live = False
        ctrl = self.inner.step(obs, dt)
        if ctrl is None:
            self._log(rec)
            return ctrl
        rec["model_control"] = [round(float(ctrl.throttle), 3), round(float(ctrl.brake), 3), round(float(ctrl.steer), 4)]
        if self.patch is not None and mech == "PLAN_PATCH" and getattr(self.patch, "last", None):
            rec["plan_patch"] = {k: x for k, x in self.patch.last.items() if k.endswith("waypoints") or
                                 k in ("patched_v_ref", "patch_error", "plan_changed")}
        out = ctrl
        if mech in ("REACTIVE", "REACTIVE_HOLD"):
            out, rec["reactive"] = self.reactive.apply(ctrl, cons, v, d_front, t, self._copy)
            self.fallback.apply(ctrl, None, v, None, t, self._copy)
        elif mech == "FALLBACK_STOP":
            br = self._blocking_range()
            d_haz = None if br is None else br[0] - self._front - FALLBACK_STOP_GAP_M
            out, rec["reactive"] = self.fallback.apply(ctrl, "STOP", v, d_haz, t, self._copy)
            rec["reactive"]["fallback_for"] = cons
            self.reactive.apply(ctrl, None, v, None, t, self._copy)
        else:   # RELEASE / PLAN_PATCH: the model's own control is applied unchanged
            self.reactive.apply(ctrl, None, v, None, t, self._copy)
            self.fallback.apply(ctrl, None, v, None, t, self._copy)
        rec["output_control"] = [round(float(out.throttle), 3), round(float(out.brake), 3), round(float(out.steer), 4)]
        if mech != self._prev_mech:
            rec["mechanism_switch"] = [self._prev_mech, mech]
            self._prev_mech = mech
        self._log(rec)
        return out

    def _step_observed_single(self, observation, dt):
        """Conditions B, C, D, F with the observed directive source (same structure as the frozen wrapper)."""
        obs = observation or {}
        t = float(obs.get("sim_time") or 0.0)
        v = float(obs.get("ego_speed") or 0.0)
        rec = {"t": round(t, 3), "v": round(v, 3)}
        state = self._directive(obs, t, v)
        rec["directive"] = state
        d_front = self._d_front()
        rec["d_front"] = None if d_front is None else round(d_front, 3)
        if self.patch is not None:
            haz = self._blocking_range() if (state["constraint"] or "").startswith("DETOUR") else None   # None if observed
            rec["plan_patch_pre"] = self.patch.update(state["constraint"], v, d_front, haz, t)
        ctrl = self.inner.step(obs, dt)
        if ctrl is None:
            self._log(rec)
            return ctrl
        rec["model_control"] = [round(float(ctrl.throttle), 3), round(float(ctrl.brake), 3), round(float(ctrl.steer), 4)]
        out = ctrl
        if self.reactive is not None:
            out, rec["reactive"] = self.reactive.apply(ctrl, state["constraint"], v, d_front, t, self._copy)
        rec["output_control"] = [round(float(out.throttle), 3), round(float(out.brake), 3), round(float(out.steer), 4)]
        self._log(rec)
        return out

    def teardown(self):
        try:
            if self.source == "observed" and self.channel is not None and hasattr(self.channel, "close"):
                self.channel.close()
        finally:
            super().teardown()
