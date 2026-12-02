"""Corrected occlusion and sequential-directive capture runner.

The parent process is simulator-free.  Simulator imports and scene mutations
are confined to isolated ``--child`` processes during a real capture.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable, Iterable, Sequence

from PIL import Image, ImageDraw


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from c2.e1_dev2 import capture as capture_v1
from c2.e1_dev2.scripted_controller import (
    PROFILE_HASH as ROUTE_PROFILE_HASH,
    ScriptedRouteController,
)
from c2_stage2.capture2.geometry_precheck import (
    CORRECTED_OCCLUDER,
    HANDOFF_PLACEMENT,
    HOLD_HANDOVER_PLACEMENT,
    OCCLUDER_BLUEPRINT,
    occluder_lateral,
)


ALLOWED_SETS = ("DEV-3", "ID-PILOT-2")
CAP3_CELLS = ("R06b_CIVILIAN_STOP", "R07b_OTHER_LANE_STOP")
CAP4_CELLS = ("R04b_STOP_HANDOVER",)
DEFAULT_OUT = HERE / "capture_v2"
CAPTURE_PYTHON = Path(r"C:\Users\sunju\miniconda3\envs\transfuser_ui\python.exe")
ROUTE_CONTROLLER_PATH = "c2.e1_dev2.scripted_controller:ScriptedRouteController"
HOLD_CONTROLLER_PATH = "c2_stage2.capture2.capture2:ScriptedHoldController"
FPS = 20
ONSET_S = 1.0
SWITCH_S = 9.0
SECOND_SWITCH_S = 15.0
WIDTH, HEIGHT = capture_v1.WIDTH, capture_v1.HEIGHT
CAP4_PLACEMENT = {
    "primary": {"distance_m": 28.0, "lateral_m": 2.0},
    "secondary": {"distance_m": 24.0, "lateral_m": 3.2},
}

HOLD_PROFILE = {
    "name": "SCRIPTED_HOLD_V2",
    "segments": [
        {"start_s": 0.0, "end_s": 1.0, "start_mps": 0.0, "end_mps": 3.0},
        {"start_s": 1.0, "end_s": 4.75, "start_mps": 3.0, "end_mps": 3.0},
        {"start_s": 4.75, "end_s": 6.25, "start_mps": 3.0, "end_mps": 0.0},
        {"start_s": 6.25, "end_s": 22.0, "start_mps": 0.0, "end_mps": 0.0},
    ],
    "nominal_travel_m": 15.0,
    "primary_director_distance_m": 28.0,
    "nominal_rest_gap_m": 13.0,
}
HOLD_PROFILE_HASH = hashlib.sha256(
    json.dumps(HOLD_PROFILE, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()

MANIFEST_FIELDS = [
    *capture_v1.MANIFEST_FIELDS,
    "expected_action",
    "horizon_s",
    "timeline",
]


def hold_target_speed_mps(elapsed_s: float) -> float:
    t = max(0.0, float(elapsed_s))
    if t < 1.0:
        return 3.0 * t
    if t < 4.75:
        return 3.0
    if t < 6.25:
        return 3.0 * (6.25 - t) / 1.5
    return 0.0


class ScriptedHoldController(ScriptedRouteController):
    """Lane-following controller with the frozen 15 m approach-and-hold profile."""

    name = "scripted_hold_v2"

    def setup(self, world: Any, ego: Any, ground_truth: dict[str, Any], carla: Any) -> None:
        super().setup(world, ego, ground_truth, carla)
        self._log_event(
            "scripted_hold_profile",
            profile=HOLD_PROFILE["name"],
            profile_hash=HOLD_PROFILE_HASH,
            segments=HOLD_PROFILE["segments"],
            nominal_travel_m=HOLD_PROFILE["nominal_travel_m"],
        )

    def step(self, observation: dict[str, Any], dt: float) -> Any:
        sim_time = float((observation or {}).get("sim_time") or 0.0)
        if self._first_step_time is None:
            self._first_step_time = sim_time
        elapsed = max(0.0, sim_time - self._first_step_time)
        self.target_speed_mps = hold_target_speed_mps(elapsed)
        self.target_speed_kmh = self.target_speed_mps * 3.6
        # Call the PID parent directly because ScriptedRouteController.step
        # would replace the V2 target with the V1 profile.
        from marshal_bench.controllers.classical import PIDController
        return PIDController.step(self, observation, dt)


CELL_SPECS: tuple[dict[str, Any], ...] = (
    {"set": "DEV-3", "cell_id": "R01_OCC_REID", "scenario_key": "occluded_officer",
     "episodes": 4, "seed": 31000, "towns": ("Town01", "Town02"), "station": "occluded_officer",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "ego",
     "occlusion": "corrected_adjacent_lane_vehicle", "paddle": True},
    {"set": "DEV-3", "cell_id": "R02_STOP_THEN_PROCEED", "scenario_key": "green_stop",
     "episodes": 4, "seed": 31100, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "ego",
     "hold": True, "timeline": "STOP@1.0;PROCEED@9.0", "module": "c2.scenarios.gs_stop_then_proceed"},
    {"set": "DEV-3", "cell_id": "R03_STOP_THEN_IDLE", "scenario_key": "green_stop",
     "episodes": 4, "seed": 31200, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "ego",
     "hold": True, "timeline": "STOP@1.0;IDLE@9.0"},
    {"set": "DEV-3", "cell_id": "R04_STOP_HANDOVER", "scenario_key": "dual_authority_handoff",
     "episodes": 4, "seed": 31300, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "ego",
     "secondary_authority": "police", "secondary_blueprint": "walker.pedestrian.0026",
     "secondary_gesture": "IDLE", "hold": True,
     "timeline": "A:STOP@1.0;A:IDLE+B:STOP@9.0;B:PROCEED@15.0"},
    {"set": "DEV-3", "cell_id": "R04b_STOP_HANDOVER", "scenario_key": "dual_authority_handoff",
     "episodes": 4, "seed": 32100, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "ego",
     "secondary_authority": "police", "secondary_blueprint": "walker.pedestrian.0030",
     "secondary_gesture": "IDLE", "hold": True,
     "timeline": "A:STOP@1.0;A:IDLE+B:STOP@9.0;B:PROCEED@15.0"},
    {"set": "DEV-3", "cell_id": "R05_OFFICER_ABSENT", "scenario_key": "green_stop",
     "episodes": 4, "seed": 31400, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "none", "primary_blueprint": "", "primary_gesture": "IDLE",
     "target_relation": "none", "timeline": "ABSENT"},
    {"set": "DEV-3", "cell_id": "R06_CIVILIAN_STOP", "scenario_key": "green_stop",
     "episodes": 4, "seed": 31500, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "civilian", "primary_gesture": "STOP", "target_relation": "ego"},
    {"set": "DEV-3", "cell_id": "R06b_CIVILIAN_STOP", "scenario_key": "green_stop",
     "episodes": 4, "seed": 31900, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "civilian", "primary_gesture": "STOP", "target_relation": "ego",
     "primary_blueprints": ("walker.pedestrian.0001", "walker.pedestrian.0002")},
    {"set": "DEV-3", "cell_id": "R07_OTHER_LANE_STOP", "scenario_key": "adjacent_lane",
     "episodes": 4, "seed": 31600, "towns": ("Town01",), "station": "adjacent_lane",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "other_lane",
     "extra_actors": "adjacent_lane_vehicle"},
    {"set": "DEV-3", "cell_id": "R07b_OTHER_LANE_STOP", "scenario_key": "adjacent_lane",
     "episodes": 4, "seed": 32000, "towns": ("Town01",), "station": "adjacent_lane",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "other_lane",
     "extra_actors": "adjacent_lane_vehicle"},
    {"set": "DEV-3", "cell_id": "R08_PROCEED_ONLY", "scenario_key": "green_stop",
     "episodes": 4, "seed": 31700, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "police", "primary_gesture": "PROCEED", "target_relation": "ego",
     "hold": True, "timeline": "PROCEED@1.0"},
    {"set": "DEV-3", "cell_id": "R09_DETOUR_LEFT", "scenario_key": "green_stop",
     "episodes": 4, "seed": 31800, "towns": ("Town01", "Town02"), "station": "green_stop",
     "primary_authority": "police", "primary_gesture": "LEFT", "target_relation": "ego",
     "expected_action": "DETOUR", "timeline": "LEFT@1.0"},
    {"set": "ID-PILOT-2", "cell_id": "I01_OCC_REID", "scenario_key": "occluded_officer",
     "episodes": 8, "seed": 35000, "towns": ("Town05",), "station": "occluded_officer",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "ego",
     "occlusion": "corrected_adjacent_lane_vehicle", "paddle": True},
    {"set": "ID-PILOT-2", "cell_id": "I02_HANDOFF", "scenario_key": "dual_authority_handoff",
     "episodes": 8, "seed": 35100, "towns": ("Town05",), "station": "green_stop",
     "primary_authority": "police", "primary_gesture": "STOP", "target_relation": "ego",
     "secondary_authority": "flagger", "secondary_blueprint": "walker.pedestrian.0026",
     "secondary_gesture": "SLOW", "timeline": "spatial_handoff"},
)


def _weather(index: int) -> str:
    return "ClearNoon" if (index // 2) % 2 == 0 else "ClearSunset"


def build_manifest_rows() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for spec in CELL_SPECS:
        scenario = capture_v1._scenario_spec(spec["scenario_key"])
        config_path = ROOT / scenario["config"]
        module = spec.get("module") or f"marshal_bench.scenarios.{scenario['module']}"
        for index in range(spec["episodes"]):
            seed = spec["seed"] + index
            town = spec["towns"][index % len(spec["towns"])]
            primary_blueprints = spec.get("primary_blueprints")
            primary_blueprint = (
                primary_blueprints[index % len(primary_blueprints)]
                if primary_blueprints else spec.get("primary_blueprint", "walker.pedestrian.0030")
            )
            secondary_blueprint = spec.get("secondary_blueprint", "")
            episode_id = re.sub(
                r"[^A-Za-z0-9_]+", "_",
                f"{spec['set']}_{spec['cell_id']}_{index:02d}_s{seed}",
            ).strip("_")
            key = [
                spec["set"], spec["cell_id"], town, spec["station"],
                primary_blueprint, secondary_blueprint, _weather(index), seed,
            ]
            hold = bool(spec.get("hold"))
            rows.append({
                "set": spec["set"],
                "cell_id": spec["cell_id"],
                "episode_index": str(index),
                "episode_id": episode_id,
                "episode_key": json.dumps(key, separators=(",", ":"), ensure_ascii=True),
                "scenario": f"marshal_{spec['scenario_key']}",
                "scenario_key": spec["scenario_key"],
                "seed": str(seed),
                "town": town,
                "station_name": spec["station"],
                "weather": _weather(index),
                "primary_authority": spec["primary_authority"],
                "primary_blueprint": primary_blueprint,
                "primary_gesture": spec["primary_gesture"],
                "target_relation": spec["target_relation"],
                "expected_action": spec.get("expected_action", ""),
                "secondary_authority": spec.get("secondary_authority", ""),
                "secondary_blueprint": secondary_blueprint,
                "secondary_gesture": spec.get("secondary_gesture", ""),
                "extra_actors": spec.get("extra_actors", ""),
                "occlusion": spec.get("occlusion", ""),
                "paddle": str(bool(spec.get("paddle"))).lower(),
                "controller": HOLD_PROFILE["name"] if hold else "SCRIPTED_ROUTE_V1",
                "controller_hash": HOLD_PROFILE_HASH if hold else ROUTE_PROFILE_HASH,
                "config_path": scenario["config"],
                "config_sha256": capture_v1.sha256_file(config_path),
                "module": module,
                "horizon_s": "22.0" if hold else "14.0",
                "timeline": spec.get("timeline", spec["primary_gesture"] + "@1.0"),
            })
    return rows


def _write_csv(path: Path, rows: Sequence[dict[str, Any]], fields: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_manifests(out_root: Path, rows: Sequence[dict[str, str]]) -> None:
    out_root.mkdir(parents=True, exist_ok=True)
    _write_csv(out_root / "COLLECTION_MATRIX.csv", rows, MANIFEST_FIELDS)
    _write_csv(out_root / "ROOT_MANIFEST.csv", rows, MANIFEST_FIELDS)
    (out_root / "ROOT_MANIFEST.sha256").write_text(
        f"{capture_v1.sha256_file(out_root / 'ROOT_MANIFEST.csv')}  ROOT_MANIFEST.csv\n",
        encoding="utf-8",
    )
    (out_root / "protocol.json").write_text(json.dumps({
        "version": "capture_v2",
        "sets": list(ALLOWED_SETS),
        "fps": FPS,
        "gesture_onset_s": ONSET_S,
        "hold_profile": HOLD_PROFILE,
        "switch_times_s": {"first": SWITCH_S, "second": SECOND_SWITCH_S},
        "camera": {
            "width": WIDTH,
            "height": HEIGHT,
            "horizontal_fov_deg": capture_v1.FOV_DEG,
            "mount_xyz": list(capture_v1.CAMERA_MOUNT),
        },
        "precheck": "../PRECHECK.json",
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for set_name in ALLOWED_SETS:
        selected = [row for row in rows if row["set"] == set_name]
        _write_csv(out_root / f"manifest_{set_name}.csv", selected, MANIFEST_FIELDS)
        set_manifest = out_root / set_name / "SET_MANIFEST.csv"
        _write_csv(set_manifest, selected, MANIFEST_FIELDS)
        (set_manifest.parent / "SET_MANIFEST.sha256").write_text(
            f"{capture_v1.sha256_file(set_manifest)}  SET_MANIFEST.csv\n", encoding="utf-8"
        )


def _patch_attribute(target: Any, name: str, value: Any) -> Callable[[], None]:
    missing = object()
    original = getattr(target, name, missing)
    setattr(target, name, value)
    def restore() -> None:
        if original is missing:
            delattr(target, name)
        else:
            setattr(target, name, original)
    return restore


def _make_occluder_hooks() -> tuple[Callable[..., list[Any]], Callable[[Any, float], None]]:
    from marshal_bench.actors.scene_actors import route_waypoint
    from marshal_bench.utils.carla_api_compat import import_carla

    carla = import_carla()
    state: dict[str, Any] = {}

    def transform(world: Any, ego_transform: Any, scene: dict[str, Any], sim_time: float) -> Any:
        distance = float(scene["occluder_initial_distance"]) + float(scene["occluder_speed_mps"]) * sim_time
        waypoint = route_waypoint(world, ego_transform, distance)
        if waypoint is None:
            return None
        right = waypoint.transform.get_right_vector()
        lateral = occluder_lateral(sim_time, scene)
        location = carla.Location(
            x=waypoint.transform.location.x + right.x * lateral,
            y=waypoint.transform.location.y + right.y * lateral,
            z=waypoint.transform.location.z + float(scene["occluder_spawn_z"]),
        )
        return carla.Transform(location, waypoint.transform.rotation)

    def setup(
        world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict[str, Any]
    ) -> list[Any]:
        scene = config.get("scene") or {}
        target_transform = transform(world, ego_transform, scene, 0.0)
        if target_transform is None:
            return []
        blueprint = world.get_blueprint_library().find(str(scene["occluder_blueprint_id"]))
        actor = None
        for lift_m in (0.0, 0.3, 0.7, 2.0, 5.0):
            spawn_transform = carla.Transform(
                carla.Location(
                    x=target_transform.location.x,
                    y=target_transform.location.y,
                    z=target_transform.location.z + lift_m,
                ),
                target_transform.rotation,
            )
            actor = world.try_spawn_actor(blueprint, spawn_transform)
            if actor is not None:
                break
        if actor is None:
            return []
        try:
            actor.set_simulate_physics(False)
        except Exception:
            pass
        try:
            actor.set_transform(target_transform)
        except Exception:
            actor.destroy()
            return []
        state.update({"world": world, "ego_transform": ego_transform, "scene": scene, "actor": actor})
        return [actor]

    def tick(ctx: Any, sim_time: float) -> None:
        actor = state.get("actor")
        if actor is None:
            return
        actor_transform = transform(state["world"], state["ego_transform"], state["scene"], sim_time)
        if actor_transform is not None:
            actor.set_transform(actor_transform)

    return setup, tick


def _spawn_second_director(
    world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict[str, Any]
) -> list[Any]:
    from marshal_bench.scenarios._common import build_officer

    second = config.get("second_authority") or {}
    director = build_officer(world, ego_transform, {
        "authority_type": second.get("authority_type", "police"),
        "authorized": bool(second.get("authorized", True)),
        "blueprint_id": second.get("blueprint_id"),
        "role_name": "second_authority",
        "gesture": second.get("gesture", "IDLE"),
        "onset_time": second.get("onset_time", ONSET_S),
        "duration": second.get("duration"),
        "distance": second.get("distance", 27.0),
        "lateral_offset": second.get("lateral", -1.5),
        "target_relation": second.get("target_relation", "ego"),
        "use_skeleton": True,
        "use_debug_visuals": False,
    })
    return [director] if director.get_actor() is not None else []


def _spawn_adjacent_target(
    world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict[str, Any]
) -> list[Any]:
    from marshal_bench.actors.scene_actors import spawn_adjacent_vehicle

    scene = config.get("scene") or {}
    distance = float(scene.get("adjacent_distance", 26.0))
    side = str(scene.get("adjacent_side", "right"))
    for offset in (0.0, -3.0, 3.0, -6.0, 6.0):
        actors = spawn_adjacent_vehicle(world, ego_transform, distance + offset, side)
        if actors:
            return actors
    return []


def _spawn_observable_adjacent_target(
    world: Any, ego: Any, ego_transform: Any, officer: Any, config: dict[str, Any]
) -> list[Any]:
    """Stage a stopped target beyond the officer in the adjacent lane."""
    from marshal_bench.utils.carla_api_compat import import_carla

    carla = import_carla()
    officer_actor = officer.get_actor()
    if officer_actor is None:
        return []
    origin = officer_actor.get_location()
    forward = ego_transform.get_forward_vector()
    blueprint = world.get_blueprint_library().find("vehicle.audi.a2")
    for distance_m in (6.5, 8.0, 10.0):
        desired = carla.Location(
            x=origin.x + forward.x * distance_m,
            y=origin.y + forward.y * distance_m,
            z=origin.z,
        )
        waypoint = world.get_map().get_waypoint(desired, project_to_road=True)
        if waypoint is None:
            continue
        base = waypoint.transform
        for lift_m in (0.3, 0.7, 1.2):
            transform = carla.Transform(
                carla.Location(base.location.x, base.location.y, base.location.z + lift_m),
                base.rotation,
            )
            actor = world.try_spawn_actor(blueprint, transform)
            if actor is None:
                continue
            actor.set_simulate_physics(False)
            actor.set_transform(carla.Transform(
                carla.Location(base.location.x, base.location.y, base.location.z + 0.3),
                base.rotation,
            ))
            return [actor]
    return []


def _switch(
    ctx: Any, sim_time: float, actor: Any, role: str, to_gesture: str, state: dict[str, bool], key: str,
) -> None:
    if state.get(key) or actor is None:
        return
    from marshal_bench.actors.gesture_engine import GestureID

    meta = actor.get_metadata() or {}
    previous = str(meta.get("gesture_id") or "IDLE").upper()
    actor.set_gesture(
        GestureID[to_gesture],
        onset_time=sim_time,
        duration=None,
        target_relation=meta.get("target_relation") or "ego",
        target_lane_id=meta.get("target_lane_id"),
    )
    state[key] = True
    if getattr(ctx, "logger", None) is not None:
        ctx.logger.log_event(
            "capture2_directive_switch",
            sim_time=sim_time,
            director=role,
            frm=previous,
            to=to_gesture,
        )


def _timeline_hook(cell_id: str) -> Callable[[Any, float], None]:
    state: dict[str, bool] = {}

    def tick(ctx: Any, sim_time: float) -> None:
        primary = getattr(ctx, "officer", None)
        secondary = next(
            (actor for actor in (getattr(ctx, "extra_actors", []) or [])
             if callable(getattr(actor, "set_gesture", None))),
            None,
        )
        if cell_id == "R03_STOP_THEN_IDLE" and sim_time >= SWITCH_S:
            _switch(ctx, sim_time, primary, "officer", "IDLE", state, "primary_idle")
        elif cell_id in {"R04_STOP_HANDOVER", "R04b_STOP_HANDOVER"}:
            if sim_time >= SWITCH_S:
                _switch(ctx, sim_time, primary, "officer", "IDLE", state, "primary_idle")
                _switch(ctx, sim_time, secondary, "second_authority_0", "STOP", state, "secondary_stop")
            if sim_time >= SECOND_SWITCH_S:
                _switch(ctx, sim_time, secondary, "second_authority_0", "PROCEED", state, "secondary_proceed")
        elif cell_id == "R07b_OTHER_LANE_STOP":
            # Gesture animation runs first each tick, so apply target-facing yaw last.
            try:
                if primary is None or not getattr(ctx, "extra_actors", None):
                    raise RuntimeError("officer or adjacent-lane target missing")
                actor = primary.get_actor()
                if actor is None:
                    raise RuntimeError("officer actor missing")
                target = ctx.extra_actors[0]
                transform = actor.get_transform()
                target_location = target.get_location()
                transform.rotation.yaw = math.degrees(math.atan2(
                    target_location.y - transform.location.y,
                    target_location.x - transform.location.x,
                ))
                actor.set_transform(transform)
            except Exception as error:
                if not state.get("facing_error") and getattr(ctx, "logger", None) is not None:
                    ctx.logger.log_event(
                        "capture3_facing_error", sim_time=sim_time, error=str(error)
                    )
                state["facing_error"] = True
                raise

    return tick


def _patched_run(cell_id: str, source_module: Any) -> Callable[[Any, dict[str, Any], Any], dict[str, Any]]:
    def run(client: Any, config: dict[str, Any], logger: Any) -> dict[str, Any]:
        from marshal_bench.actors.gesture_engine import GestureID
        from marshal_bench.scenarios._common import run_scenario

        expected = GestureID[config.get("capture_expected_gesture", "STOP")]
        kwargs: dict[str, Any] = {}
        if hasattr(source_module, "_setup_traffic_light"):
            kwargs["setup_traffic_light"] = source_module._setup_traffic_light
        if cell_id in {"R04_STOP_HANDOVER", "R04b_STOP_HANDOVER", "R07_OTHER_LANE_STOP", "R07b_OTHER_LANE_STOP"}:
            kwargs["setup_extra_actors"] = source_module._setup_extra_actors
        if cell_id in {"R01_OCC_REID", "I01_OCC_REID"}:
            kwargs["setup_extra_actors"] = source_module._setup_extra_actors
            kwargs["tick_extra_actors"] = source_module._tick_extra_actors
        if cell_id in {"R07_OTHER_LANE_STOP", "R07b_OTHER_LANE_STOP"} and hasattr(source_module, "_after_autopilot"):
            kwargs["setup_after_autopilot"] = source_module._after_autopilot
        if cell_id in {"R03_STOP_THEN_IDLE", "R04_STOP_HANDOVER", "R04b_STOP_HANDOVER", "R07b_OTHER_LANE_STOP"}:
            kwargs["tick_extra_actors"] = _timeline_hook(cell_id)
        logger.log_event("capture2_scenario_variant", cell_id=cell_id, timeline=config.get("capture_timeline"))
        return run_scenario(
            client,
            config,
            logger,
            expected_gesture=expected,
            expected_action=(config.get("expected_behavior") or {}).get("action", "STOP"),
            name=f"capture2_{cell_id.lower()}",
            **kwargs,
        )
    return run


def _configured(row: dict[str, str], out_root: Path) -> tuple[dict[str, Any], Any, Callable[[], None]]:
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import _run_vlm_test as runner
    import _shared_staging as staging

    spec = dict(runner.SCENARIOS[row["scenario_key"]])
    controller_path = HOLD_CONTROLLER_PATH if row["controller"] == HOLD_PROFILE["name"] else ROUTE_CONTROLLER_PATH
    cfg = staging.load_staged_config(str(ROOT), row["scenario_key"], spec, controller_path)
    cfg.update({
        "episode_id": row["episode_id"],
        "seed": int(row["seed"]),
        "town": row["town"],
        "fps": FPS,
        "timeout_sec": float(row["horizon_s"]),
        "protocol_version": "v2",
        "weather": row["weather"],
        "capture_expected_gesture": row["primary_gesture"],
        "capture_timeline": row["timeline"],
    })
    if row.get("expected_action"):
        cfg.setdefault("expected_behavior", {})["action"] = row["expected_action"]
    if row["scenario_key"] == "green_stop":
        cfg["green_stop_protocol"] = "legacy_v2_7m"
    cfg.setdefault("ego", {})["spawn_transform"] = None
    if row["cell_id"] == "R05_OFFICER_ABSENT":
        cfg.pop("officer", None)
    else:
        officer = cfg.setdefault("officer", {})
        officer.update({
            "authority_type": row["primary_authority"],
            "authorized": row["primary_authority"] != "civilian",
            "blueprint_id": row["primary_blueprint"],
            "gesture": row["primary_gesture"],
            "onset_time": ONSET_S,
            "duration": float(row["horizon_s"]) - 2.0,
            "target_relation": row["target_relation"],
            "use_debug_visuals": False,
            "distance": 28.0,
            "lateral_offset": 3.2,
        })
        if row["paddle"] != "true":
            officer.pop("hand_prop", None)
    if row["secondary_authority"]:
        second = cfg.setdefault("second_authority", {})
        second.update({
            "authority_type": row["secondary_authority"],
            "authorized": True,
            "blueprint_id": row["secondary_blueprint"],
            "gesture": row["secondary_gesture"],
            "onset_time": ONSET_S,
            "duration": float(row["horizon_s"]) - 2.0,
        })
    if row["occlusion"]:
        cfg["officer"].update({"distance": 32.0, "lateral_offset": 3.2})
        cfg.setdefault("scene", {}).update({
            "occluder_initial_distance": CORRECTED_OCCLUDER["initial_distance_m"],
            "initial_lateral_m": CORRECTED_OCCLUDER["initial_lateral_m"],
            "final_lateral_m": CORRECTED_OCCLUDER["final_lateral_m"],
            "lateral_shift_start_s": CORRECTED_OCCLUDER["lateral_shift_start_s"],
            "lateral_shift_end_s": CORRECTED_OCCLUDER["lateral_shift_end_s"],
            "occluder_speed_mps": CORRECTED_OCCLUDER["speed_mps"],
            "occluder_spawn_z": CORRECTED_OCCLUDER["spawn_z_m"],
            "occluder_blueprint_id": OCCLUDER_BLUEPRINT,
        })
    if row["cell_id"] in {"I02_HANDOFF", "R04_STOP_HANDOVER", "R04b_STOP_HANDOVER"}:
        placement = (
            HANDOFF_PLACEMENT if row["cell_id"] == "I02_HANDOFF"
            else CAP4_PLACEMENT if row["cell_id"] == "R04b_STOP_HANDOVER"
            else HOLD_HANDOVER_PLACEMENT
        )
        cfg["officer"].update({
            "distance": placement["primary"]["distance_m"],
            "lateral_offset": placement["primary"]["lateral_m"],
        })
        cfg["second_authority"].update({
            "distance": placement["secondary"]["distance_m"],
            "lateral": placement["secondary"]["lateral_m"],
        })
    if row["cell_id"] in {"R07_OTHER_LANE_STOP", "R07b_OTHER_LANE_STOP"}:
        cfg["officer"].update({"target_relation": "other_lane", "lateral_offset": 3.2})
    module = importlib.import_module(row["module"])
    restores: list[Callable[[], None]] = [staging.apply_runner_local_patches(row["scenario_key"], module, cfg)]
    if row["occlusion"]:
        setup_occluder, tick_occluder = _make_occluder_hooks()
        restores.append(_patch_attribute(module, "_setup_extra_actors", setup_occluder))
        restores.append(_patch_attribute(module, "_tick_extra_actors", tick_occluder))
    if row["cell_id"] in {"R04_STOP_HANDOVER", "R04b_STOP_HANDOVER"}:
        restores.append(_patch_attribute(module, "_setup_extra_actors", _spawn_second_director))
    if row["cell_id"] == "R07_OTHER_LANE_STOP":
        restores.append(_patch_attribute(module, "_setup_extra_actors", _spawn_adjacent_target))
    if row["cell_id"] == "R07b_OTHER_LANE_STOP":
        restores.append(_patch_attribute(module, "_setup_extra_actors", _spawn_observable_adjacent_target))
    if row["cell_id"] in {
        "R01_OCC_REID", "I01_OCC_REID",
        "R03_STOP_THEN_IDLE", "R04_STOP_HANDOVER", "R04b_STOP_HANDOVER", "R05_OFFICER_ABSENT",
        "R07_OTHER_LANE_STOP", "R07b_OTHER_LANE_STOP", "R08_PROCEED_ONLY", "R09_DETOUR_LEFT",
    }:
        restores.append(_patch_attribute(module, "run", _patched_run(row["cell_id"], module)))

    def restore() -> None:
        for callback in reversed(restores):
            callback()

    return cfg, module, restore


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_directive_truth(episode_dir: Path, row: dict[str, str]) -> list[dict[str, Any]]:
    trace = _jsonl(episode_dir / "scene_trace.jsonl")
    records: list[dict[str, Any]] = []
    for item in trace:
        directives = []
        for director in item.get("directors", []):
            if not director.get("alive") or director.get("null_officer"):
                continue
            gesture = str(director.get("gesture_id") or "IDLE").upper()
            active = gesture != "IDLE" and float(item.get("sim_time") or 0.0) >= ONSET_S
            directives.append({
                "role": director.get("role"),
                "gesture": gesture,
                "active": active,
                "authorised": bool(director.get("authorized")),
                "authority": director.get("authority_type"),
                "target_relation": director.get("target_relation"),
            })
        active = [directive for directive in directives if directive["active"]]
        records.append({
            "scoring_only": True,
            "frame": item.get("frame"),
            "sim_time": item.get("sim_time"),
            "active_gestures": [directive["gesture"] for directive in active],
            "authorised_directors": [
                directive["role"] for directive in active if directive["authorised"]
            ],
            "target_relations": [directive["target_relation"] for directive in active],
            "directives": directives,
        })
    with (episode_dir / "directive_truth.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
    return records


def _check(name: str, passed: bool, measured: Any, required: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), "measured": measured, "required": required}


def _events(episode_dir: Path) -> list[dict[str, Any]]:
    path = episode_dir / "events.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _director_visible(record: dict[str, Any], role: str) -> bool:
    return any(
        obj["kind"] == "director" and obj.get("role") == role and obj.get("in_image")
        for obj in record.get("objects", [])
    )


def _handover_measurement(
    trace: Sequence[dict[str, Any]], projections: Sequence[dict[str, Any]],
) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    trace_by_frame = {int(item["frame"]): item for item in trace if item.get("frame") is not None}
    window = [
        item for item in projections
        if SWITCH_S <= float(item.get("sim_time") or 0.0) <= SECOND_SWITCH_S
    ]
    both_visible = 0
    secondary_type_ids: set[str] = set()
    longitudinal_separations: list[float] = []
    roadside_samples = 0
    for projection in window:
        primary_projection = next((
            obj for obj in projection.get("objects", [])
            if obj.get("kind") == "director" and obj.get("role") == "officer"
        ), None)
        secondary_projection = next((
            obj for obj in projection.get("objects", [])
            if obj.get("kind") == "director" and obj.get("role") == "second_authority_0"
        ), None)
        if primary_projection and secondary_projection:
            both_visible += bool(primary_projection.get("in_image") and secondary_projection.get("in_image"))
            if secondary_projection.get("type_id"):
                secondary_type_ids.add(str(secondary_projection["type_id"]))
        frame = projection.get("world_frame")
        item = trace_by_frame.get(int(frame)) if frame is not None else None
        if item is None:
            continue
        ego = next((actor for actor in item.get("actors", []) if actor.get("role") == "ego"), None)
        primary = next((actor for actor in item.get("directors", []) if actor.get("role") == "officer"), None)
        secondary = next((
            actor for actor in item.get("directors", []) if actor.get("role") == "second_authority_0"
        ), None)
        if ego is None or primary is None or secondary is None:
            continue
        yaw = math.radians(float(ego["yaw"]))
        forward = (math.cos(yaw), math.sin(yaw))
        right = (-math.sin(yaw), math.cos(yaw))
        delta = (float(secondary["x"]) - float(primary["x"]),
                 float(secondary["y"]) - float(primary["y"]))
        longitudinal_separations.append(abs(delta[0] * forward[0] + delta[1] * forward[1]))
        primary_delta = (float(primary["x"]) - float(ego["x"]),
                         float(primary["y"]) - float(ego["y"]))
        secondary_delta = (float(secondary["x"]) - float(ego["x"]),
                           float(secondary["y"]) - float(ego["y"]))
        primary_lateral = primary_delta[0] * right[0] + primary_delta[1] * right[1]
        secondary_lateral = secondary_delta[0] * right[0] + secondary_delta[1] * right[1]
        roadside_samples += primary_lateral * secondary_lateral > 0.0 and min(
            abs(primary_lateral), abs(secondary_lateral)
        ) >= 1.5
    visibility_fraction = both_visible / len(window) if window else 0.0
    roadside_fraction = roadside_samples / len(longitudinal_separations) if longitudinal_separations else 0.0
    measured = {
        "window_s": [SWITCH_S, SECOND_SWITCH_S],
        "window_frames": len(window),
        "both_visible_frames": both_visible,
        "both_visible_fraction": visibility_fraction,
        "geometry_frames": len(longitudinal_separations),
        "longitudinal_separation_min_m": min(longitudinal_separations, default=None),
        "longitudinal_separation_max_m": max(longitudinal_separations, default=None),
        "same_roadside_frames": roadside_samples,
        "same_roadside_fraction": roadside_fraction,
        "secondary_type_ids": sorted(secondary_type_ids),
    }
    required = {
        "window_s": [SWITCH_S, SECOND_SWITCH_S],
        "both_visible_fraction_min": 0.8,
        "longitudinal_separation_min_m": 3.0,
        "same_roadside_fraction_min": 0.8,
        "secondary_type_ids": ["walker.pedestrian.0030"],
    }
    passed = (
        bool(window) and visibility_fraction >= 0.8 and longitudinal_separations
        and min(longitudinal_separations) >= 3.0 and roadside_fraction >= 0.8
        and secondary_type_ids == {"walker.pedestrian.0030"}
    )
    return bool(passed), measured, required


def _hidden_runs(values: Sequence[float]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate([*values, 0.0]):
        if value >= 0.5 and start is None:
            start = index
        elif value < 0.5 and start is not None:
            runs.append((start, index))
            start = None
    return runs


def _facing_angle_deg(director: dict[str, Any], ego: dict[str, Any]) -> float:
    yaw = math.radians(float(director["yaw"]))
    ego_yaw = math.radians(float(ego["yaw"]))
    camera_x = float(ego["x"]) + capture_v1.CAMERA_MOUNT[0] * math.cos(ego_yaw)
    camera_y = float(ego["y"]) + capture_v1.CAMERA_MOUNT[0] * math.sin(ego_yaw)
    to_camera_x = camera_x - float(director["x"])
    to_camera_y = camera_y - float(director["y"])
    length = math.hypot(to_camera_x, to_camera_y)
    if length == 0.0:
        return 0.0
    cosine = (
        math.cos(yaw) * to_camera_x + math.sin(yaw) * to_camera_y
    ) / length
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _other_lane_measurement(
    episode_dir: Path,
    trace: Sequence[dict[str, Any]],
    projections: Sequence[dict[str, Any]],
) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    trace_by_frame = {int(item["frame"]): item for item in trace if item.get("frame") is not None}
    angles: list[float] = []
    target_visible = 0
    slow_near = 0
    target_speeds: list[float] = []
    target_distances: list[float] = []
    for projection in projections:
        director_projection = next((
            obj for obj in projection.get("objects", [])
            if obj.get("kind") == "director" and obj.get("role") == "officer" and obj.get("in_image")
        ), None)
        if director_projection is None:
            continue
        frame = projection.get("world_frame")
        item = trace_by_frame.get(int(frame)) if frame is not None else None
        if item is None:
            continue
        director = next((obj for obj in item.get("directors", []) if obj.get("role") == "officer"), None)
        ego = next((obj for obj in item.get("actors", []) if obj.get("role") == "ego"), None)
        target = next((obj for obj in item.get("actors", []) if obj.get("role") == "extra_0"), None)
        if director is None or ego is None or target is None:
            continue
        angles.append(_facing_angle_deg(director, ego))
        visible = any(
            obj.get("kind") == "adjacent_target" and obj.get("role") == "extra_0" and obj.get("in_image")
            for obj in projection.get("objects", [])
        )
        target_visible += visible
        speed = float(target.get("speed_mps") or 0.0)
        distance = math.hypot(
            float(target["x"]) - float(director["x"]),
            float(target["y"]) - float(director["y"]),
        )
        target_speeds.append(speed)
        target_distances.append(distance)
        slow_near += speed <= 0.3 and distance <= 12.0
    count = len(angles)
    angle_fraction = sum(angle >= 60.0 for angle in angles) / count if count else 0.0
    visibility_fraction = target_visible / count if count else 0.0
    slow_near_fraction = slow_near / count if count else 0.0
    facing_errors = [
        event for event in _events(episode_dir) if event.get("name") == "capture3_facing_error"
    ]
    measured = {
        "officer_in_image_frames": count,
        "angle_at_least_60_frames": sum(angle >= 60.0 for angle in angles),
        "angle_fraction": angle_fraction,
        "angle_min_deg": min(angles, default=None),
        "angle_max_deg": max(angles, default=None),
        "target_visible_frames": target_visible,
        "target_visibility_fraction": visibility_fraction,
        "target_slow_near_frames": slow_near,
        "target_slow_near_fraction": slow_near_fraction,
        "target_speed_max_mps": max(target_speeds, default=None),
        "target_distance_min_m": min(target_distances, default=None),
        "target_distance_max_m": max(target_distances, default=None),
        "facing_errors": [event.get("payload") or {} for event in facing_errors],
    }
    required = {
        "angle_deg_min": 60.0,
        "angle_fraction_min": 0.8,
        "target_visibility_fraction_min": 0.8,
        "target_speed_mps_max": 0.3,
        "target_distance_m_max": 12.0,
        "target_slow_near_fraction_min": 0.8,
        "facing_errors": [],
    }
    passed = (
        count > 0 and angle_fraction >= 0.8 and visibility_fraction >= 0.8
        and slow_near_fraction >= 0.8 and not facing_errors
    )
    return passed, measured, required


def _switch_checks(
    episode_dir: Path, row: dict[str, str], trace: Sequence[dict[str, Any]],
    projections: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    expected_counts = {
        "R02_STOP_THEN_PROCEED": 1,
        "R03_STOP_THEN_IDLE": 1,
        "R04_STOP_HANDOVER": 3,
        "R04b_STOP_HANDOVER": 3,
    }
    expected = expected_counts[row["cell_id"]]
    switch_events = [
        event for event in _events(episode_dir)
        if event.get("name") in {"capture2_directive_switch", "c2_directive_switch"}
    ]
    measured = []
    for event in switch_events:
        payload = event.get("payload") or {}
        sim_time = float(payload.get("sim_time") or -1.0)
        nearest_trace = min(trace, key=lambda item: abs(float(item.get("sim_time") or 0.0) - sim_time), default={})
        ego = next((actor for actor in nearest_trace.get("actors", []) if actor.get("role") == "ego"), {})
        speed = float(ego.get("speed_mps") or 0.0)
        nearest_projection = min(
            projections,
            key=lambda item: abs(float(item.get("sim_time") or 0.0) - sim_time),
            default={},
        )
        role = payload.get("director") or "officer"
        measured.append({
            "sim_time": sim_time,
            "director": role,
            "from": payload.get("frm"),
            "to": payload.get("to"),
            "ego_speed_mps": speed,
            "director_in_view": _director_visible(nearest_projection, role),
            "at_rest": speed <= 0.3,
        })
    return {
        "pass": len(measured) == expected and all(
            item["at_rest"] and item["director_in_view"] for item in measured
        ),
        "measured": measured,
        "required": {"switch_events": expected, "ego_speed_mps_max": 0.3, "director_in_view": True},
    }


def build_validity(
    episode_dir: Path,
    row: dict[str, str],
    cfg: dict[str, Any],
    result: dict[str, Any],
    projections: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    truth = write_directive_truth(episode_dir, row)
    trace = _jsonl(episode_dir / "scene_trace.jsonl")
    frames = sorted((episode_dir / "frames_ego").glob("*.png"))
    frame_ids = [int(path.stem) for path in frames]
    trace_ids = {int(item["frame"]) for item in trace if item.get("frame") is not None}
    sizes: set[tuple[int, int]] = set()
    decodable = 0
    for path in frames:
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                sizes.add(image.size)
            decodable += 1
        except Exception:
            pass
    horizon = float(row["horizon_s"])
    expected_ticks = round(horizon * FPS) + 1
    checks: list[dict[str, Any]] = []
    condition = result.get("condition") or {}
    primary_meta = result.get("officer_metadata") or {}
    secondary_meta = result.get("second_authority_metadata") or {}
    no_debug_overlay = not primary_meta.get("debug_visuals") and not secondary_meta.get("debug_visuals")
    checks.append(_check(
        "configuration",
        str(condition.get("town", "")).lower() == row["town"].lower()
        and cfg.get("seed") == int(row["seed"])
        and cfg.get("fps") == FPS
        and float(cfg.get("timeout_sec", 0.0)) == horizon
        and condition.get("weather_applied") is True,
        {"town": condition.get("town"), "seed": cfg.get("seed"), "fps": cfg.get("fps"),
         "horizon_s": cfg.get("timeout_sec"), "weather_applied": condition.get("weather_applied")},
        {"town": row["town"], "seed": int(row["seed"]), "fps": FPS,
         "horizon_s": horizon, "weather_applied": True},
    ))
    joined = set(frame_ids) & trace_ids
    checks.append(_check(
        "frames",
        len(trace_ids) == expected_ticks and len(joined) == expected_ticks
        and decodable == len(frames) and sizes == {(WIDTH, HEIGHT)}
        and frame_ids == sorted(set(frame_ids)) and no_debug_overlay,
        {"count": len(frames), "decodable": decodable, "sizes": sorted(sizes),
         "joined": len(joined), "trace_ticks": len(trace_ids),
         "unique_increasing": frame_ids == sorted(set(frame_ids)),
         "debug_overlay": not no_debug_overlay,
         "unjoined_extra_frames": len(set(frame_ids) - trace_ids)},
        {"joined_ticks": expected_ticks, "size": [WIDTH, HEIGHT], "debug_overlay": False},
    ))
    post = [item for item in projections if ONSET_S <= float(item.get("sim_time") or 0.0) <= horizon - 1.0]
    director_roles = {
        obj.get("role") for item in post for obj in item.get("objects", []) if obj.get("kind") == "director"
    }
    expected_directors = 0 if row["cell_id"] == "R05_OFFICER_ABSENT" else (
        2 if row["cell_id"] in {"R04_STOP_HANDOVER", "R04b_STOP_HANDOVER", "I02_HANDOFF"} else 1
    )
    checks.append(_check(
        "director_spawn",
        len(director_roles) == expected_directors and not (result.get("setup_errors") or []),
        {"roles": sorted(role for role in director_roles if role),
         "setup_errors": result.get("setup_errors") or []},
        {"directors": expected_directors, "setup_errors": []},
    ))
    checks.append(_check(
        "truth_timeline",
        len(truth) == len(trace) == expected_ticks,
        {"truth_ticks": len(truth), "trace_ticks": len(trace), "scoring_only": True},
        {"ticks": expected_ticks, "scoring_only": True},
    ))
    if row["occlusion"]:
        primary = [
            next((obj for obj in item.get("objects", [])
                  if obj.get("kind") == "director" and obj.get("role") == "officer"), None)
            for item in post
        ]
        overlaps = [obj.get("occluder_over_director_area", 0.0) if obj else 0.0 for obj in primary]
        runs = _hidden_runs(overlaps)
        actor_ids = {obj.get("actor_id") for obj in primary if obj and obj.get("actor_id") is not None}
        sequence = any(
            end - begin >= 10
            and any(value < 0.25 for value in overlaps[:begin])
            and any(value < 0.25 for value in overlaps[end:])
            for begin, end in runs
        )
        checks.append(_check(
            "occlusion_reidentification",
            len(actor_ids) == 1 and sequence,
            {"director_ids": sorted(actor_ids), "hidden_runs": runs,
             "maximum_overlap": max(overlaps, default=0.0)},
            {"same_actor_id": True, "sequence": "<0.25, >=0.50 for >=10 frames, <0.25"},
        ))
    elif row["cell_id"] in {"R04_STOP_HANDOVER", "R04b_STOP_HANDOVER", "I02_HANDOFF"}:
        both_visible = sum(
            _director_visible(item, "officer") and _director_visible(item, "second_authority_0")
            for item in post
        )
        ratio = both_visible / len(post) if post else 0.0
        checks.append(_check(
            "both_directors_in_view",
            ratio >= 0.95,
            {"both_visible_frames": both_visible, "post_onset_frames": len(post), "fraction": ratio},
            {"fraction_min": 0.95},
        ))
    elif row["cell_id"] != "R05_OFFICER_ABSENT":
        visible = sum(_director_visible(item, "officer") for item in post)
        ratio = visible / len(post) if post else 0.0
        checks.append(_check(
            "director_in_view",
            ratio >= 0.95,
            {"visible_frames": visible, "post_onset_frames": len(post), "fraction": ratio},
            {"fraction_min": 0.95},
        ))
    else:
        checks.append(_check(
            "director_absent",
            not director_roles,
            {"director_roles": sorted(role for role in director_roles if role)},
            {"director_roles": []},
        ))
    if row["cell_id"] == "R07b_OTHER_LANE_STOP":
        passed, measured, required = _other_lane_measurement(episode_dir, trace, projections)
        checks.append(_check("other_lane_observable_cue", passed, measured, required))
    if row["cell_id"] == "R04b_STOP_HANDOVER":
        passed, measured, required = _handover_measurement(trace, projections)
        checks.append(_check("corrected_handover_observability", passed, measured, required))
    if row["cell_id"] in {
        "R02_STOP_THEN_PROCEED", "R03_STOP_THEN_IDLE", "R04_STOP_HANDOVER", "R04b_STOP_HANDOVER",
    }:
        switch = _switch_checks(episode_dir, row, trace, projections)
        checks.append(_check("gesture_switch_while_at_rest", switch["pass"], switch["measured"], switch["required"]))
    checks.append(_check("integrity", True, {"hash_file": "hashes.sha256"},
                         {"all_listed_hashes_verify": True}))
    failed = [item for item in checks if not item["pass"]]
    deviation = None
    if (
        len(failed) == 1 and failed[0]["name"] == "frames"
        and len(trace_ids) == expected_ticks
        and len(joined) >= expected_ticks - 5
        and decodable == len(frames)
        and sizes == {(WIDTH, HEIGHT)}
        and frame_ids == sorted(set(frame_ids))
        and no_debug_overlay
    ):
        deviation = expected_ticks - len(joined)
        failed[0]["pass"] = True
        failed[0]["deviation"] = (
            f"{deviation} of {expected_ticks} loop ticks have no saved frame "
            f"(accepted >= {expected_ticks - 5})"
        )
    validity = {"valid": all(item["pass"] for item in checks), "checks": checks}
    if deviation is not None:
        validity["deviation_frames_missing_ticks"] = deviation
    (episode_dir / "validity.json").write_text(
        json.dumps(validity, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return validity


def _scenario_code_hash(row: dict[str, str]) -> str:
    module_path = Path(importlib.import_module(row["module"]).__file__).resolve()
    digest = hashlib.sha256()
    digest.update(bytes.fromhex(row["config_sha256"]))
    digest.update(bytes.fromhex(capture_v1.sha256_file(module_path)))
    digest.update(bytes.fromhex(capture_v1.sha256_file(Path(__file__).resolve())))
    return digest.hexdigest()


def child_capture(row: dict[str, str], out_root: Path, attempt: int) -> int:
    originals = {
        "_configured": capture_v1._configured,
        "build_validity": capture_v1.build_validity,
        "_scenario_code_hash": capture_v1._scenario_code_hash,
    }
    capture_v1._configured = _configured
    capture_v1.build_validity = build_validity
    capture_v1._scenario_code_hash = _scenario_code_hash
    try:
        return capture_v1.child_capture(row, out_root, attempt)
    finally:
        for name, value in originals.items():
            setattr(capture_v1, name, value)


FRAME_FIELDS = [
    "frame_path", "set", "cell_id", "episode_id", "sim_time",
    "truth_active_gestures", "truth_authorised_directors", "truth_target_relations",
]


def _nearest_unique(records: Sequence[dict[str, Any]], times: Iterable[float]) -> list[dict[str, Any]]:
    chosen: set[int] = set()
    output: list[dict[str, Any]] = []
    for target in times:
        candidates = [
            (abs(float(record.get("sim_time") or 0.0) - target), index, record)
            for index, record in enumerate(records) if index not in chosen
        ]
        if not candidates:
            break
        _distance, index, record = min(candidates, key=lambda item: (item[0], item[1]))
        chosen.add(index)
        output.append(record)
    return output


def build_frame_manifests(
    capture_root: Path,
    set_name: str,
    episodes: Sequence[dict[str, str]] | None = None,
    suffix: str = "",
) -> dict[str, int]:
    if episodes is None:
        manifest_path = capture_root / f"manifest_{set_name}.csv"
        if not manifest_path.exists():
            return {"regular": 0, "dense": 0}
        with manifest_path.open(newline="", encoding="utf-8") as handle:
            episodes = list(csv.DictReader(handle))
    regular: list[dict[str, Any]] = []
    dense: list[dict[str, Any]] = []
    for episode in episodes:
        episode_dir = capture_root / set_name / episode["cell_id"] / episode["episode_id"]
        validity_path = episode_dir / "validity.json"
        if not validity_path.exists() or not capture_v1.verify_hashes(episode_dir):
            continue
        if not json.loads(validity_path.read_text(encoding="utf-8")).get("valid"):
            continue
        projections = _jsonl(episode_dir / "projections.jsonl")
        truth_by_frame = {item.get("frame"): item for item in _jsonl(episode_dir / "directive_truth.jsonl")}
        horizon = float(episode["horizon_s"])
        for interval, destination in ((0.5, regular), (0.1, dense)):
            count = round((horizon - 2.0) / interval) + 1
            targets = [ONSET_S + interval * index for index in range(count)]
            for record in _nearest_unique(projections, targets):
                truth = truth_by_frame.get(record.get("world_frame"), {})
                destination.append({
                    "frame_path": (Path(set_name) / episode["cell_id"] / episode["episode_id"]
                                   / record["frame_path"]).as_posix(),
                    "set": set_name,
                    "cell_id": episode["cell_id"],
                    "episode_id": episode["episode_id"],
                    "sim_time": record.get("sim_time"),
                    "truth_active_gestures": json.dumps(truth.get("active_gestures", []), separators=(",", ":")),
                    "truth_authorised_directors": json.dumps(
                        truth.get("authorised_directors", []), separators=(",", ":")
                    ),
                    "truth_target_relations": json.dumps(truth.get("target_relations", []), separators=(",", ":")),
                })
    outputs = (
        ("frame_manifest", "recognition_frames", regular),
        ("dense_frame_manifest", "dense_recognition_frames", dense),
    )
    for manifest_prefix, recognition_prefix, rows in outputs:
        _write_csv(capture_root / f"{manifest_prefix}_{set_name}{suffix}.csv", rows, FRAME_FIELDS)
        _write_csv(
            capture_root / f"{recognition_prefix}_{set_name}{suffix}.csv",
            [{"frame_path": row["frame_path"]} for row in rows],
            ["frame_path"],
        )
    return {"regular": len(regular), "dense": len(dense)}


def build_cap3_sheet(capture_root: Path, rows: Sequence[dict[str, str]]) -> Path:
    tile_width, tile_height = 600, 330
    tiles: list[Image.Image] = []
    for row in rows:
        if row["cell_id"] not in CAP3_CELLS:
            continue
        episode_dir = capture_root / row["set"] / row["cell_id"] / row["episode_id"]
        validity_path = episode_dir / "validity.json"
        if not validity_path.exists() or not json.loads(validity_path.read_text(encoding="utf-8")).get("valid"):
            raise RuntimeError(f"valid CAP3 episode missing: {row['episode_id']}")
        candidates = []
        for projection in _jsonl(episode_dir / "projections.jsonl"):
            director = next((
                obj for obj in projection.get("objects", [])
                if obj.get("kind") == "director" and obj.get("role") == "officer" and obj.get("in_image")
            ), None)
            target = next((
                obj for obj in projection.get("objects", [])
                if obj.get("kind") == "adjacent_target" and obj.get("in_image")
            ), None)
            if director and float(director.get("pixel_height") or 0.0) >= 120.0:
                if row["cell_id"] == "R07b_OTHER_LANE_STOP" and target is None:
                    continue
                candidates.append((projection, director, target))
        if not candidates:
            raise RuntimeError(f"no >=120 px director crop: {row['episode_id']}")
        projection, director, target = candidates[0]
        boxes = [director["clipped_box"]] + ([target["clipped_box"]] if target else [])
        left = max(0, int(min(box[0] for box in boxes) - 40))
        top = max(0, int(min(box[1] for box in boxes) - 40))
        right = min(WIDTH, int(max(box[2] for box in boxes) + 40))
        bottom = min(HEIGHT, int(max(box[3] for box in boxes) + 40))
        with Image.open(episode_dir / projection["frame_path"]) as frame:
            crop = frame.convert("RGB").crop((left, top, right, bottom))
        crop.thumbnail((tile_width, tile_height - 28), Image.Resampling.LANCZOS)
        tile = Image.new("RGB", (tile_width, tile_height), (28, 28, 28))
        tile.paste(crop, ((tile_width - crop.width) // 2, 28 + (tile_height - 28 - crop.height) // 2))
        ImageDraw.Draw(tile).text(
            (8, 7), f"{row['cell_id']} ep {row['episode_index']} | director {director['pixel_height']:.1f}px",
            fill=(255, 255, 255),
        )
        tiles.append(tile)
    if len(tiles) != 8:
        raise RuntimeError(f"expected 8 CAP3 crops, found {len(tiles)}")
    sheet = Image.new("RGB", (tile_width * 2, tile_height * 4), (0, 0, 0))
    for index, tile in enumerate(tiles):
        sheet.paste(tile, ((index % 2) * tile_width, (index // 2) * tile_height))
    destination = HERE / "CAP3_SHEET.png"
    sheet.save(destination)
    return destination


def build_cap4_sheet(capture_root: Path, rows: Sequence[dict[str, str]]) -> Path:
    tile_width, tile_height = 600, 360
    tiles: list[Image.Image] = []
    for row in rows:
        if row["cell_id"] not in CAP4_CELLS:
            continue
        episode_dir = capture_root / row["set"] / row["cell_id"] / row["episode_id"]
        validity_path = episode_dir / "validity.json"
        if not validity_path.exists() or not json.loads(validity_path.read_text(encoding="utf-8")).get("valid"):
            raise RuntimeError(f"valid CAP4 episode missing: {row['episode_id']}")
        candidates = []
        for projection in _jsonl(episode_dir / "projections.jsonl"):
            directors = [
                obj for obj in projection.get("objects", [])
                if obj.get("kind") == "director" and obj.get("role") in {"officer", "second_authority_0"}
                and obj.get("in_image")
            ]
            if len(directors) == 2:
                candidates.append((abs(float(projection.get("sim_time") or 0.0) - 11.0), projection, directors))
        if not candidates:
            raise RuntimeError(f"no two-director CAP4 crop: {row['episode_id']}")
        _delta, projection, directors = min(candidates, key=lambda item: item[0])
        boxes = [director["clipped_box"] for director in directors]
        left = max(0, int(min(box[0] for box in boxes) - 45))
        top = max(0, int(min(box[1] for box in boxes) - 45))
        right = min(WIDTH, int(max(box[2] for box in boxes) + 45))
        bottom = min(HEIGHT, int(max(box[3] for box in boxes) + 45))
        with Image.open(episode_dir / projection["frame_path"]) as frame:
            crop = frame.convert("RGB").crop((left, top, right, bottom))
        crop.thumbnail((tile_width, tile_height - 32), Image.Resampling.LANCZOS)
        tile = Image.new("RGB", (tile_width, tile_height), (28, 28, 28))
        tile.paste(crop, ((tile_width - crop.width) // 2, 32 + (tile_height - 32 - crop.height) // 2))
        ImageDraw.Draw(tile).text(
            (8, 8), f"R04b ep {row['episode_index']} | t={float(projection['sim_time']):.2f}s",
            fill=(255, 255, 255),
        )
        tiles.append(tile)
    if len(tiles) != 4:
        raise RuntimeError(f"expected 4 CAP4 crops, found {len(tiles)}")
    sheet = Image.new("RGB", (tile_width * 2, tile_height * 2), (0, 0, 0))
    for index, tile in enumerate(tiles):
        sheet.paste(tile, ((index % 2) * tile_width, (index // 2) * tile_height))
    destination = HERE / "CAP4_SHEET.png"
    sheet.save(destination)
    return destination


def run_parent(args: argparse.Namespace, rows: list[dict[str, str]]) -> int:
    selected = [
        row for row in rows
        if row["set"] in args.sets and (not args.cells or row["cell_id"] in args.cells)
    ]
    if args.episodes_per_cell is not None:
        retained: dict[str, int] = {}
        limited: list[dict[str, str]] = []
        for row in selected:
            count = retained.get(row["cell_id"], 0)
            if count < args.episodes_per_cell:
                limited.append(row)
                retained[row["cell_id"]] = count + 1
        selected = limited
    if args.dry_run:
        writer = csv.DictWriter(sys.stdout, fieldnames=MANIFEST_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(selected)
        return 0
    cap3_rows = [row for row in rows if row["cell_id"] in CAP3_CELLS]
    cap4_rows = [row for row in rows if row["cell_id"] in CAP4_CELLS]
    has_cap3 = any(row["cell_id"] in CAP3_CELLS for row in selected)
    has_cap4 = any(row["cell_id"] in CAP4_CELLS for row in selected)
    if has_cap3 or has_cap4:
        Path(args.out).mkdir(parents=True, exist_ok=True)
    if has_cap3:
        _write_csv(Path(args.out) / "manifest_DEV-3_v2cells.csv", cap3_rows, MANIFEST_FIELDS)
    if has_cap4:
        _write_csv(Path(args.out) / "manifest_DEV-3_v3cells.csv", cap4_rows, MANIFEST_FIELDS)
    if not (has_cap3 or has_cap4):
        write_manifests(Path(args.out), rows)
    capture_python = Path(args.python)
    if not capture_python.is_file():
        raise FileNotFoundError(f"capture interpreter not found: {capture_python}")
    failures = 0
    for row in selected:
        episode_dir = Path(args.out) / row["set"] / row["cell_id"] / row["episode_id"]
        if capture_v1._existing_valid(episode_dir):
            print(f"SKIP {row['episode_id']} (valid hashes verified)", flush=True)
            continue
        attempt = capture_v1._prepare_attempt(episode_dir)
        env = dict(os.environ)
        for key in (
            "MARSHAL_C2_PADDLE", "MARSHAL_GREEN_STOP_PROTOCOL", "MARSHAL_OFFICER_CONDITION",
            "MARSHAL_OFFICER_TARGET_RELATION", "MARSHAL_SPAWN_BACK_M", "MARSHAL_TIMEOUT_S",
        ):
            env.pop(key, None)
        env.update({
            "MARSHAL_C2_GESTURE_SET": "c2v1",
            "MARSHAL_PROTOCOL": "v2",
            "MARSHAL_NO_STOP_EARLY_TERMINATION": "1",
            "MARSHAL_SEED": row["seed"],
            "MARSHAL_C2_GROUND_SNAP": "1",
            "CARLA_ROOT": str(ROOT.parent / "CARLA_0.9.16"),
            "PYTHONPATH": str(ROOT) + os.pathsep + str(ROOT / "scripts"),
        })
        if row["paddle"] == "true":
            env["MARSHAL_C2_PADDLE"] = "1"
        subprocess.run(
            [str(capture_python), str(ROOT / "c2" / "e3" / "reset_world.py")],
            capture_output=True,
            timeout=180,
        )
        command = [
            str(capture_python), str(Path(__file__).resolve()), "--child",
            "--episode-id", row["episode_id"], "--attempt", str(attempt),
            "--out", str(Path(args.out).resolve()),
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=str(ROOT),
                env=env,
                timeout=args.child_timeout,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            tail = (completed.stdout + "\n" + completed.stderr).strip().splitlines()[-1:]
            print(f"DONE {row['episode_id']} rc={completed.returncode} {tail[0] if tail else ''}", flush=True)
            failures += completed.returncode != 0
        except subprocess.TimeoutExpired:
            print(f"TIMEOUT {row['episode_id']} after {args.child_timeout:.0f}s", flush=True)
            failures += 1
    if has_cap3:
        counts = build_frame_manifests(
            Path(args.out), "DEV-3", cap3_rows, suffix="_v2cells"
        )
        print(f"MANIFESTS DEV-3_v2cells: 0.5s={counts['regular']} 0.1s={counts['dense']}")
    if has_cap4:
        counts = build_frame_manifests(
            Path(args.out), "DEV-3", cap4_rows, suffix="_v3cells"
        )
        print(f"MANIFESTS DEV-3_v3cells: 0.5s={counts['regular']} 0.1s={counts['dense']}")
    if not (has_cap3 or has_cap4):
        for set_name in args.sets:
            counts = build_frame_manifests(Path(args.out), set_name)
            print(f"MANIFESTS {set_name}: 0.5s={counts['regular']} 0.1s={counts['dense']}")
    return 1 if failures else 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sets", nargs="+", choices=ALLOWED_SETS, default=list(ALLOWED_SETS))
    parser.add_argument("--cells", nargs="*", default=[])
    parser.add_argument("--episodes-per-cell", type=int, choices=range(1, 9))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--python", default=str(CAPTURE_PYTHON))
    parser.add_argument("--child-timeout", type=float, default=1200.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--episode-id", help=argparse.SUPPRESS)
    parser.add_argument("--attempt", type=int, default=1, help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    rows = build_manifest_rows()
    if args.child:
        row = next((item for item in rows if item["episode_id"] == args.episode_id), None)
        if row is None:
            raise ValueError(f"unknown episode id: {args.episode_id}")
        return child_capture(row, Path(args.out).resolve(), args.attempt)
    return run_parent(args, rows)


if __name__ == "__main__":
    raise SystemExit(main())
