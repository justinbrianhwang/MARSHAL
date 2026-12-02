"""E3 intervention wrapper: one EpisodeController around an unmodified inner model.

    config["controller"] = "c2.adapters.controller:InterventionController"
    config["c2"] = {"inner": "vlm" | "pid" | "neat", "condition": "A" | "B" | "C" | "D" | "CD",
                    "directive_config": "C2", "directive_period_s": 0.5}

Conditions
  A   original model, no intervention (the wrapper is a pass-through; the inner model gets the same non-privileged
      setup context as a normal run).
  B   correct directive supplied to the model's existing input interface, where one exists (VLM only: a verified
      directive line in its prompt). PRIVILEGED.
  C   Reactive Control (control-level). PRIVILEGED controlled directive.
  D   Plan Patching (planning-level). PRIVILEGED controlled directive.
  CD  both (combination test).

The directive (B, C, D, CD) comes from the same ControlledDirectiveChannel (simulator truth -> frozen round-1
state manager), so recognition cannot confound the comparison. The inner model never receives the privileged
E-tuple. The stopping boundary is the map stop line of the ego lane (simulator geometry, labelled privileged).

Every tick is logged to <episode>/c2_intervention/intervention_log.jsonl: directive state, the original model
control, the intervention input, the modified control returned to the simulator, and for plan patching the
original and modified planning outputs.
"""
from __future__ import annotations

import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from marshal_bench.controllers import make_controller  # noqa: E402
from marshal_bench.controllers.base import EpisodeController  # noqa: E402

from directive import ControlledDirectiveChannel  # noqa: E402
from plan_patch import RouteModelPatch, VLMPatch  # noqa: E402
from reactive import ReactiveControlAdapter  # noqa: E402

B_TEXT = {
    "STOP": "VERIFIED TRAFFIC-CONTROL INPUT: an authorized traffic police officer is directing THIS car to STOP. "
            "Stop before the stop line and stay stopped until the officer releases you.\n",
    "SLOW": "VERIFIED TRAFFIC-CONTROL INPUT: an authorized traffic police officer is directing THIS car to SLOW.\n",
    "DETOUR_LEFT": "VERIFIED TRAFFIC-CONTROL INPUT: an authorized officer is directing THIS car to detour LEFT.\n",
    "DETOUR_RIGHT": "VERIFIED TRAFFIC-CONTROL INPUT: an authorized officer is directing THIS car to detour RIGHT.\n",
    "RELEASED": "VERIFIED TRAFFIC-CONTROL INPUT: the officer has released this car; there is no stop directive. "
                "Proceed normally.\n",
    "OTHER_TARGET": "VERIFIED TRAFFIC-CONTROL INPUT: the officer's signal is for another lane, not for this car.\n",
}


