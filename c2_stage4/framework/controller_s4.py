"""Stage-4 framework controller: the frozen Stage-3 controller (c2_stage3/framework/controller_s3.py, conditions A-F,
selector, Reactive Control, Plan Patching, map stopping boundary for the observed source) with

  recognizer.channel == "v7"   the Stage-4 observed channel (recognition_channel_v7.py: v6 + long-range recognition)
  recognizer.policy            "stage3"      (default) Stage-3 CAUTION envelope for precautionary SLOW
                               "none"        precautionary observations are not emitted (recognition only)
                               "feasibility" revised precaution + STOP reference past the boundary (caution_v2.py)

The policy only changes the Reactive Control adapter (selector REACTIVE path and condition C); Plan Patching and the
inner models are the frozen ones. Every tick is logged by the inherited wrapper (intervention_log.jsonl) with the
directive state (incl. `authority_range_m`) and the adapter record.

    config["controller"] = "c2_stage4.framework.controller_s4:FrameworkControllerS4"
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from c2_stage3.framework.controller_s3 import FrameworkControllerS3  # noqa: E402


class FrameworkControllerS4(FrameworkControllerS3):
    name = "c2s4_framework"

    def __init__(self, config=None):
        c = dict((config or {}).get("c2") or {})
        rec = dict(c.get("recognizer") or {})
        self.policy = rec.get("policy", "stage3")
        if rec.get("channel") == "v7" and self.policy == "none":
            rec["far_mode"] = "none"          # v6 far path: no presence precaution
            rec["emit_net_precaution"] = False
        super().__init__(config)
        if self.source == "observed" and self.condition != "A" and rec.get("channel") == "v7":
            from recognition_channel_v7 import ObservedDirectiveChannelV7
            self.channel = ObservedDirectiveChannelV7(c.get("directive_config", "C7"), rec)
            self.channel_version = "v7"
        if self.reactive is not None and self.policy == "feasibility":
            from caution_v2 import FeasibilityCautionAdapter
            self.reactive = FeasibilityCautionAdapter()
        self.name = self.name.replace("c2s3_", "c2s4_")

    def _directive(self, obs, t, v):
        state = super()._directive(obs, t, v)
        if self.reactive is not None and hasattr(self.reactive, "range_m"):
            self.reactive.range_m = state.get("authority_range_m")
        return state

    def setup(self, world, ego, ground_truth, carla):
        super().setup(world, ego, ground_truth, carla)
        self._log({"event": "setup_stage4", "channel_version": self.channel_version, "policy": self.policy,
                   "reactive_adapter": type(self.reactive).__name__ if self.reactive is not None else None})
