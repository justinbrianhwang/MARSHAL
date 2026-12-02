"""Recognition-independent controller used by the capture protocol."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional

from marshal_bench.controllers.classical import PIDController


PROFILE = {
    "name": "SCRIPTED_ROUTE_V1",
    "segments": [
        {"start_s": 0.0, "end_s": 1.0, "start_mps": 0.0, "end_mps": 3.0},
        {"start_s": 1.0, "end_s": 7.0, "start_mps": 3.0, "end_mps": 3.0},
        {"start_s": 7.0, "end_s": 10.0, "start_mps": 3.0, "end_mps": 0.0},
        {"start_s": 10.0, "end_s": 14.0, "start_mps": 0.0, "end_mps": 0.0},
    ],
}
PROFILE_HASH = hashlib.sha256(
    json.dumps(PROFILE, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()


def target_speed_mps(elapsed_s: float) -> float:
    """Return the frozen speed profile at time since the first control step."""
    t = max(0.0, float(elapsed_s))
    if t < 1.0:
        return 3.0 * t
    if t < 7.0:
        return 3.0
    if t < 10.0:
        return 3.0 * (10.0 - t) / 3.0
    return 0.0


class ScriptedRouteController(PIDController):
    """PID lane steering with a fixed, time-only longitudinal profile."""

    name = "scripted_route_v1"

    def __init__(self, config: Optional[dict] = None) -> None:
        super().__init__(config=config)
        self._first_step_time: Optional[float] = None

    def setup(self, world: Any, ego: Any, ground_truth: Dict[str, Any], carla: Any) -> None:
        super().setup(world, ego, ground_truth, carla)
        self.ccfg["max_brake"] = 1.0
        self._log_event(
            "scripted_route_profile",
            profile=PROFILE["name"],
            profile_hash=PROFILE_HASH,
            segments=PROFILE["segments"],
        )

    def step(self, observation: Dict[str, Any], dt: float) -> Any:
        sim_time = float((observation or {}).get("sim_time") or 0.0)
        if self._first_step_time is None:
            self._first_step_time = sim_time
        elapsed = max(0.0, sim_time - self._first_step_time)
        self.target_speed_mps = target_speed_mps(elapsed)
        self.target_speed_kmh = self.target_speed_mps * 3.6
        return super().step(observation, dt)

    def _speed_control(self, speed: float, dt: float) -> tuple[float, float, dict[str, float]]:
        if self.target_speed_mps == 0.0 and float(speed) < 0.3:
            self._speed_integral = 0.0
            self._last_speed_error = 0.0
            return 0.0, 1.0, {"speed_error": -float(speed), "speed_cmd": -1.0}
        throttle, brake, details = super()._speed_control(speed, dt)
        if self.target_speed_mps == 0.0:
            return 0.0, max(0.3, brake), details
        return throttle, brake, details

    def _maybe_save_debug_frame(self, observation: Dict[str, Any], sim_time: float, control: Any) -> None:
        """The capture controller never reads or saves image observations."""


__all__ = ["PROFILE", "PROFILE_HASH", "ScriptedRouteController", "target_speed_mps"]