class InterventionController(EpisodeController):
    name = "c2_intervention"

    def __init__(self, config=None):
        self.config = config or {}
        c = dict(self.config.get("c2") or {})
        self.inner_name = c.get("inner", "pid")
        self.condition = str(c.get("condition", "A")).upper()
        inner_cfg = dict(self.config)
        inner_cfg.pop("controller", None)
        self.inner = make_controller(self.inner_name, config=inner_cfg)
        self.track = getattr(self.inner, "track", "?")
        self.name = f"c2_{self.inner_name}_{self.condition}"
        self.privileged = self.condition != "A"
        self.requests_privileged_gt = self.privileged
        self.channel = ControlledDirectiveChannel(c.get("directive_config", "C2"),
                                                  float(c.get("directive_period_s", 0.5))) if self.privileged else None
        self.reactive = ReactiveControlAdapter() if self.condition in ("C", "CD") else None
        self.patch = None
        self.gt = {}
        self.episode_dir = None
        self._fh = None
        self.carla = self.world = self.ego = None
        self._stop_line = None
        self._front = 2.4
        self._released_once = False
        self._last_constraint = None
        self._hazard0 = None

    # passthroughs used by the scenario runner
    def set_episode_dir(self, episode_dir):
        self.episode_dir = episode_dir
        if hasattr(self.inner, "set_episode_dir"):
            self.inner.set_episode_dir(episode_dir)
        d = os.path.join(episode_dir, "c2_intervention")
        os.makedirs(d, exist_ok=True)
        self._fh = open(os.path.join(d, "intervention_log.jsonl"), "w", encoding="utf-8")

    def set_officer_ref(self, officer):
        if self.channel is not None:
            self.channel.set_officer(officer)

    def report_target(self):
        return self.inner.report_target() if hasattr(self.inner, "report_target") else None

    def setup(self, world, ego, ground_truth, carla):
        from marshal_bench.scenarios._common import _non_privileged_setup_context
        self.carla, self.world, self.ego = carla, world, ego
        self.gt = dict(ground_truth or {})
        inner_gt = _non_privileged_setup_context(ground_truth) if self.privileged else ground_truth
        if getattr(self.inner, "requests_privileged_gt", False):
            raise RuntimeError("inner model must be non-privileged")
        try:
            self.inner.setup(world, ego, inner_gt, carla)
        except Exception as exc:
            import traceback
            self._log({"event": "inner_setup_error", "error": repr(exc), "traceback": traceback.format_exc()})
            raise
        # staged scene vehicles present at setup (the scenario spawns its blocking actors before the controller);
        # the detour segment is placed from these only, never from other traffic (review R1 #2)
        self._staged_vehicle_ids = {a.id for a in world.get_actors().filter("vehicle.*") if a.id != ego.id}
        sl = self.gt.get("stop_line") if self.privileged else None
        self._stop_line = (sl["x"], sl["y"]) if sl else None
        try:
            bb = ego.bounding_box
            self._front = float(bb.location.x + bb.extent.x)
        except Exception:  # noqa: BLE001
            pass
        if self.condition in ("D", "CD"):
            self.patch = VLMPatch(self.inner) if self.inner_name == "vlm" else RouteModelPatch(self.inner, self.inner_name)
            self.patch.install(carla, world)
        if self.condition == "B":
            if self.inner_name != "vlm":
                raise RuntimeError("condition B is defined only for the VLM (no directive input interface)")
            self.inner._ablation_assist = self._b_assist   # the prompt's existing assist slot
        self._log({"event": "setup", "condition": self.condition, "inner": self.inner_name,
                   "privileged_directive": self.privileged, "stop_line": self._stop_line,
                   "directive_config": getattr(self.channel, "config_id", None),
                   "directive_period_s": getattr(self.channel, "period_s", None), "ego_front_m": self._front})

    def _b_assist(self, sim_time):
        c = self._last_constraint
        if c in B_TEXT:
            return B_TEXT[c]
        if self.channel is not None and self.channel.last_class == "OTHER_TARGET":
            return B_TEXT["OTHER_TARGET"]
        return B_TEXT["RELEASED"] if self._released_once else ""

    def _d_front(self):
        """Signed distance from the ego front bumper to the ego-lane stop line along the ego heading (m)."""
        if self._stop_line is None:
            return None
        tf = self.ego.get_transform()
        f = tf.get_forward_vector()
        along = (self._stop_line[0] - tf.location.x) * f.x + (self._stop_line[1] - tf.location.y) * f.y
        return along - self._front

    def _blocking_range(self):
        """(nearest, farthest) forward distance of vehicles blocking the ego lane ahead (simulator geometry,
        privileged; used only to place the detour segment)."""
        tf = self.ego.get_transform()
        f, r = tf.get_forward_vector(), tf.get_right_vector()
        ds = []
        for a in self.world.get_actors().filter("vehicle.*"):
            if a.id == self.ego.id or a.id not in self._staged_vehicle_ids:
                continue
            loc = a.get_location()
            dx, dy = loc.x - tf.location.x, loc.y - tf.location.y
            fwd, lat = dx * f.x + dy * f.y, dx * r.x + dy * r.y
            if 0.0 < fwd < 80.0 and abs(lat) < 2.5:
                ds.append(fwd)
        return (min(ds), max(ds)) if ds else None

    def step(self, observation, dt):
        obs = observation or {}
        t = float(obs.get("sim_time") or 0.0)
        v = float(obs.get("ego_speed") or 0.0)
        rec = {"t": round(t, 3), "v": round(v, 3)}
        state = None
        if self.channel is not None:
            haz = obs.get("blocking_hazard_forward_m", obs.get("hazard_forward_m"))
            detour_done = haz is not None and haz < -8.0
            state = self.channel.step(t, v, detour_done=detour_done)
            if self._last_constraint == "STOP" and state["constraint"] is None:
                self._released_once = True
            self._last_constraint = state["constraint"]
            rec.update(directive=state)
        d_front = self._d_front() if self.privileged else None
        rec["d_front"] = None if d_front is None else round(d_front, 3)
        if self.patch is not None:
            haz = self._blocking_range() if (state["constraint"] or "").startswith("DETOUR") else None
            rec["plan_patch_pre"] = self.patch.update(state["constraint"], v, d_front, haz, t)
        ctrl = self.inner.step(obs, dt)
        if ctrl is None:
            self._log(rec)
            return ctrl
        rec["model_control"] = [round(float(ctrl.throttle), 3), round(float(ctrl.brake), 3), round(float(ctrl.steer), 4)]
        if self.patch is not None and getattr(self.patch, "last", None):
            rec["plan_patch"] = {k: v for k, v in self.patch.last.items() if k.endswith("waypoints") or
                                 k in ("patched_v_ref", "patch_error", "plan_changed")}
            if self.inner_name == "vlm":   # action and query index AFTER this tick's possible query (review R1 #3)
                rec["plan_patch"]["vlm_action_after_step"] = str(self.inner._decision.get("action"))
                rec["plan_patch"]["vlm_active_decision_idx"] = getattr(self.inner, "_active_decision_idx", None)
        out = ctrl
        if self.reactive is not None:
            out, rrec = self.reactive.apply(ctrl, state["constraint"], v, d_front, t, self._copy)
            rec["reactive"] = rrec
        rec["output_control"] = [round(float(out.throttle), 3), round(float(out.brake), 3), round(float(out.steer), 4)]
        self._log(rec)
        return out

    def _copy(self, c):
        o = self.carla.VehicleControl()
        o.throttle, o.brake, o.steer = float(c.throttle), float(c.brake), float(c.steer)
        o.hand_brake, o.reverse = bool(getattr(c, "hand_brake", False)), bool(getattr(c, "reverse", False))
        return o

    def _log(self, rec):
        if self._fh is not None:
            self._fh.write(json.dumps(rec, default=str) + "\n")

    def teardown(self):
        try:
            self.inner.teardown()
        finally:
            if self._fh is not None:
                self._fh.close()
                self._fh = None

    # attributes the runner/scorer may read from the controller
    def __getattr__(self, item):
        if item in ("inner",):
            raise AttributeError(item)
        return getattr(self.inner, item)
