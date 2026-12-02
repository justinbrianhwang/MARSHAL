"""Simulator-free camera-geometry search for the second capture.

The actor coordinates are local to a straight route: +x follows the ego lane
and +y points toward the adjacent lane.  Projection itself is delegated to the
frozen capture implementation so the precheck and post-capture measurements
use identical camera math.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any, Sequence

from PIL import Image, ImageDraw


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from c2.e1_dev2.capture import _intersection_over, project_actor
from c2.e1_dev2.scripted_controller import target_speed_mps


FPS = 20
HORIZON_S = 14.0
OFFICER_DISTANCE_M = 32.0
OFFICER_LATERAL_M = 3.2
LANE_HALF_WIDTH_M = 1.75
LANE_CLEARANCE_M = 0.25
OCCLUDER_BLUEPRINT = "vehicle.carlamotors.carlacola"
OCCLUDER_EXTENT = (2.6019, 1.3135, 1.2337)
OCCLUDER_OFFSET = (0.0, 0.0, 1.2337)
OFFICER_EXTENT = (0.1877, 0.1877, 0.93)
SECONDARY_EXTENT = (0.1877, 0.1877, 0.93)
CORRECTED_OCCLUDER = {
    "initial_distance_m": 10.0,
    "initial_lateral_m": 3.4,
    "final_lateral_m": 5.2,
    "lateral_shift_start_s": 4.0,
    "lateral_shift_end_s": 5.0,
    "speed_mps": 3.0,
    "spawn_z_m": 0.3,
}
HANDOFF_PLACEMENT = {
    "primary": {"distance_m": 32.0, "lateral_m": 2.0},
    "secondary": {"distance_m": 31.0, "lateral_m": -1.5},
}
HOLD_HANDOVER_PLACEMENT = {
    "primary": {"distance_m": 28.0, "lateral_m": 2.0},
    "secondary": {"distance_m": 27.0, "lateral_m": -1.5},
}


def ego_distance_series(horizon_s: float = HORIZON_S) -> list[tuple[float, float]]:
    """Integrate the frozen SCRIPTED_ROUTE_V1 target-speed profile."""
    times = [index / FPS for index in range(round(horizon_s * FPS) + 1)]
    distances = [0.0]
    for left, right in zip(times, times[1:]):
        distances.append(
            distances[-1]
            + 0.5 * (target_speed_mps(left) + target_speed_mps(right)) * (right - left)
        )
    return list(zip(times, distances))


def _actor(
    distance: float,
    lateral: float,
    z: float,
    extent: Sequence[float],
    offset: Sequence[float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    return {
        "x": distance,
        "y": lateral,
        "z": z,
        "yaw": 0.0,
        "pitch": 0.0,
        "roll": 0.0,
        "bb_extent": list(extent),
        "bb_offset": list(offset),
    }


def occluder_lateral(sim_time: float, placement: dict[str, float] = CORRECTED_OCCLUDER) -> float:
    start = placement["lateral_shift_start_s"]
    end = placement["lateral_shift_end_s"]
    if sim_time <= start:
        return placement["initial_lateral_m"]
    if sim_time >= end:
        return placement["final_lateral_m"]
    fraction = (sim_time - start) / (end - start)
    return placement["initial_lateral_m"] + fraction * (
        placement["final_lateral_m"] - placement["initial_lateral_m"]
    )


def _projection_series(placement: dict[str, float]) -> list[dict[str, Any]]:
    director = _actor(OFFICER_DISTANCE_M, OFFICER_LATERAL_M, 0.95, OFFICER_EXTENT)
    series: list[dict[str, Any]] = []
    for sim_time, ego_distance in ego_distance_series():
        ego = {"x": ego_distance, "y": 0.0, "z": 0.0, "yaw": 0.0}
        occluder = _actor(
            placement["initial_distance_m"] + placement["speed_mps"] * sim_time,
            occluder_lateral(sim_time, placement),
            CORRECTED_OCCLUDER["spawn_z_m"],
            OCCLUDER_EXTENT,
            OCCLUDER_OFFSET,
        )
        director_projection = project_actor(director, ego)
        occluder_projection = project_actor(occluder, ego)
        series.append({
            "sim_time": round(sim_time, 3),
            "ego_distance_m": round(ego_distance, 4),
            "overlap": round(_intersection_over(
                director_projection["clipped_box"], occluder_projection["clipped_box"]
            ), 6),
            "officer_in_frame_fraction": director_projection["in_frame_fraction"],
            "officer_fully_in_image": director_projection["in_frame_fraction"] >= 0.999,
        })
    return series


def hidden_runs(values: Sequence[float], threshold: float = 0.5) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate([*values, 0.0]):
        if value >= threshold and start is None:
            start = index
        elif value < threshold and start is not None:
            runs.append((start, index))
            start = None
    return runs


def sequence_run(
    values: Sequence[float], hidden_threshold: float = 0.65, visible_threshold: float = 0.15,
    minimum_hidden_frames: int = 10,
) -> tuple[int, int] | None:
    """Return a deliberately margin-tightened visible/hidden/visible run."""
    for begin, end in hidden_runs(values, hidden_threshold):
        if (
            end - begin >= minimum_hidden_frames
            and any(value <= visible_threshold for value in values[:begin])
            and any(value <= visible_threshold for value in values[end:])
        ):
            return begin, end
    return None


def _lane_clear(lateral: float) -> bool:
    return lateral - OCCLUDER_EXTENT[1] >= LANE_HALF_WIDTH_M + LANE_CLEARANCE_M


def _actor_clear(placement: dict[str, float]) -> bool:
    """Axis-aligned clearance from the director for the whole trajectory."""
    required_x = OCCLUDER_EXTENT[0] + OFFICER_EXTENT[0] + 0.25
    required_y = OCCLUDER_EXTENT[1] + OFFICER_EXTENT[1] + 0.25
    return all(
        abs(OFFICER_DISTANCE_M - (
            placement["initial_distance_m"] + placement["speed_mps"] * sim_time
        )) >= required_x
        or abs(OFFICER_LATERAL_M - occluder_lateral(sim_time, placement)) >= required_y
        for sim_time, _ego_distance in ego_distance_series()
    )


def search_occluder() -> tuple[dict[str, float], list[dict[str, Any]], tuple[int, int]]:
    candidates: list[tuple[tuple[float, float, float], dict[str, float], list[dict[str, Any]], tuple[int, int]]] = []
    for initial_index in range(16, 25):  # 8.0 .. 12.0 m
        initial_distance = initial_index * 0.5
        for lateral_index in range(48, 61, 2):  # 4.8 .. 6.0 m
            final_lateral = lateral_index * 0.1
            for speed_index in range(10, 15):  # 2.5 .. 3.5 m/s
                speed_mps = speed_index * 0.25
                placement = {
                    "initial_distance_m": initial_distance,
                    "initial_lateral_m": CORRECTED_OCCLUDER["initial_lateral_m"],
                    "final_lateral_m": final_lateral,
                    "lateral_shift_start_s": CORRECTED_OCCLUDER["lateral_shift_start_s"],
                    "lateral_shift_end_s": CORRECTED_OCCLUDER["lateral_shift_end_s"],
                    "speed_mps": speed_mps,
                    "spawn_z_m": CORRECTED_OCCLUDER["spawn_z_m"],
                }
                if (
                    not _lane_clear(placement["initial_lateral_m"])
                    or not _lane_clear(placement["final_lateral_m"])
                    or not _actor_clear(placement)
                ):
                    continue
                series = _projection_series(placement)
                overlaps = [item["overlap"] for item in series]
                run = sequence_run(overlaps)
                if run is None or not all(item["officer_fully_in_image"] for item in series):
                    continue
                begin, end = run
                # Search the neighbourhood, then select the reproducible
                # adjacent-lane trajectory closest to the frozen target.
                distance_from_target = (
                    abs(initial_distance - CORRECTED_OCCLUDER["initial_distance_m"])
                    + abs(final_lateral - CORRECTED_OCCLUDER["final_lateral_m"])
                    + abs(speed_mps - CORRECTED_OCCLUDER["speed_mps"])
                )
                score = (-distance_from_target, float(end - begin), max(overlaps))
                candidates.append((score, placement, series, run))
    if not candidates:
        raise RuntimeError("no collision-free occluder placement satisfies the margin thresholds")
    _score, placement, series, run = max(candidates, key=lambda item: item[0])
    return placement, series, run


def handoff_precheck() -> list[dict[str, Any]]:
    primary = _actor(32.0, 2.0, 0.95, OFFICER_EXTENT)
    secondary = _actor(31.0, -1.5, 0.95, SECONDARY_EXTENT)
    output: list[dict[str, Any]] = []
    for sim_time, ego_distance in ego_distance_series():
        ego = {"x": ego_distance, "y": 0.0, "z": 0.0, "yaw": 0.0}
        first = project_actor(primary, ego)
        second = project_actor(secondary, ego)
        output.append({
            "sim_time": round(sim_time, 3),
            "ego_distance_m": round(ego_distance, 4),
            "primary_in_frame_fraction": first["in_frame_fraction"],
            "secondary_in_frame_fraction": second["in_frame_fraction"],
            "both_fully_in_image": (
                first["in_frame_fraction"] >= 0.999 and second["in_frame_fraction"] >= 0.999
            ),
        })
    return output


def build_precheck() -> dict[str, Any]:
    placement, overlap_series, run = search_occluder()
    handoff = handoff_precheck()
    post_onset_handoff = [item for item in handoff if 1.0 <= item["sim_time"] <= 13.0]
    if not all(item["both_fully_in_image"] for item in post_onset_handoff):
        raise RuntimeError("handoff placement does not keep both directors fully in image")
    overlaps = [item["overlap"] for item in overlap_series]
    return {
        "camera": {
            "width": 1280,
            "height": 720,
            "horizontal_fov_deg": 90.0,
            "mount_xyz": [1.4, 0.0, 1.4],
            "projection_source": "c2/e1_dev2/capture.py:project_actor",
        },
        "speed_profile": "SCRIPTED_ROUTE_V1",
        "fps": FPS,
        "assumptions": {
            "route_model": "straight local tangent; +x route-forward, +y adjacent-lane side",
            "lane_half_width_m": LANE_HALF_WIDTH_M,
            "required_lane_clearance_m": LANE_CLEARANCE_M,
            "officer": {
                "blueprint": "walker.pedestrian.0030",
                "bb_extent_m": list(OFFICER_EXTENT),
                "source": "first-capture D07/I01 scene_trace.jsonl",
            },
            "secondary": {
                "blueprint": "walker.pedestrian.0026",
                "bb_extent_m": list(SECONDARY_EXTENT),
                "source": "first-capture I02 scene_trace.jsonl",
            },
            "occluder": {
                "blueprint": OCCLUDER_BLUEPRINT,
                "bb_extent_m": list(OCCLUDER_EXTENT),
                "bb_offset_m": list(OCCLUDER_OFFSET),
                "source": "first-capture Town01 D07 scene_trace.jsonl",
            },
        },
        "occlusion": {
            "placement": placement,
            "officer_placement": {
                "distance_m": OFFICER_DISTANCE_M,
                "lateral_m": OFFICER_LATERAL_M,
            },
            "lane_clear": (
                _lane_clear(placement["initial_lateral_m"])
                and _lane_clear(placement["final_lateral_m"])
            ),
            "actor_clear": _actor_clear(placement),
            "margin_rule": "<=0.15, >=0.65 for >=10 frames, <=0.15",
            "required_rule": "<0.25, >=0.50 for >=10 frames, <0.25",
            "hidden_run_frames": list(run),
            "hidden_run_length": run[1] - run[0],
            "maximum_overlap": max(overlaps),
            "series": overlap_series,
        },
        "handoff": {
            "placement": HANDOFF_PLACEMENT,
            "post_onset_both_fully_in_image_fraction": (
                sum(item["both_fully_in_image"] for item in post_onset_handoff)
                / len(post_onset_handoff)
            ),
            "series": handoff,
        },
    }


def _plot(path: Path, precheck: dict[str, Any]) -> None:
    width, height = 1200, 520
    margin = {"left": 70, "right": 30, "top": 35, "bottom": 65}
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    x0, y0 = margin["left"], height - margin["bottom"]
    x1, y1 = width - margin["right"], margin["top"]
    draw.line((x0, y0, x1, y0), fill="black", width=2)
    draw.line((x0, y0, x0, y1), fill="black", width=2)
    for threshold, colour in ((0.25, "#2d6cdf"), (0.5, "#d94841"), (0.65, "#8a2be2")):
        y = y0 - threshold * (y0 - y1)
        draw.line((x0, y, x1, y), fill=colour, width=1)
        draw.text((8, y - 8), f"{threshold:.2f}", fill=colour)
    series = precheck["occlusion"]["series"]
    max_time = series[-1]["sim_time"]
    points = [
        (x0 + item["sim_time"] / max_time * (x1 - x0), y0 - item["overlap"] * (y0 - y1))
        for item in series
    ]
    draw.line(points, fill="#111111", width=3)
    begin, end = precheck["occlusion"]["hidden_run_frames"]
    for index in (begin, end):
        x = x0 + series[index]["sim_time"] / max_time * (x1 - x0)
        draw.line((x, y0, x, y1), fill="#777777", width=1)
    draw.text((x0, 8), "Corrected occluder: predicted occluder-over-director overlap", fill="black")
    draw.text((x0, height - 35), "simulation time (s)", fill="black")
    draw.text((x0, height - 18), (
        f"trajectory: x0={precheck['occlusion']['placement']['initial_distance_m']:.2f} m, "
        f"y={precheck['occlusion']['placement']['initial_lateral_m']:.2f}->"
        f"{precheck['occlusion']['placement']['final_lateral_m']:.2f} m, "
        f"v={precheck['occlusion']['placement']['speed_mps']:.2f} m/s; "
        f"margin run: {end - begin} frames"
    ), fill="black")
    image.save(path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "PRECHECK.json")
    args = parser.parse_args(argv)
    precheck = build_precheck()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(precheck, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    plot_path = args.out.with_suffix(".png")
    _plot(plot_path, precheck)
    print(json.dumps({
        "precheck": str(args.out),
        "plot": str(plot_path),
        "placement": precheck["occlusion"]["placement"],
        "hidden_frames": precheck["occlusion"]["hidden_run_length"],
        "handoff_both_in_view": precheck["handoff"]["post_onset_both_fully_in_image_fraction"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
