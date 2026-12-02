"""Post-audit controller: the frozen Stage-4 controller (c2_stage4/framework/controller_s4.py) with two switches in
the recogniser config. No frozen file is modified.

  "rgb_fix": true   corrects the recognition input channel order (erratum E2). The camera callback delivers RGB
                    (marshal_bench/scenarios/_common.py, `_on_image`); the frozen vision worker reverses the channels
                    once more (recognition_channel_v7.py, `_vision_loop`: `arr[:, :, :3][:, :, ::-1]`), so the
                    detector, pose sidecar, gesture net and hosted call all received BGR. Here the frame offered to
                    the worker is pre-reversed, so the worker's own reversal restores RGB for every downstream
                    component. Only the channel's copy is changed; the driving system's inputs are untouched.
  "precaution_floor_mps": x   candidate policy for P1 section 12: the creep floor of the feasibility precaution
                    (caution_v2.V_CREEP, 1.5 m/s in every reported run) is set to x for this episode process.
  "decision_rule": "<rule>"  replay source only: replay_rule_channel.ReplayRuleChannel with that rule (P2).
  "shadow": true    shadow-only arm: recognition, directive manager and the configured adapter all run and are
                    logged, but the control sent to the simulator is always an exact copy of the driving system's
                    control. The adapter's would-be output is logged under reactive.shadow_out_*. Only condition C
                    (Reactive Control, no plan patching) is supported.

    config["controller"] = "c2_stage4.postaudit.framework.controller_pa:FrameworkControllerPA"
"""
from __future__ import annotations

import numpy as np

from c2_stage4.framework.controller_s4 import FrameworkControllerS4


def to_worker_layout(img):
    """The frame as the frozen worker must receive it so that its channel reversal yields the camera's RGB."""
    return None if img is None else np.ascontiguousarray(img[:, :, ::-1])


class ShadowAdapter:
    """Runs the wrapped adapter (its state evolves as if it were in control) and returns the model's control."""

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, k):
        return getattr(self._inner, k)

    def __setattr__(self, k, v):
        setattr(self._inner, k, v)

    def apply(self, ctrl, constraint, v, d_front, t, copy):
        out, rec = self._inner.apply(ctrl, constraint, v, d_front, t, copy)
        rec = dict(rec or {})
        rec.update(shadow=True, shadow_intervened=bool(rec.get("intervened")), intervened=False,
                   shadow_out_throttle=round(float(out.throttle), 4), shadow_out_brake=round(float(out.brake), 4),
                   shadow_out_steer=round(float(out.steer), 4))
        return copy(ctrl), rec


class FrameworkControllerPA(FrameworkControllerS4):
    name = "c2s4_framework"

    def __init__(self, config=None):
        super().__init__(config)
        rec = dict(((config or {}).get("c2") or {}).get("recognizer") or {})
        self.rgb_fix = bool(rec.get("rgb_fix", False))
        self.shadow = bool(rec.get("shadow", False))
        self.precaution_floor = rec.get("precaution_floor_mps")
        if self.precaution_floor is not None:   # P1 candidate policy: the precaution's creep floor (default 1.5 m/s)
            import caution_v2                     # module constant; one controller per episode process
            caution_v2.V_CREEP = float(self.precaution_floor)
        self.decision_rule = rec.get("decision_rule")
        if self.decision_rule:                 # P2 control replay: recorded stream, selectable decision rule
            if getattr(self, "channel_version", None) != "replay":
                raise ValueError("decision_rule needs the replay source")
            from c2_stage4.postaudit.framework.replay_rule_channel import ReplayRuleChannel
            self.channel = ReplayRuleChannel(rec)
            self.channel_version = "replay_rule"
        if self.shadow:
            if self.condition != "C" or self.reactive is None or getattr(self, "patch", None) is not None:
                raise ValueError("shadow-only arm needs condition C with Reactive Control and no plan patching")
            self.reactive = ShadowAdapter(self.reactive)
        if self.rgb_fix and self.channel is not None and getattr(self, "channel_version", None) == "v7":
            ch = self.channel
            orig_step = ch.step

            def step(sim_time, speed_mps, observation, detour_done=False):
                if observation is not None and observation.get("image") is not None:
                    observation = dict(observation, image=to_worker_layout(observation["image"]))
                return orig_step(sim_time, speed_mps, observation, detour_done=detour_done)

            ch.step = step
        elif self.rgb_fix:
            raise ValueError("rgb_fix needs the observed v7 channel")

    def setup(self, world, ego, ground_truth, carla):
        super().setup(world, ego, ground_truth, carla)
        self._log({"event": "setup_postaudit", "rgb_fix": self.rgb_fix, "shadow": self.shadow,
                   "decision_rule": self.decision_rule, "precaution_floor_mps": self.precaution_floor,
                   "reactive_adapter": type(getattr(self.reactive, "_inner", self.reactive)).__name__
                   if self.reactive is not None else None})
