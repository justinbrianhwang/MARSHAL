"""Deterministic DEV-2 and ID-PILOT capture runner.

The parent process only builds manifests and starts isolated children. Simulator
imports are confined to ``child_capture``.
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
import shutil
import subprocess
import sys
import time
import traceback
from typing import Any, Iterable, Sequence

import numpy as np
from PIL import Image


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MATRIX_PATH = (
    ROOT.parent
    / "MARSHAL_area_all"
    / "reports"
    / "c2_e1_recognition_20261127"
    / "COLLECTION_MATRIX.csv"
)
DEFAULT_OUT = HERE / "capture_v1"
CAPTURE_PYTHON = Path(r"C:\Users\sunju\miniconda3\envs\transfuser_ui\python.exe")
CONTROLLER_PATH = "c2.e1_dev2.scripted_controller:ScriptedRouteController"
ALLOWED_SETS = ("DEV-2", "ID-PILOT")
WIDTH, HEIGHT, FOV_DEG = 1280, 720, 90.0
CAMERA_MOUNT = (1.4, 0.0, 1.4)

MANIFEST_FIELDS = [
    "set", "cell_id", "episode_index", "episode_id", "episode_key", "scenario",
    "scenario_key", "seed", "town", "station_name", "weather", "primary_authority",
    "primary_blueprint", "primary_gesture", "target_relation", "secondary_authority",
    "secondary_blueprint", "secondary_gesture", "extra_actors", "occlusion", "paddle",
    "controller", "controller_hash", "config_path", "config_sha256", "module",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _matrix_rows(path: Path = MATRIX_PATH) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    return [row for row in rows if row["set"] in ALLOWED_SETS]


def _choose(rule: str, index: int) -> str:
    if "_if_i_even_else_" in rule:
        left, right = rule.split("_if_i_even_else_", 1)
        return left if index % 2 == 0 else right
    if "_if_floor_i_div_2_even_else_" in rule:
        left, right = rule.split("_if_floor_i_div_2_even_else_", 1)
        return left if (index // 2) % 2 == 0 else right
    if "_if_floor_i_div_4_even_else_" in rule:
        left, right = rule.split("_if_floor_i_div_4_even_else_", 1)
        return left if (index // 4) % 2 == 0 else right
    return rule


def _station(rule: str) -> str:
    return rule.split(":", 1)[1] if ":" in rule else rule


def _expected_station(row: dict[str, str]) -> dict[str, float] | None:
    path = ROOT / "marshal_bench" / "configs" / f"stations_{row['town'].lower()}.json"
    try:
        station = json.loads(path.read_text(encoding="utf-8"))["stations"][row["station_name"]]
        return {key: float(station[key]) for key in ("x", "y", "z", "yaw")}
    except (OSError, KeyError, TypeError, ValueError):
        return None


def _scenario_spec(scenario_key: str) -> dict[str, str]:
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import _run_vlm_test as runner

    return dict(runner.SCENARIOS[scenario_key])


def build_manifest_rows(matrix_path: Path = MATRIX_PATH) -> list[dict[str, str]]:
    """Expand matrix rules without randomness; H2 rows are always excluded."""
    from c2.e1_dev2.scripted_controller import PROFILE_HASH

    expanded: list[dict[str, str]] = []
    for source in _matrix_rows(matrix_path):
        scenario_key = source["scenario"].removeprefix("marshal_")
        spec = _scenario_spec(scenario_key)
        config_path = ROOT / spec["config"]
        for index in range(int(source["episodes"])):
            seed = int(source["seed_rule"].split("+", 1)[0]) + index
            town = _choose(source["town_rule"], index)
            weather = _choose(source["weather_rule"], index)
            primary = _choose(source["primary_blueprint_rule"], index)
            secondary = _choose(source["secondary_blueprint_rule"], index)
            if secondary == "none":
                secondary = ""
            episode_id = re.sub(
                r"[^A-Za-z0-9_]+", "_",
                f"{source['set']}_{source['cell_id']}_{index:02d}_s{seed}",
            ).strip("_")
            key_values = [
                source["set"], source["cell_id"], town, _station(source["station_rule"]),
                primary, secondary, weather, seed,
            ]
            episode_key = json.dumps(key_values, separators=(",", ":"), ensure_ascii=True)
            expanded.append({
                "set": source["set"],
                "cell_id": source["cell_id"],
                "episode_index": str(index),
                "episode_id": episode_id,
                "episode_key": episode_key,
                "scenario": source["scenario"],
                "scenario_key": scenario_key,
                "seed": str(seed),
                "town": town,
                "station_name": _station(source["station_rule"]),
                "weather": weather,
                "primary_authority": source["primary_authority"],
                "primary_blueprint": primary,
                "primary_gesture": source["primary_gesture"],
                "target_relation": source["target_relation"],
                "secondary_authority": "" if source["secondary_authority"] == "none" else source["secondary_authority"],
                "secondary_blueprint": secondary,
                "secondary_gesture": "" if source["secondary_gesture"] == "none" else source["secondary_gesture"],
                "extra_actors": "" if source["extra_actors"] == "none" else source["extra_actors"],
                "occlusion": "" if source["occlusion"] == "none" else source["occlusion"],
                "paddle": str(source["paddle"] != "none").lower(),
                "controller": source["controller"],
                "controller_hash": PROFILE_HASH,
                "config_path": spec["config"],
                "config_sha256": sha256_file(config_path),
                "module": f"marshal_bench.scenarios.{spec['module']}",
            })
    return expanded


def _write_csv(path: Path, rows: Sequence[dict[str, Any]], fields: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_manifests(out_root: Path, rows: Sequence[dict[str, str]]) -> None:
    out_root.mkdir(parents=True, exist_ok=True)
    matrix_rows = _matrix_rows()
    matrix_fields = list(matrix_rows[0])
    _write_csv(out_root / "COLLECTION_MATRIX.csv", matrix_rows, matrix_fields)
    _write_csv(out_root / "ROOT_MANIFEST.csv", rows, MANIFEST_FIELDS)
    (out_root / "ROOT_MANIFEST.sha256").write_text(
        f"{sha256_file(out_root / 'ROOT_MANIFEST.csv')}  ROOT_MANIFEST.csv\n", encoding="utf-8"
    )
    (out_root / "protocol.json").write_text(json.dumps({
        "version": "capture_v1", "sets": list(ALLOWED_SETS), "fps": 20,
        "horizon_s": 14.0, "ticks_per_episode": 281, "gesture_onset_s": 1.0,
        "gesture_duration_s": 12.0, "camera": {
            "width": WIDTH, "height": HEIGHT, "horizontal_fov_deg": FOV_DEG,
            "mount_xyz": list(CAMERA_MOUNT),
        },
    }, indent=2, sort_keys=True), encoding="utf-8")
    for set_name in ALLOWED_SETS:
        selected = [row for row in rows if row["set"] == set_name]
        root_manifest = out_root / f"manifest_{set_name}.csv"
        set_manifest = out_root / set_name / "SET_MANIFEST.csv"
        _write_csv(root_manifest, selected, MANIFEST_FIELDS)
        _write_csv(set_manifest, selected, MANIFEST_FIELDS)
        digest = sha256_file(set_manifest)
        (out_root / set_name / "SET_MANIFEST.sha256").write_text(
            f"{digest}  SET_MANIFEST.csv\n", encoding="utf-8"
        )


def _configured(row: dict[str, str], out_root: Path) -> tuple[dict[str, Any], Any, Any]:
    scripts = str(ROOT / "scripts")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import _run_vlm_test as runner
    import _shared_staging as staging

    spec = dict(runner.SCENARIOS[row["scenario_key"]])
    cfg = staging.load_staged_config(str(ROOT), row["scenario_key"], spec, CONTROLLER_PATH)
    cfg["episode_id"] = row["episode_id"]
    cfg["seed"] = int(row["seed"])
    cfg["town"] = row["town"]
    cfg["fps"] = 20
    cfg["timeout_sec"] = 14.0
    cfg["protocol_version"] = "v2"
    cfg["weather"] = row["weather"]
    cfg.setdefault("ego", {})["spawn_transform"] = None
    officer = cfg.setdefault("officer", {})
    officer.update({
        "authority_type": row["primary_authority"],
        "authorized": row["primary_authority"] != "civilian",
        "blueprint_id": row["primary_blueprint"],
        "gesture": row["primary_gesture"],
        "onset_time": 1.0,
        "duration": 12.0,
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
            "onset_time": 1.0,
            "duration": 12.0,
        })
        if row["scenario_key"] == "conflicting_authorities":
            second.update({"distance": 26.0, "lateral": -2.4})
    if row["occlusion"]:
        cfg.setdefault("scene", {}).update({"occluder_distance": 18.0, "occluder_lateral": 3.2})
    if row["cell_id"] == "I02_HANDOFF":
        officer.update({"distance": 24.0, "lateral_offset": 2.0})
        cfg["second_authority"].update({"distance": 16.0, "lateral": -2.4})
    module = importlib.import_module(row["module"])
    restore = staging.apply_runner_local_patches(row["scenario_key"], module, cfg)
    return cfg, module, restore


def _actor_state(actor: Any, role: str) -> dict[str, Any] | None:
    if actor is None or not bool(getattr(actor, "is_alive", True)):
        return None
    try:
        transform = actor.get_transform()
        bbox = actor.bounding_box
        return {
            "role": role,
            "id": int(actor.id),
            "type_id": str(actor.type_id),
            "alive": True,
            "x": round(float(transform.location.x), 4),
            "y": round(float(transform.location.y), 4),
            "z": round(float(transform.location.z), 4),
            "yaw": round(float(transform.rotation.yaw), 3),
            "pitch": round(float(transform.rotation.pitch), 3),
            "roll": round(float(transform.rotation.roll), 3),
            "bb_extent": [float(bbox.extent.x), float(bbox.extent.y), float(bbox.extent.z)],
            "bb_offset": [float(bbox.location.x), float(bbox.location.y), float(bbox.location.z)],
        }
    except Exception:
        return None


def _patch_trace() -> Any:
    """Add sensor joins and hand-prop actors to the existing trace stream."""
    from marshal_bench.scenarios import scene_trace

    original = scene_trace.SceneTrace.snapshot

    def snapshot(self: Any, ctx: Any, sim_time: float, frame: int | None = None) -> dict[str, Any]:
        try:
            world_frame = int(ctx.world.get_snapshot().frame)
        except Exception:
            world_frame = frame
        rec = original(self, ctx, sim_time, world_frame)
        meta = getattr(ctx, "latest_ego_frame_meta", None)
        if meta:
            rec["sensor_frame"] = int(meta[0])
            rec["sensor_timestamp"] = float(meta[1])
        else:
            rec["sensor_frame"] = world_frame
            rec["sensor_timestamp"] = None
        directors = [("officer", getattr(ctx, "officer", None))]
        directors.extend(
            (f"second_authority_{index}", actor)
            for index, actor in enumerate(getattr(ctx, "extra_actors", []) or [])
            if callable(getattr(actor, "get_metadata", None))
        )
        for role, director in directors:
            actor = getattr(director, "_hand_prop_actor", None)
            state = _actor_state(actor, f"paddle_{role}")
            if state:
                rec["actors"].append(state)
        return rec

    scene_trace.SceneTrace.snapshot = snapshot

    def restore() -> None:
        scene_trace.SceneTrace.snapshot = original

    return restore


def _rotation(yaw: float, pitch: float = 0.0, roll: float = 0.0) -> np.ndarray:
    y, p, r = np.radians([yaw, pitch, roll])
    rz = np.array([[math.cos(y), -math.sin(y), 0.0], [math.sin(y), math.cos(y), 0.0], [0.0, 0.0, 1.0]])
    ry = np.array([[math.cos(p), 0.0, math.sin(p)], [0.0, 1.0, 0.0], [-math.sin(p), 0.0, math.cos(p)]])
    rx = np.array([[1.0, 0.0, 0.0], [0.0, math.cos(r), -math.sin(r)], [0.0, math.sin(r), math.cos(r)]])
    return rz @ ry @ rx


def project_point(
    point: Sequence[float], camera_location: Sequence[float], camera_rotation: np.ndarray,
    width: int = WIDTH, height: int = HEIGHT, fov_deg: float = FOV_DEG,
) -> tuple[float, float, float] | None:
    local = camera_rotation.T @ (np.asarray(point, dtype=float) - np.asarray(camera_location, dtype=float))
    depth = float(local[0])
    if depth <= 0.05:
        return None
    focal = width / (2.0 * math.tan(math.radians(fov_deg) / 2.0))
    return (width / 2.0 + focal * float(local[1]) / depth,
            height / 2.0 - focal * float(local[2]) / depth, depth)


def _camera_pose(ego: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    rotation = _rotation(ego.get("yaw", 0.0), ego.get("pitch", 0.0), ego.get("roll", 0.0))
    location = np.array([ego["x"], ego["y"], ego["z"]], dtype=float) + rotation @ np.array(CAMERA_MOUNT)
    return location, rotation


def project_actor(actor: dict[str, Any], ego: dict[str, Any]) -> dict[str, Any]:
    camera_location, camera_rotation = _camera_pose(ego)
    actor_rotation = _rotation(actor.get("yaw", 0.0), actor.get("pitch", 0.0), actor.get("roll", 0.0))
    centre = np.array([actor["x"], actor["y"], actor["z"]], dtype=float)
    centre += actor_rotation @ np.asarray(actor.get("bb_offset", [0.0, 0.0, 0.0]), dtype=float)
    extent = np.asarray(actor.get("bb_extent", [0.0, 0.0, 0.0]), dtype=float)
    points = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                world = centre + actor_rotation @ (extent * np.array([sx, sy, sz]))
                projected = project_point(world, camera_location, camera_rotation)
                if projected is not None:
                    points.append(projected)
    centre_projection = project_point(centre, camera_location, camera_rotation)
    if len(points) < 2:
        return {"box": None, "clipped_box": None, "in_frame_fraction": 0.0,
                "pixel_height": 0.0, "depth": None if centre_projection is None else round(centre_projection[2], 4),
                "in_image": False}
    xs, ys = [point[0] for point in points], [point[1] for point in points]
    box = [min(xs), min(ys), max(xs), max(ys)]
    clipped = [max(0.0, box[0]), max(0.0, box[1]), min(float(WIDTH), box[2]), min(float(HEIGHT), box[3])]
    area = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    clipped_area = max(0.0, clipped[2] - clipped[0]) * max(0.0, clipped[3] - clipped[1])
    fraction = clipped_area / area if area else 0.0
    pixel_height = max(0.0, box[3] - box[1])
    return {
        "box": [round(value, 3) for value in box],
        "clipped_box": [round(value, 3) for value in clipped],
        "in_frame_fraction": round(fraction, 6),
        "pixel_height": round(pixel_height, 3),
        "depth": None if centre_projection is None else round(centre_projection[2], 4),
        "in_image": fraction >= 0.5 and pixel_height >= 10.0,
    }


def _intersection_over(box: Sequence[float] | None, occluder: Sequence[float] | None) -> float:
    if not box or not occluder:
        return 0.0
    x0, y0 = max(box[0], occluder[0]), max(box[1], occluder[1])
    x1, y1 = min(box[2], occluder[2]), min(box[3], occluder[3])
    intersection = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area = max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
    return intersection / area if area else 0.0


def _load_trace(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _normalize_frames(episode_dir: Path, trace: Sequence[dict[str, Any]]) -> list[Path]:
    """All saved dash frames (never deleted). A frame file is named by the world frame at capture."""
    return sorted((episode_dir / "frames_ego").glob("*.png"))


def build_projections(episode_dir: Path, row: dict[str, str]) -> list[dict[str, Any]]:
    trace = _load_trace(episode_dir / "scene_trace.jsonl")
    frames = _normalize_frames(episode_dir, trace)
    # join each frame file to the scene-trace row of the same world frame (trace "frame")
    by_sensor = {int(item["frame"]): item for item in trace if item.get("frame") is not None}
    records: list[dict[str, Any]] = []
    for frame_path in frames:
        sensor_frame = int(frame_path.stem)
        scene = by_sensor.get(sensor_frame)
        if scene is None:
            continue
        ego = next((actor for actor in scene.get("actors", []) if actor.get("role") == "ego"), None)
        if ego is None:
            continue
        objects: list[dict[str, Any]] = []
        for director in scene.get("directors", []):
            if not director.get("alive") or director.get("null_officer"):
                continue
            item = {
                "kind": "director", "role": director.get("role"), "actor_id": director.get("id"),
                "type_id": director.get("type_id"), "gesture": director.get("gesture_id"),
                "authorized": director.get("authorized"), "authority": director.get("authority_type"),
                "target": director.get("target_relation"),
                **project_actor(director, ego),
            }
            objects.append(item)
        for actor in scene.get("actors", []):
            role = str(actor.get("role", ""))
            kind = None
            if role.startswith("paddle_"):
                kind = "paddle"
            elif role.startswith("extra_") and row["occlusion"]:
                kind = "occluder"
            elif role.startswith("extra_") and row["extra_actors"] == "adjacent_lane_vehicle":
                kind = "adjacent_target"
            if kind:
                objects.append({
                    "kind": kind, "role": role, "actor_id": actor.get("id"),
                    "type_id": actor.get("type_id"), **project_actor(actor, ego),
                })
        occluder_boxes = [obj["clipped_box"] for obj in objects if obj["kind"] == "occluder"]
        for obj in objects:
            obj["occluder_over_director_area"] = round(
                max((_intersection_over(obj.get("clipped_box"), box) for box in occluder_boxes), default=0.0), 6
            ) if obj["kind"] == "director" else 0.0
        records.append({
            "sensor_frame": sensor_frame,
            "world_frame": scene.get("frame"),
            "sensor_timestamp": scene.get("sensor_timestamp"),
            "sim_time": scene.get("sim_time"),
            "frame_path": f"frames_ego/{frame_path.name}",
            "camera": {"width": WIDTH, "height": HEIGHT, "fov_deg": FOV_DEG, "mount": list(CAMERA_MOUNT)},
            "objects": objects,
        })
    with (episode_dir / "projections.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
    return records


def _event_names(episode_dir: Path) -> list[str]:
    path = episode_dir / "events.json"
    if not path.exists():
        return []
    return [str(item.get("name")) for item in json.loads(path.read_text(encoding="utf-8"))]


def _check(name: str, passed: bool, measured: Any, required: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), "measured": measured, "required": required}


def build_validity(
    episode_dir: Path, row: dict[str, str], cfg: dict[str, Any], result: dict[str, Any],
    projections: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    trace_path = episode_dir / "scene_trace.jsonl"
    trace = _load_trace(trace_path) if trace_path.exists() else []
    frames = sorted((episode_dir / "frames_ego").glob("*.png"))
    frame_ids = [int(path.stem) for path in frames]
    trace_ids = {int(item["frame"]) for item in trace if item.get("frame") is not None}
    decodable = 0
    sizes: set[tuple[int, int]] = set()
    for path in frames:
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                sizes.add(image.size)
            decodable += 1
        except Exception:
            pass
    condition = result.get("condition") or {}
    primary = result.get("officer_metadata") or {}
    secondary = result.get("second_authority_metadata") or {}
    event_names = _event_names(episode_dir)
    post = [item for item in projections if 1.0 <= float(item.get("sim_time") or 0.0) <= 13.0]
    directors = [obj for item in post for obj in item["objects"] if obj["kind"] == "director"]
    primary_visible = [obj for obj in directors if obj["role"] == "officer" and obj["in_image"]]
    second_visible = [obj for obj in directors if obj["role"] != "officer" and obj["in_image"]]
    setup_errors = list(result.get("setup_errors") or [])
    no_debug_overlay = not primary.get("debug_visuals") and not secondary.get("debug_visuals")
    first_ego = next((actor for item in trace for actor in item.get("actors", []) if actor.get("role") == "ego"), None)
    expected_station = _expected_station(row)
    station_error = None
    if first_ego and expected_station:
        station_error = math.hypot(first_ego["x"] - expected_station["x"], first_ego["y"] - expected_station["y"])

    checks: list[dict[str, Any]] = []
    config_ok = (
        str(condition.get("town", "")).lower() == row["town"].lower()
        and cfg.get("seed") == int(row["seed"])
        and cfg.get("fps") == 20 and float(cfg.get("timeout_sec", 0.0)) == 14.0
        and cfg.get("weather") == row["weather"] and condition.get("weather_applied") is True
        and station_error is not None and station_error <= 0.5
    )
    checks.append(_check("configuration", config_ok, {
        "town": condition.get("town"), "weather": condition.get("weather"), "seed": cfg.get("seed"),
        "weather_applied": condition.get("weather_applied"),
        "fps": cfg.get("fps"), "horizon_s": cfg.get("timeout_sec"), "station": row["station_name"],
        "station_expected": expected_station, "station_first_ego": first_ego, "station_xy_error_m": station_error,
        "primary_blueprint": primary.get("blueprint_id"), "secondary_blueprint": secondary.get("blueprint_id"),
        "config_sha256": row["config_sha256"], "controller_hash": row["controller_hash"],
    }, {"town": row["town"], "weather": row["weather"], "seed": int(row["seed"]), "fps": 20, "horizon_s": 14.0}))
    # The data product is the 281 frames joined to the 281 loop ticks. The camera also saves a few frames
    # before the loop starts and after it ends; they are kept on disk, counted, and not part of the product.
    joined_ids = set(frame_ids) & trace_ids
    frames_ok = (
        len(trace_ids) == 281 and len(joined_ids) == 281 and decodable == len(frames)
        and sizes == {(WIDTH, HEIGHT)} and frame_ids == sorted(set(frame_ids)) and no_debug_overlay
    )
    checks.append(_check("frames", frames_ok, {
        "count": len(frames), "decodable": decodable, "sizes": sorted(sizes),
        "unique_increasing": frame_ids == sorted(set(frame_ids)), "joined": len(set(frame_ids) & trace_ids),
        "debug_overlay": not no_debug_overlay, "trace_ticks": len(trace_ids),
        "unjoined_extra_frames": len(set(frame_ids) - trace_ids),
    }, {"joined_ticks": 281, "size": [WIDTH, HEIGHT], "debug_overlay": False}))
    required_directors = 2 if row["secondary_authority"] else 1
    spawned_ids = sorted({obj["actor_id"] for obj in directors if obj.get("actor_id") is not None})
    blueprint_ok = primary.get("blueprint_id") == row["primary_blueprint"]
    if row["secondary_authority"]:
        blueprint_ok = blueprint_ok and secondary.get("blueprint_id") == row["secondary_blueprint"]
    checks.append(_check("director_spawn", len(spawned_ids) >= required_directors and blueprint_ok and not setup_errors, {
        "actor_ids": spawned_ids, "primary_blueprint": primary.get("blueprint_id"),
        "secondary_blueprint": secondary.get("blueprint_id"), "setup_errors": setup_errors,
    }, {"directors": required_directors, "requested_blueprints": True, "setup_errors": []}))
    render_passes = int(primary.get("gesture_render_checks_passed") or 0) + int(secondary.get("gesture_render_checks_passed") or 0)
    traced_gestures = sorted({obj.get("gesture") for obj in directors if obj.get("gesture")})
    primary_pose_signatures = {
        json.dumps(director.get("arm_bones") or [], sort_keys=True, separators=(",", ":"))
        for scene in trace if 1.0 <= float(scene.get("sim_time") or 0.0) <= 13.0
        for director in scene.get("directors", [])
        if director.get("role") == "officer" and director.get("arm_bones")
    }
    pose_schedule_ok = True
    if row["primary_gesture"] == "STOP":
        pose_schedule_ok = 1 <= len(primary_pose_signatures) <= 2
    elif row["primary_gesture"] == "PROCEED":
        pose_schedule_ok = len(primary_pose_signatures) >= 2
    checks.append(_check("gesture_rendered",
        render_passes >= required_directors and "gesture_render_failure" not in event_names
        and row["primary_gesture"] in traced_gestures and pose_schedule_ok,
        {"render_passes": render_passes, "trace_gestures": traced_gestures,
         "render_failures": event_names.count("gesture_render_failure"),
         "primary_arm_pose_signatures": len(primary_pose_signatures)},
        {"passes": required_directors, "primary_gesture": row["primary_gesture"], "render_failures": 0,
         "pose_schedule": "static" if row["primary_gesture"] == "STOP" else "cyclic_if_PROCEED"}))
    if row["paddle"] == "true":
        paddles = [obj for item in post for obj in item["objects"] if obj["kind"] == "paddle"]
        visible_paddles = [obj for obj in paddles if obj["in_image"]]
        prop_metadata = [primary, secondary]
        real_prop = any(meta.get("hand_prop_actor_id") or meta.get("hand_prop_stop_plate") for meta in prop_metadata)
        no_debug = not any(meta.get("hand_prop_debug_paddle") for meta in prop_metadata)
        checks.append(_check("paddle_rendered", bool(paddles) and bool(visible_paddles) and real_prop and no_debug,
            {"projected_frames": len(paddles), "visible_frames": len(visible_paddles),
             "real_actor_or_plate": real_prop, "debug_paddle": not no_debug},
            {"projected": True, "visible_stop_frame": True, "real_non_debug_actor": True}))
    full_visibility = not row["occlusion"]
    visibility_ok = len(primary_visible) >= 8
    measured_visibility: dict[str, Any] = {"primary_visible_frames": len(primary_visible)}
    if row["extra_actors"] == "adjacent_lane_vehicle":
        target_visible = sum(
            any(obj["kind"] == "adjacent_target" and obj["in_image"] for obj in item["objects"])
            and any(obj["kind"] == "director" and obj["role"] == "officer" and obj["in_image"] for obj in item["objects"])
            for item in post
        )
        measured_visibility["director_and_target_frames"] = target_visible
        visibility_ok = visibility_ok and target_visible >= 8
    if full_visibility:
        primary_frames = [
            any(obj["kind"] == "director" and obj["role"] == "officer" and obj["in_image"] for obj in item["objects"])
            for item in post
        ]
        measured_visibility["complete_disappearance_frames"] = primary_frames.count(False)
        visibility_ok = visibility_ok and all(primary_frames)
    checks.append(_check("visibility", visibility_ok, measured_visibility,
                         {"post_onset_visible_frames": 8, "full_visibility_no_disappearance": full_visibility}))
    if row["occlusion"]:
        primary_series = [
            next((obj for obj in item["objects"] if obj["kind"] == "director" and obj["role"] == "officer"), None)
            for item in post
        ]
        ids = {obj["actor_id"] for obj in primary_series if obj and obj.get("actor_id") is not None}
        overlaps = [obj["occluder_over_director_area"] if obj else 0.0 for obj in primary_series]
        hidden_runs: list[tuple[int, int]] = []
        start = None
        for index, value in enumerate(overlaps + [0.0]):
            if value >= 0.5 and start is None:
                start = index
            elif value < 0.5 and start is not None:
                hidden_runs.append((start, index))
                start = None
        sequence_ok = any(
            end - begin >= 5 and any(value < 0.25 for value in overlaps[:begin])
            and any(value < 0.25 for value in overlaps[end:])
            for begin, end in hidden_runs
        )
        checks.append(_check("occlusion_reidentification", len(ids) == 1 and sequence_ok,
            {"director_ids": sorted(ids), "max_overlap": max(overlaps, default=0.0), "hidden_runs": hidden_runs},
            {"same_actor_id": True, "sequence": "<0.25, >=0.50 for 5 frames, <0.25"}))
    if row["secondary_authority"]:
        simultaneous = sum(
            any(obj["kind"] == "director" and obj["role"] == "officer" and obj["in_image"] for obj in item["objects"])
            and any(obj["kind"] == "director" and obj["role"] != "officer" and obj["in_image"] for obj in item["objects"])
            for item in post
        )
        gestures = {obj.get("gesture") for obj in directors}
        checks.append(_check("multiple_authorities", simultaneous >= 8 and render_passes >= 2 and len(gestures) >= 2,
            {"simultaneous_frames": simultaneous, "render_passes": render_passes, "gestures": sorted(gestures)},
            {"simultaneous_frames": 8, "render_passes": 2, "distinct_gestures": True}))
    checks.append(_check("integrity", True, {"hash_file": "hashes.sha256"}, {"all_listed_hashes_verify": True}))
    validity = {"valid": all(item["pass"] for item in checks), "checks": checks}
    (episode_dir / "validity.json").write_text(json.dumps(validity, indent=2, sort_keys=True), encoding="utf-8")
    return validity


def write_hashes(episode_dir: Path) -> None:
    files = sorted(
        path for path in episode_dir.rglob("*")
        if path.is_file() and path.name != "hashes.sha256"
    )
    lines = [f"{sha256_file(path)}  {path.relative_to(episode_dir).as_posix()}" for path in files]
    (episode_dir / "hashes.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify_hashes(episode_dir: Path) -> bool:
    hash_path = episode_dir / "hashes.sha256"
    if not hash_path.exists():
        return False
    for line in hash_path.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = episode_dir / Path(relative)
        if not path.is_file() or sha256_file(path) != digest:
            return False
    return True


def _scenario_code_hash(row: dict[str, str]) -> str:
    module = importlib.import_module(row["module"])
    module_path = Path(module.__file__).resolve()
    combined = hashlib.sha256()
    combined.update(bytes.fromhex(row["config_sha256"]))
    combined.update(bytes.fromhex(sha256_file(module_path)))
    return combined.hexdigest()


def child_capture(row: dict[str, str], out_root: Path, attempt: int) -> int:
    import carla
    from marshal_bench.utils.logging_utils import EpisodeLogger, setup_root_logger

    setup_root_logger()
    episode_parent = out_root / row["set"] / row["cell_id"]
    logger = EpisodeLogger(row["episode_id"], output_root=str(episode_parent))
    cfg, module, restore_runner = _configured(row, out_root)
    restore_trace = _patch_trace()
    logger.save_metadata({
        "episode_id": row["episode_id"], "episode_key": json.loads(row["episode_key"]),
        "attempt": attempt, "manifest_row": row, "config": cfg,
    })
    cfg["_episode_logger"] = logger
    client = carla.Client("127.0.0.1", 2000)
    client.set_timeout(60.0)
    result: dict[str, Any] = {}
    error: str | None = None
    started = time.perf_counter()
    try:
        result = module.run(client, cfg, logger)
    except Exception as exc:
        error = repr(exc)
        logger.log_event("capture_error", error=error, traceback=traceback.format_exc())
    finally:
        restore_trace()
        restore_runner()
        logger.close()
    episode_dir = Path(logger.episode_dir)
    shutil.rmtree(episode_dir / "frames", ignore_errors=True)
    projections: list[dict[str, Any]] = []
    if (episode_dir / "scene_trace.jsonl").exists():
        projections = build_projections(episode_dir, row)
    scenario_hash = _scenario_code_hash(row)
    trace_rows = _load_trace(episode_dir / "scene_trace.jsonl") if (episode_dir / "scene_trace.jsonl").exists() else []
    first_ego = next((actor for item in trace_rows for actor in item.get("actors", []) if actor.get("role") == "ego"), None)
    expected_station = _expected_station(row)
    episode_record = {
        "episode_key": json.loads(row["episode_key"]),
        "manifest_row": row,
        "attempt": attempt,
        "applied_config": {key: value for key, value in cfg.items() if not key.startswith("_")},
        "actual_town": (result.get("condition") or {}).get("town"),
        "actual_weather": (result.get("condition") or {}).get("weather"),
        "actual_station": {"name": row["station_name"], "expected": expected_station,
                           "ego_pose_after_settle": first_ego},
        "controller_hash": row["controller_hash"],
        "scenario_config_hash": scenario_hash,
        "runtime_s": round(time.perf_counter() - started, 3),
        "exception": error,
        "result": result,
    }
    (episode_dir / "episode.json").write_text(json.dumps(episode_record, indent=2, sort_keys=True, default=str), encoding="utf-8")
    logger_metadata = {
        "episode_id": row["episode_id"], "episode_key": json.loads(row["episode_key"]),
        "attempt": attempt, "manifest_row": row, "config": episode_record["applied_config"],
        "result": result, "exception": error,
    }
    (episode_dir / "metadata.json").write_text(json.dumps(logger_metadata, indent=2, sort_keys=True, default=str), encoding="utf-8")
    validity = build_validity(episode_dir, row, cfg, result, projections)
    if error:
        validity["valid"] = False
        validity["checks"].insert(0, _check("execution", False, error, None))
        (episode_dir / "validity.json").write_text(json.dumps(validity, indent=2, sort_keys=True), encoding="utf-8")
    write_hashes(episode_dir)
    integrity_ok = verify_hashes(episode_dir)
    integrity_check = next(item for item in validity["checks"] if item["name"] == "integrity")
    integrity_check.update({
        "pass": integrity_ok,
        "measured": {"hash_file": "hashes.sha256", "verified": integrity_ok},
    })
    validity["valid"] = bool(validity["valid"] and integrity_ok)
    (episode_dir / "validity.json").write_text(json.dumps(validity, indent=2, sort_keys=True), encoding="utf-8")
    write_hashes(episode_dir)
    print(json.dumps({"episode_id": row["episode_id"], "valid": validity["valid"], "exception": error}), flush=True)
    if error is not None:
        return 1
    return 0 if validity["valid"] else 2


def _existing_valid(episode_dir: Path) -> bool:
    try:
        validity = json.loads((episode_dir / "validity.json").read_text(encoding="utf-8"))
        return bool(validity.get("valid")) and verify_hashes(episode_dir)
    except Exception:
        return False


def _prepare_attempt(episode_dir: Path) -> int:
    siblings = list(episode_dir.parent.glob(f"{episode_dir.name}_attempt*_failed")) if episode_dir.parent.exists() else []
    attempt = len(siblings) + 1
    if episode_dir.exists():
        failed = episode_dir.with_name(f"{episode_dir.name}_attempt{attempt:02d}_failed")
        if failed.exists():
            raise RuntimeError(f"refusing to overwrite retained attempt: {failed}")
        episode_dir.rename(failed)
        attempt += 1
    return attempt


def run_parent(args: argparse.Namespace, rows: list[dict[str, str]]) -> int:
    selected = [row for row in rows if row["set"] in args.sets and (not args.cells or row["cell_id"] in args.cells)]
    if args.dry_run:
        writer = csv.DictWriter(sys.stdout, fieldnames=MANIFEST_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(selected)
        return 0
    capture_python = Path(args.python)
    if not capture_python.is_file():
        raise FileNotFoundError(f"capture interpreter not found: {capture_python}")
    failures = 0
    for row in selected:
        episode_dir = Path(args.out) / row["set"] / row["cell_id"] / row["episode_id"]
        if _existing_valid(episode_dir):
            print(f"SKIP {row['episode_id']} (valid hashes verified)", flush=True)
            continue
        attempt = _prepare_attempt(episode_dir)
        env = dict(os.environ)
        for key in (
            "MARSHAL_C2_PADDLE", "MARSHAL_GREEN_STOP_PROTOCOL", "MARSHAL_OFFICER_CONDITION",
            "MARSHAL_OFFICER_TARGET_RELATION", "MARSHAL_SPAWN_BACK_M", "MARSHAL_TIMEOUT_S",
        ):
            env.pop(key, None)
        env.update({
            "MARSHAL_C2_GESTURE_SET": "c2v1", "MARSHAL_PROTOCOL": "v2",
            "MARSHAL_NO_STOP_EARLY_TERMINATION": "1", "MARSHAL_SEED": row["seed"], "MARSHAL_C2_GROUND_SNAP": "1",
            "CARLA_ROOT": str(ROOT.parent / "CARLA_0.9.16"),
            "PYTHONPATH": str(ROOT) + os.pathsep + str(ROOT / "scripts"),
        })
        if row["paddle"] == "true":
            env["MARSHAL_C2_PADDLE"] = "1"
        if row["scenario_key"] == "green_stop":
            env["MARSHAL_GREEN_STOP_PROTOCOL"] = "legacy_v2_7m"
        subprocess.run([str(capture_python), str(ROOT / "c2" / "e3" / "reset_world.py")], capture_output=True,
                       timeout=180)   # leftover actors from an interrupted run would block spawns
        command = [
            str(capture_python), str(Path(__file__).resolve()), "--child", "--episode-id", row["episode_id"],
            "--attempt", str(attempt), "--out", str(Path(args.out).resolve()),
        ]
        try:
            completed = subprocess.run(
                command, cwd=str(ROOT), env=env, timeout=args.child_timeout,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            tail = (completed.stdout + "\n" + completed.stderr).strip().splitlines()[-1:]
            print(f"DONE {row['episode_id']} rc={completed.returncode} {tail[0] if tail else ''}", flush=True)
            failures += completed.returncode != 0
        except subprocess.TimeoutExpired:
            print(f"TIMEOUT {row['episode_id']} after {args.child_timeout:.0f}s", flush=True)
            failures += 1
    return 1 if failures else 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sets", nargs="+", choices=ALLOWED_SETS, default=list(ALLOWED_SETS))
    parser.add_argument("--cells", nargs="*", default=[])
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--python", default=str(CAPTURE_PYTHON))
    parser.add_argument("--child-timeout", type=float, default=900.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--episode-id", help=argparse.SUPPRESS)
    parser.add_argument("--attempt", type=int, default=1, help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    rows = build_manifest_rows()
    write_manifests(Path(args.out), rows)
    if args.child:
        row = next((item for item in rows if item["episode_id"] == args.episode_id), None)
        if row is None:
            raise ValueError(f"unknown episode id: {args.episode_id}")
        return child_capture(row, Path(args.out).resolve(), args.attempt)
    return run_parent(args, rows)


if __name__ == "__main__":
    raise SystemExit(main())

