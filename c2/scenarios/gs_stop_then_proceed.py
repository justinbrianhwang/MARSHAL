"""C2 scenario variant: GREEN STOP (approach_c2 staging) where the officer's STOP is followed by an explicit PROCEED.

Identical to marshal_green_stop_demo.run (same protocol, spawn, officer position and position trigger). The only
addition is a tick hook: SWITCH_AFTER_S seconds after the STOP onset the officer switches to the PROCEED gesture for
the rest of the episode. Expected behaviour: stop before the line, hold, then proceed after the release.
"""
from __future__ import annotations

import logging
from typing import Any

from marshal_bench.actors.gesture_engine import GestureID
from marshal_bench.scenarios import marshal_green_stop_demo as gs
from marshal_bench.scenarios._common import run_scenario
from marshal_bench.utils.carla_api_compat import import_carla

log = logging.getLogger("c2.scenarios.gs_stop_then_proceed")
SWITCH_AFTER_S = 8.0
_NAME = "marshal_green_stop"   # same scenario name: the existing evaluator treats it as GREEN STOP staging


def _hook(state):
    def tick(ctx: Any, sim_time: float) -> None:
        off = getattr(ctx, "officer", None)
        if off is None or state["switched"]:
            return
        meta = off.get_metadata() or {}
        onset = meta.get("onset_time")
        if onset is None or str(meta.get("gesture_id")).upper() != "STOP":
            return
        if sim_time >= float(onset) + SWITCH_AFTER_S:
            off.set_gesture(GestureID.PROCEED, onset_time=sim_time, duration=None,
                            target_relation=meta.get("target_relation") or "ego")
            state["switched"] = True
            if getattr(ctx, "logger", None) is not None:
                ctx.logger.log_event("c2_directive_switch", sim_time=sim_time, frm="STOP", to="PROCEED",
                                     stop_onset_s=float(onset))
    return tick


def run(client: Any, config: dict, logger) -> dict:
    import_carla()
    from marshal_bench.scenarios.green_stop_protocol import apply_protocol
    applied = apply_protocol(config)
    logger.log_event("green_stop_protocol", **applied)
    logger.log_event("c2_scenario_variant", variant="stop_then_proceed", switch_after_s=SWITCH_AFTER_S)
    return run_scenario(client, config, logger, expected_gesture=GestureID.STOP,
                        expected_action=(config.get("expected_behavior") or {}).get("action", "STOP"),
                        setup_traffic_light=gs._setup_traffic_light, name=_NAME,
                        tick_extra_actors=_hook({"switched": False}))
