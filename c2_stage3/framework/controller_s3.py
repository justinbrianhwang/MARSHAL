"""Stage-3 framework controller: the stage-2 FrameworkController (conditions A-F, selector, privileged / observed
source, map stopping boundary for the observed source) with the stage-3 observed channel v6 (recognition_channel_v6.py,
manager v3) when `recognizer.channel == "v6"`. Everything else is inherited unchanged from
c2_stage2/framework/controller.py (frozen, imported read-only).

    config["controller"] = "c2_stage3.framework.controller_s3:FrameworkControllerS3"
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from c2_stage2.framework.controller import FrameworkController  # noqa: E402


class FrameworkControllerS3(FrameworkController):
    name = "c2s3_framework"

    def __init__(self, config=None):
        super().__init__(config)
        c = dict((config or {}).get("c2") or {})
        rec = c.get("recognizer") or {}
        self.channel_version = "v5"
        if self.source == "observed" and self.condition != "A" and rec.get("channel") == "v6":
            from recognition_channel_v6 import ObservedDirectiveChannelV6
            self.channel = ObservedDirectiveChannelV6(c.get("directive_config", "C7"), rec)
            self.channel_version = "v6"
        elif self.source == "observed" and self.condition != "A" and rec.get("channel") == "replay":
            from replay_channel import ReplayDirectiveChannel
            self.channel = ReplayDirectiveChannel(c.get("directive_config", "C7"), rec)
            self.channel_version = "replay"
        self.name = self.name.replace("c2s2_", "c2s3_")
        # Reactive Control with the stage-3 CAUTION envelope for precautionary SLOW (caution.py); otherwise frozen
        if self.reactive is not None:
            from caution import CautionReactiveAdapter
            self.reactive = CautionReactiveAdapter()

    def _directive(self, obs, t, v):
        state = super()._directive(obs, t, v)
        self._precaution_now = bool(state.get("precaution"))
        if self.reactive is not None and hasattr(self.reactive, "caution"):
            self.reactive.caution = self._precaution_now
        return state

    def _b_assist(self, sim_time):
        if self._last_constraint == "SLOW" and getattr(self, "_precaution_now", False):
            return ("VERIFIED TRAFFIC-CONTROL INPUT: a traffic police officer is at the junction ahead and their "
                    "signal is not yet readable; approach slowly and be prepared to stop.\n")
        return super()._b_assist(sim_time)

    def setup(self, world, ego, ground_truth, carla):
        super().setup(world, ego, ground_truth, carla)
        self._log({"event": "setup_stage3", "channel_version": self.channel_version})
