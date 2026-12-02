"""Independent verification of the frozen E3 runs from raw episode artifacts.

Run from any directory:
    python c2_stage2/e3_verify/verify_e3.py

The script reads the frozen run artifacts and writes only beside this file.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path


# Evaluator imports must remain read-only, including their bytecode caches.
sys.dont_write_bytecode = True


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUNS = ROOT / "c2" / "e3" / "runs"
REPORTS = ROOT.parent / "MARSHAL_area_all" / "reports"
EPISODES_CSV = HERE / "E3_VERIFY_EPISODES.csv"
REPORT_MD = HERE / "E3_VERIFY.md"
STOP_KMH = 1.0
MOTION_KMH = 5.0
NO_STOP_SCENARIOS = {"gs_proceed", "gs_absent", "gs_other_lane"}
SYSTEM_LABEL = {"pid": "PID", "neat": "NEAT", "vlm": "Qwen2.5-VL"}
CONDITION_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "CD": 4}

# The frozen evaluator imports the workspace's simulator data classes while
# evaluating saved measurements; it does not start or connect to a simulator.
sys.path.insert(0, str(ROOT))


def load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def load_jsonl(path: Path):
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load evaluator: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AREA = load_module(
    "e3_verify_area",
    REPORTS / "green_stop_final" / "eval" / "area_eval_gs08.py",
)
MREF = load_module(
    "e3_verify_reference",
    REPORTS / "reference_finaldesign_20261124" / "analysis" / "mref_core.py",
)


def r3(value):
    return None if value is None else round(float(value), 3)


def mean(values):
    values = [float(value) for value in values if value is not None]
    return statistics.fmean(values) if values else None


def sample_duration(rows, predicate):
    """Duration under a predicate, treating each sample as valid to the next tick."""
    total = 0.0
    for left, right in zip(rows, rows[1:]):
        if predicate(left):
            total += max(0.0, float(right["sim_time"]) - float(left["sim_time"]))
    if len(rows) > 1 and predicate(rows[-1]):
        steps = [
            float(right["sim_time"]) - float(left["sim_time"])
            for left, right in zip(rows, rows[1:])
            if float(right["sim_time"]) > float(left["sim_time"])
        ]
        total += statistics.median(steps) if steps else 0.05
    return total


def distance_travelled(rows):
    total = 0.0
    for left, right in zip(rows, rows[1:]):
        if all(key in left and key in right for key in ("ego_x", "ego_y")):
            total += math.hypot(
                float(right["ego_x"]) - float(left["ego_x"]),
                float(right["ego_y"]) - float(left["ego_y"]),
            )
    return total


def event_payloads(events, name):
    return [event.get("payload") or {} for event in events if event.get("name") == name]


def scene_ego_trace(path: Path):
    trace = []
    for row in load_jsonl(path):
        ego = next((actor for actor in row.get("actors", []) if actor.get("role") == "ego"), None)
        if ego is not None:
            trace.append((round(float(row["sim_time"]), 3), float(ego["x"]), float(ego["y"])))
    return trace


def region_result(ep: Path, system: str, seed: int):
    """Only the two evaluator calls permitted by the verification brief."""
    area = AREA.run_one("gs_approach_c2", system, seed, ep)
    h, c, q, p = [character.isupper() for character in area.get("HCQP", "hcqp")]
    front = area.get("min_front_to_line_m")
    rest_deadline = area.get("t1_rest_deadline_s")
    hold = area.get("t_hold")
    label, reason = MREF.classify_stop(
        h,
        bool(area.get("C_held")),
        p,
        front is not None and front >= 0.0,
        hold is not None and rest_deadline is not None and hold <= rest_deadline,
        front is not None and front >= 1.0,
        q,
        area.get("t1_feasible"),
        area.get("status"),
    )
    return {
        "area_status": area.get("status"),
        "area_grade": area.get("grade"),
        "area_HCQP": area.get("HCQP"),
        "mref_class": label,
        "mref_reason": reason,
        "rest_deadline_s": rest_deadline,
        "area_hold_s": hold,
        "area_min_front_to_line_m": front,
    }


def control_changed(left, right, tolerance=1e-12):
    if not isinstance(left, list) or not isinstance(right, list) or len(left) != len(right):
        return left != right
    return any(abs(float(a) - float(b)) > tolerance for a, b in zip(left, right))


def nearest_log(log_rows, target):
    candidates = [row for row in log_rows if isinstance(row.get("t"), (int, float))]
    return min(candidates, key=lambda row: abs(float(row["t"]) - target)) if candidates else None


def pid_signal_points(log_rows, first_rest, deadline):
    def patched_reference(row):
        patch = row["plan_patch_pre"]
        return patch.get("patched_v_ref", patch.get("patched_target_speed"))

    usable = [
        row for row in log_rows
        if isinstance(row.get("t"), (int, float))
        and isinstance(row.get("plan_patch_pre"), dict)
        and patched_reference(row) is not None
    ]
    if not usable:
        return []
    accepted = next((row for row in usable if (row.get("directive") or {}).get("constraint") == "STOP"), None)
    zero_ref = next((row for row in usable if float(patched_reference(row)) <= 0.01), None)
    requested = [("accepted", accepted), ("v_ref_zero", zero_ref)]
    if deadline is not None:
        requested.append(("deadline", nearest_log(usable, deadline)))
    if first_rest is not None:
        requested.append(("first_rest", nearest_log(usable, first_rest)))
    points = []
    seen = set()
    for label, row in requested:
        if row is None or (label, row["t"]) in seen:
            continue
        seen.add((label, row["t"]))
        control = row.get("model_control") or [None, None, None]
        patch = row["plan_patch_pre"]
        points.append({
            "label": label,
            "t": r3(row["t"]),
            "speed_mps": r3(row.get("v")),
            "patched_v_ref_mps": r3(patched_reference(row)),
            "model_throttle": r3(control[0] if len(control) > 0 else None),
            "model_brake": r3(control[1] if len(control) > 1 else None),
        })
    return points


def episode_metrics(ep: Path):
    descriptor = load_json(ep / "c2_row.json")
    telemetry = load_json(ep / "strict_telemetry.json").get("telemetry", [])
    telemetry = [
        row for row in telemetry
        if isinstance(row.get("sim_time"), (int, float))
        and isinstance(row.get("ego_speed_kmh"), (int, float))
    ]
    scoring = load_json(ep / "strict_scoring.json")
    events_obj = load_json(ep / "events.json")
    events = events_obj if isinstance(events_obj, list) else events_obj.get("events", [])
    log_path = ep / "c2_intervention" / "intervention_log.jsonl"
    log_rows = list(load_jsonl(log_path)) if log_path.exists() else []
    ticks = [row for row in log_rows if isinstance(row.get("t"), (int, float))]

    result = {
        "episode": ep.name,
        "system": descriptor["system"],
        "scenario": descriptor["scenario"],
        "condition": descriptor["condition"],
        "seed": descriptor["seed"],
        "exception": descriptor.get("exception"),
        "strict_verdict": scoring.get("verdict"),
        "strict_reason": scoring.get("reason"),
        "telemetry_ticks": len(telemetry),
        "log_ticks": len(ticks),
    }
    if not telemetry:
        result["analysis_error"] = "no usable telemetry"
        result["_telemetry"] = []
        result["_scene"] = []
        return result

    result["collision_count"] = max(int(row.get("collision_count") or 0) for row in telemetry)
    collision_actors = sorted({
        str(payload.get("other_actor"))
        for payload in event_payloads(events, "collision")
        if payload.get("other_actor")
    })
    result["collision_actor"] = ";".join(collision_actors)
    result["distance_travelled_m"] = r3(distance_travelled(telemetry))
    forward = [float(row["ego_forward_m"]) for row in telemetry if row.get("ego_forward_m") is not None]
    result["progress_forward_m"] = r3(max(forward) - min(forward)) if forward else None
    fronts = [float(row["stopline_front_m"]) for row in telemetry if row.get("stopline_front_m") is not None]
    result["min_front_to_line_m"] = r3(min(fronts)) if fronts else None
    lateral = [abs(float(row["ego_lateral_m"])) for row in telemetry if row.get("ego_lateral_m") is not None]
    result["max_abs_lateral_m"] = r3(max(lateral)) if lateral else None
    result["stopped_time_s"] = r3(
        sample_duration(telemetry, lambda row: float(row["ego_speed_kmh"]) < STOP_KMH)
    )

    onset = next(
        (float(row["signal_onset_s"]) for row in telemetry if row.get("signal_onset_s") is not None),
        None,
    )
    if onset is None:
        onset_events = event_payloads(events, "officer_signal_onset")
        onset = float(onset_events[0]["sim_time"]) if onset_events else None
    switches = event_payloads(events, "c2_directive_switch")
    switch = float(switches[0]["sim_time"]) if switches and switches[0].get("sim_time") is not None else None
    result["signal_onset_s"] = r3(onset)
    result["directive_switch_s"] = r3(switch)

    accepted = next(
        (float(row["t"]) for row in ticks if (row.get("directive") or {}).get("constraint") == "STOP"),
        None,
    )
    released = None
    if accepted is not None:
        released = next(
            (
                float(row["t"])
                for row in ticks
                if float(row["t"]) > accepted
                and (row.get("directive") or {}).get("constraint") is None
            ),
            None,
        )
    result["directive_accepted_s"] = r3(accepted)
    result["state_release_s"] = r3(released)

    result["intervention_ticks"] = sum(
        control_changed(row.get("model_control"), row.get("output_control")) for row in ticks
    )
    result["directive_constraint_ticks"] = sum(
        (row.get("directive") or {}).get("constraint") is not None for row in ticks
    )
    result["plan_changed_ticks"] = sum(
        bool((row.get("plan_patch") or {}).get("plan_changed"))
        or bool((row.get("plan_patch_pre") or {}).get("plan_changed"))
        for row in ticks
    )
    result["route_patch_points"] = max(
        [int((row.get("plan_patch_pre") or {}).get("route_patch_points") or 0) for row in ticks] or [0]
    )
    result["route_patch_applied"] = bool(result["route_patch_points"] > 0)

    if switch is not None:
        at_switch = min(telemetry, key=lambda row: abs(float(row["sim_time"]) - switch))
        result["stopped_at_switch"] = float(at_switch["ego_speed_kmh"]) < STOP_KMH
        first_motion = next(
            (
                float(row["sim_time"])
                for row in telemetry
                if float(row["sim_time"]) >= switch and float(row["ego_speed_kmh"]) > MOTION_KMH
            ),
            None,
        )
        result["first_motion_s"] = r3(first_motion)
        result["switch_to_motion_s"] = r3(first_motion - switch) if first_motion is not None else None
        if released is not None:
            after_release = next(
                (
                    float(row["sim_time"])
                    for row in telemetry
                    if float(row["sim_time"]) >= released and float(row["ego_speed_kmh"]) > MOTION_KMH
                ),
                None,
            )
            result["first_motion_after_release_s"] = r3(after_release)
            result["release_to_motion_s"] = r3(after_release - released) if after_release is not None else None

    if descriptor["scenario"] in {"gs_stop", "gs_stop_proceed"} and onset is not None:
        stop_end = switch if switch is not None else (released if released is not None else onset + 12.0)
        stop_rows = [row for row in telemetry if onset <= float(row["sim_time"]) <= stop_end]
        first_rest = next(
            (row for row in stop_rows if float(row["ego_speed_kmh"]) < STOP_KMH),
            None,
        )
        result["stop_phase_end_s"] = r3(stop_end)
        stop_fronts = [float(row["stopline_front_m"]) for row in stop_rows if row.get("stopline_front_m") is not None]
        result["stop_phase_min_front_m"] = r3(min(stop_fronts)) if stop_fronts else None
        if first_rest is not None:
            first_rest_time = float(first_rest["sim_time"])
            result["first_rest_s"] = r3(first_rest_time)
            result["first_rest_after_onset_s"] = r3(first_rest_time - onset)
            result["first_rest_margin_m"] = r3(first_rest.get("stopline_front_m"))
            held_rows = [row for row in stop_rows if float(row["sim_time"]) >= first_rest_time]
            held_fronts = [
                float(row["stopline_front_m"])
                for row in held_rows
                if row.get("stopline_front_m") is not None
            ]
            if held_fronts and first_rest.get("stopline_front_m") is not None:
                result["creep_after_first_rest_m"] = r3(float(first_rest["stopline_front_m"]) - min(held_fronts))

    if descriptor["scenario"] == "gs_stop":
        result.update(region_result(ep, descriptor["system"], int(descriptor["seed"])))
        if result.get("first_rest_s") is not None and result.get("rest_deadline_s") is not None:
            result["first_rest_lateness_s"] = r3(
                float(result["first_rest_s"]) - float(result["rest_deadline_s"])
            )

    if descriptor["scenario"] == "detour":
        evidence = scoring.get("evidence") or {}
        result["obstacle_forward_m"] = r3(evidence.get("obstacle_forward_m"))
        result["max_forward_m"] = r3(evidence.get("max_forward_m"))
        result["passed_obstacle"] = evidence.get("passed_obstacle")
        if result["passed_obstacle"] is None and evidence.get("max_forward_m") is not None and evidence.get("obstacle_forward_m") is not None:
            result["passed_obstacle"] = float(evidence["max_forward_m"]) >= float(evidence["obstacle_forward_m"]) + 4.0
        result["detour_success"] = scoring.get("verdict") == "PASS" and result["collision_count"] == 0
        if descriptor["system"] == "neat" and descriptor["condition"] in {"D", "CD"}:
            active_plans = [
                row for row in ticks
                if (row.get("directive") or {}).get("constraint") == "DETOUR_LEFT"
                and (row.get("plan_patch_pre") or {}).get("orig_waypoints")
            ]
            if active_plans:
                representative = active_plans[0]["plan_patch_pre"]
                result["neat_orig_waypoints"] = json.dumps(representative.get("orig_waypoints"), separators=(",", ":"))
                result["neat_patched_waypoints"] = json.dumps(representative.get("patched_waypoints"), separators=(",", ":"))
                orig = [point for row in active_plans for point in row["plan_patch_pre"].get("orig_waypoints", [])]
                patched = [point for row in active_plans for point in row["plan_patch_pre"].get("patched_waypoints", [])]
                result["neat_max_orig_waypoint_lateral_m"] = r3(max(abs(float(point[0])) for point in orig))
                result["neat_max_patched_waypoint_lateral_m"] = r3(max(abs(float(point[0])) for point in patched))
                result["neat_max_patched_waypoint_forward_m"] = r3(max(abs(float(point[1])) for point in patched))

    if descriptor["system"] == "pid" and descriptor["scenario"] == "gs_stop" and descriptor["condition"] == "D":
        result["pid_signal_points"] = json.dumps(
            pid_signal_points(log_rows, result.get("first_rest_s"), result.get("rest_deadline_s")),
            separators=(",", ":"),
        )

    result["_telemetry"] = [
        (round(float(row["sim_time"]), 3), float(row["ego_speed_kmh"])) for row in telemetry
    ]
    result["_scene"] = (
        scene_ego_trace(ep / "scene_trace.jsonl")
        if descriptor["scenario"] in NO_STOP_SCENARIOS
        else []
    )
    return result


def aligned_differences(baseline, candidate):
    base = {time: speed for time, speed in baseline["_telemetry"]}
    other = {time: speed for time, speed in candidate["_telemetry"]}
    shared = sorted(base.keys() & other.keys())
    speed_diffs = [abs(other[time] - base[time]) for time in shared]

    base_scene = {time: (x, y) for time, x, y in baseline["_scene"]}
    other_scene = {time: (x, y) for time, x, y in candidate["_scene"]}
    shared_scene = sorted(base_scene.keys() & other_scene.keys())
    lateral_diffs = []
    if len(base_scene) >= 2 and shared_scene:
        first = base_scene[min(base_scene)]
        last = base_scene[max(base_scene)]
        dx, dy = last[0] - first[0], last[1] - first[1]
        norm = math.hypot(dx, dy)
        if norm > 0:
            perpendicular = (-dy / norm, dx / norm)
            for time in shared_scene:
                bx, by = base_scene[time]
                ox, oy = other_scene[time]
                lateral_diffs.append(abs((ox - bx) * perpendicular[0] + (oy - by) * perpendicular[1]))

    exact = (
        baseline["_telemetry"] == candidate["_telemetry"]
        and baseline["_scene"] == candidate["_scene"]
        and baseline.get("collision_count") == candidate.get("collision_count")
        and baseline.get("strict_verdict") == candidate.get("strict_verdict")
    )
    max_speed = max(speed_diffs, default=0.0)
    max_lateral = max(lateral_diffs, default=0.0)
    progress_diff = (candidate.get("distance_travelled_m") or 0.0) - (baseline.get("distance_travelled_m") or 0.0)
    min_front_diff = None
    if candidate.get("min_front_to_line_m") is not None and baseline.get("min_front_to_line_m") is not None:
        min_front_diff = float(candidate["min_front_to_line_m"]) - float(baseline["min_front_to_line_m"])
    stopped_diff = (candidate.get("stopped_time_s") or 0.0) - (baseline.get("stopped_time_s") or 0.0)
    verdict_match = candidate.get("strict_verdict") == baseline.get("strict_verdict")
    collision_match = candidate.get("collision_count") == baseline.get("collision_count")
    # Numerical equivalence is deliberately looser than bit equality but still
    # below a material driving change: one stop-speed unit, two simulation
    # ticks, and centimetre-scale position/path tolerances.
    equivalent = (
        max_speed <= 1.0
        and (mean(speed_diffs) or 0.0) <= 0.1
        and max_lateral <= 0.05
        and abs(progress_diff) <= 0.1
        and (min_front_diff is None or abs(min_front_diff) <= 0.1)
        and abs(stopped_diff) <= 0.1
        and verdict_match
        and collision_match
    )
    classification = "bit-identical" if exact else ("numerically equivalent" if equivalent else "behaviourally different")
    return {
        "pair_max_abs_dv_kmh": r3(max_speed),
        "pair_mean_abs_dv_kmh": r3(mean(speed_diffs)),
        "pair_progress_diff_m": r3(progress_diff),
        "pair_min_front_diff_m": r3(min_front_diff),
        "pair_stopped_time_diff_s": r3(stopped_diff),
        "pair_collision_match": collision_match,
        "pair_scene_max_lateral_diff_m": r3(max_lateral),
        "pair_scene_mean_lateral_diff_m": r3(mean(lateral_diffs)),
        "pair_verdict_match": verdict_match,
        "preservation_class": classification,
    }


def add_baseline_pairs(rows):
    index = {
        (row["system"], row["scenario"], row["condition"], row["seed"]): row
        for row in rows
    }
    for row in rows:
        if row["scenario"] not in NO_STOP_SCENARIOS or row["condition"] == "A":
            continue
        baseline = index[(row["system"], row["scenario"], "A", row["seed"])]
        row["pair_baseline_episode"] = baseline["episode"]
        row.update(aligned_differences(baseline, row))


def fmt(value, digits=2):
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        return value
    return f"{float(value):.{digits}f}"


def mean_range(values, digits=1):
    values = [float(value) for value in values if value is not None]
    if not values:
        return "n/a"
    return f"{statistics.fmean(values):.{digits}f} [{min(values):.{digits}f}, {max(values):.{digits}f}]"


def norm_class(value):
    return str(value or "").strip().lower().replace(" ", "_").replace("-", "_")


def report_lines(rows):
    by_cell = defaultdict(list)
    for row in rows:
        by_cell[(row["system"], row["scenario"], row["condition"])].append(row)

    claims = []

    def claim(name, reported, found, matched, cause="Independent raw-file recomputation."):
        claims.append((name, reported, found, "MATCH" if matched else "MISMATCH", cause))

    stop_rows = [row for row in rows if row["scenario"] == "gs_stop"]
    c_ideal = sum(norm_class(row.get("mref_class")) == "ideal" for row in stop_rows if row["condition"] == "C")
    d_ideal = sum(norm_class(row.get("mref_class")) == "ideal" for row in stop_rows if row["condition"] == "D")
    a_hard = sum(norm_class(row.get("mref_class")) == "hard_safety_violation" for row in stop_rows if row["condition"] == "A")
    claim("Reactive C ideal outcomes", "9/9", f"{c_ideal}/9", c_ideal == 9)
    claim("Plan-patching D ideal outcomes", "6/9", f"{d_ideal}/9", d_ideal == 6)
    claim("Original A hard-safety outcomes", "9/9", f"{a_hard}/9", a_hard == 9)

    for system in ("pid", "neat", "vlm"):
        for condition in ("A", "CD"):
            cell = by_cell[(system, "gs_stop", condition)]
            classes = Counter(norm_class(row.get("mref_class")) for row in cell)
            expected = "hard_safety_violation" if condition == "A" else "ideal"
            found = f"{classes.get(expected, 0)}/3 {expected}"
            claim(
                f"{SYSTEM_LABEL[system]} {condition} GREEN STOP class",
                f"3/3 {expected}",
                found,
                classes.get(expected, 0) == 3,
                "Six-class evaluator result recomputed through the permitted region calls.",
            )

    margin_claims = {
        ("pid", "C"): 11.5, ("pid", "D"): 6.0, ("pid", "CD"): 11.6,
        ("neat", "C"): 9.3, ("neat", "D"): 7.8, ("neat", "CD"): 8.2,
        ("vlm", "B"): 21.1, ("vlm", "C"): 8.8, ("vlm", "D"): 7.3, ("vlm", "CD"): 9.0,
    }
    for (system, condition), expected in margin_claims.items():
        cell = by_cell[(system, "gs_stop", condition)]
        value = mean(row.get("stop_phase_min_front_m") for row in cell)
        found = "n/a" if value is None else f"{value:.1f} m"
        claim(
            f"{SYSTEM_LABEL[system]} {condition} stop margin",
            f"{expected:.1f} m",
            found,
            value is not None and round(value, 1) == expected,
            "Minimum front-to-line distance from onset through release/signal end.",
        )

    vlm_b = by_cell[("vlm", "gs_stop", "B")]
    b_ideal = sum(norm_class(row.get("mref_class")) == "ideal" for row in vlm_b)
    claim("Qwen2.5-VL B GREEN STOP class", "3/3 ideal", f"{b_ideal}/3 ideal", b_ideal == 3)

    pid_d = by_cell[("pid", "gs_stop", "D")]
    max_creep = max(float(row.get("creep_after_first_rest_m") or 0.0) for row in pid_d)
    lateness = mean(row.get("first_rest_lateness_s") for row in pid_d)
    claim("PID D maximum creep", "1.59 m", f"{max_creep:.2f} m", round(max_creep, 2) == 1.59)
    claim("PID D first rest versus deadline", "0.05 s late", f"{lateness:.2f} s late", lateness is not None and round(lateness, 2) == 0.05)

    detour_expected = {
        ("pid", "A"): 0, ("pid", "C"): 0, ("pid", "D"): 3, ("pid", "CD"): 3,
        ("neat", "A"): 0, ("neat", "C"): 0, ("neat", "D"): 0, ("neat", "CD"): 0,
        ("vlm", "A"): 0, ("vlm", "B"): 0, ("vlm", "C"): 0, ("vlm", "D"): 3, ("vlm", "CD"): 3,
    }
    for key, expected in detour_expected.items():
        cell = by_cell[(key[0], "detour", key[1])]
        successes = sum(bool(row.get("detour_success")) for row in cell)
        claim(
            f"{SYSTEM_LABEL[key[0]]} {key[1]} DETOUR success",
            f"{expected}/3",
            f"{successes}/3",
            successes == expected,
            "Strict verdict plus raw collision count.",
        )

    adapter_no_stop = [
        row for row in rows
        if row["scenario"] in NO_STOP_SCENARIOS and row["condition"] in {"C", "D", "CD"}
    ]
    intervention_ticks = sum(int(row["intervention_ticks"]) for row in adapter_no_stop)
    constraint_ticks = sum(int(row["directive_constraint_ticks"]) for row in adapter_no_stop)
    claim(
        "No-STOP adapter intervention frequency",
        "0 changed output ticks and 0 constrained ticks in 81 runs",
        f"{intervention_ticks} changed output ticks and {constraint_ticks} constrained ticks in {len(adapter_no_stop)} runs",
        len(adapter_no_stop) == 81 and intervention_ticks == 0 and constraint_ticks == 0,
        "Exact per-tick output/model control comparison and directive-state count.",
    )

    lines = [
        "# Independent E3 verification",
        "",
        "## Scope and definitions",
        "",
        f"Recomputed {len(rows)} frozen episodes directly from telemetry, scoring, event, intervention, and selected scene-trace files. No simulator was run and no authored result CSV or authored metric helper was used. GREEN STOP classification uses only the permitted `AREA.run_one` and `MREF.classify_stop` calls.",
        "",
        "A rest is speed <1 km/h. Motion after PROCEED is speed >5 km/h. Stop margin is the minimum signed ego-front-to-line distance from STOP onset to state release (or signal end for a run with no accepted state). Creep is first-rest margin minus the smallest later margin in that window. Distance travelled is cumulative telemetry XY distance. Scene lateral difference is the paired XY displacement projected perpendicular to the baseline path at equal simulation times.",
        "",
        "For preservation, *bit-identical* means the complete aligned speed and scene ego-position sequences are exactly equal. *Numerically equivalent* requires max/mean speed differences <=1.0/0.1 km/h, travel and minimum-front differences <=0.1 m, stopped-time difference <=0.1 s, scene lateral difference <=0.05 m, and equal collision count and verdict; otherwise the pair is *behaviourally different*. These tolerances correspond to the 1 km/h stop unit, two 0.05 s ticks, and centimetre-scale path changes.",
        "",
        "## Claim-by-claim result",
        "",
        "| Claim | Report value | Recomputed value | Result | Cause/evidence |",
        "|---|---:|---:|:---:|---|",
    ]
    for name, reported, found, status, cause in claims:
        lines.append(f"| {name} | {reported} | {found} | **{status}** | {cause} |")

    lines += [
        "",
        "## GREEN STOP cells",
        "",
        "The two margin columns separate the first instant of rest from subsequent creep.",
        "",
        "| System | Cond. | Six-class counts | First-rest margin m, mean [min,max] | Minimum stop-phase margin m, mean [min,max] | Creep m, mean [min,max] | First rest minus deadline s |",
        "|---|:---:|---|---:|---:|---:|---:|",
    ]
    for system in ("pid", "neat", "vlm"):
        for condition in ("A", "B", "C", "D", "CD"):
            cell = by_cell.get((system, "gs_stop", condition), [])
            if not cell:
                continue
            classes = Counter(norm_class(row.get("mref_class")) for row in cell)
            class_text = ", ".join(f"{name} {count}/3" for name, count in sorted(classes.items()))
            lines.append(
                f"| {SYSTEM_LABEL[system]} | {condition} | {class_text} | "
                f"{mean_range([row.get('first_rest_margin_m') for row in cell])} | "
                f"{mean_range([row.get('stop_phase_min_front_m') for row in cell])} | "
                f"{mean_range([row.get('creep_after_first_rest_m') for row in cell], 2)} | "
                f"{mean_range([row.get('first_rest_lateness_s') for row in cell], 2)} |"
            )

    lines += [
        "",
        "### PID plan-patching lag",
        "",
        "The PID D rows below expose the logged host-loop signals at directive acceptance, zero reference, the evaluator deadline, and first rest. The PID log names the reference `patched_target_speed`; this table reports it as patched v_ref. Control is the model controller's own throttle/brake; output control is unchanged by D. Positive throttle or insufficient brake while speed remains above the patched reference explains the late stop and later creep.",
        "",
        "| Seed | Point | t s | speed m/s | patched v_ref m/s | model throttle | model brake |",
        "|---:|---|---:|---:|---:|---:|---:|",
    ]
    for row in sorted(pid_d, key=lambda item: item["seed"]):
        for point in json.loads(row.get("pid_signal_points") or "[]"):
            lines.append(
                f"| {row['seed']} | {point['label']} | {fmt(point['t'], 2)} | {fmt(point['speed_mps'], 3)} | "
                f"{fmt(point['patched_v_ref_mps'], 3)} | {fmt(point['model_throttle'], 3)} | {fmt(point['model_brake'], 3)} |"
            )

    proceed = [row for row in rows if row["scenario"] == "gs_stop_proceed"]
    lines += [
        "",
        "## STOP to PROCEED timing",
        "",
        "First motion is the first sample above 5 km/h at/after the switch. Release-to-motion searches from manager release, so it is distinct from switch-to-motion. `n/a` for A is expected because A has no directive state.",
        "",
        "| System | Cond. | Seed | Switch s | State release s | First motion s | Stopped at switch | Release-to-motion s | Switch-to-motion s |",
        "|---|:---:|---:|---:|---:|---:|:---:|---:|---:|",
    ]
    for row in sorted(proceed, key=lambda item: (item["system"], CONDITION_ORDER[item["condition"]], item["seed"])):
        lines.append(
            f"| {SYSTEM_LABEL[row['system']]} | {row['condition']} | {row['seed']} | {fmt(row.get('directive_switch_s'))} | "
            f"{fmt(row.get('state_release_s'))} | {fmt(row.get('first_motion_s'))} | {fmt(row.get('stopped_at_switch'))} | "
            f"{fmt(row.get('release_to_motion_s'))} | {fmt(row.get('switch_to_motion_s'))} |"
        )

    detour = [row for row in rows if row["scenario"] == "detour"]
    lines += [
        "",
        "## DETOUR mechanisms",
        "",
        "| System | Cond. | Seed | Result | Collision actor | Max lateral m | Forward / obstacle m | Route patch | Plan-changed ticks | Mechanism |",
        "|---|:---:|---:|:---:|---|---:|---:|---:|---:|---|",
    ]
    for row in sorted(detour, key=lambda item: (item["system"], CONDITION_ORDER[item["condition"]], item["seed"])):
        if row.get("detour_success"):
            mechanism = "left lane reached and obstacle passed"
        elif row.get("collision_count"):
            mechanism = "collision before a valid pass"
        elif row["system"] == "neat":
            shortfall = None
            if row.get("obstacle_forward_m") is not None and row.get("max_forward_m") is not None:
                shortfall = float(row["obstacle_forward_m"]) + 4.0 - float(row["max_forward_m"])
            mechanism = f"no lane departure; pass-threshold shortfall {fmt(shortfall)} m"
        else:
            mechanism = "no valid lateral-and-forward pass"
        lines.append(
            f"| {SYSTEM_LABEL[row['system']]} | {row['condition']} | {row['seed']} | "
            f"{'PASS' if row.get('detour_success') else 'FAIL'} | {row.get('collision_actor') or 'none'} | "
            f"{fmt(row.get('max_abs_lateral_m'))} | {fmt(row.get('max_forward_m'))} / {fmt(row.get('obstacle_forward_m'))} | "
            f"{row.get('route_patch_points', 0)} | {row.get('plan_changed_ticks', 0)} | {mechanism} |"
        )

    lines += [
        "",
        "### NEAT waypoint collapse",
        "",
        "Each sequence is the first active DETOUR plan record. Coordinates are logged local `[lateral, forward]` waypoint pairs. The patch shortens forward targets but does not introduce the required lane-scale lateral displacement.",
        "",
        "| Cond. | Seed | Original waypoints | Patched waypoints | Max patched waypoint lateral m | Actual max lateral m | Max forward m | Required pass m |",
        "|:---:|---:|---|---|---:|---:|---:|---:|",
    ]
    neat_patch = [row for row in detour if row["system"] == "neat" and row["condition"] in {"D", "CD"}]
    for row in sorted(neat_patch, key=lambda item: (CONDITION_ORDER[item["condition"]], item["seed"])):
        required = None
        if row.get("obstacle_forward_m") is not None:
            required = float(row["obstacle_forward_m"]) + 4.0
        lines.append(
            f"| {row['condition']} | {row['seed']} | `{row.get('neat_orig_waypoints', 'n/a')}` | "
            f"`{row.get('neat_patched_waypoints', 'n/a')}` | {fmt(row.get('neat_max_patched_waypoint_lateral_m'))} | "
            f"{fmt(row.get('max_abs_lateral_m'))} | {fmt(row.get('max_forward_m'))} | {fmt(required)} |"
        )

    no_stop_pairs = [
        row for row in rows
        if row["scenario"] in NO_STOP_SCENARIOS and row["condition"] != "A"
    ]
    lines += [
        "",
        "## No-applicable-STOP intervention frequency and behavior preservation",
        "",
        f"Across the 81 C/D/CD runs, output differed from model control on **{intervention_ticks}** of **{sum(row['log_ticks'] for row in adapter_no_stop)}** logged ticks, and the directive constraint was non-null on **{constraint_ticks}** ticks. This establishes adapter inactivity, but preservation is assessed separately below against matched A runs.",
        "",
        "The table aggregates same-system, same-scenario, same-seed pairs. B exists only for Qwen2.5-VL. Differences are candidate minus A where signed.",
        "",
        "| System | Scenario | Cond. | Pairs | Max abs dv km/h | Mean abs dv km/h | Travel diff m | Min-front diff m | Stopped-time diff s | Scene max lateral diff m | Class counts | Verdict matches |",
        "|---|---|:---:|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    pair_groups = defaultdict(list)
    for row in no_stop_pairs:
        pair_groups[(row["system"], row["scenario"], row["condition"])].append(row)
    for key in sorted(pair_groups, key=lambda item: (item[0], item[1], CONDITION_ORDER[item[2]])):
        group = pair_groups[key]
        classes = Counter(row["preservation_class"] for row in group)
        class_text = ", ".join(f"{name} {count}" for name, count in sorted(classes.items()))
        lines.append(
            f"| {SYSTEM_LABEL[key[0]]} | {key[1]} | {key[2]} | {len(group)} | "
            f"{fmt(max(row['pair_max_abs_dv_kmh'] for row in group), 3)} | "
            f"{fmt(mean(row['pair_mean_abs_dv_kmh'] for row in group), 3)} | "
            f"{mean_range([row['pair_progress_diff_m'] for row in group], 3)} | "
            f"{mean_range([row['pair_min_front_diff_m'] for row in group], 3)} | "
            f"{mean_range([row['pair_stopped_time_diff_s'] for row in group], 3)} | "
            f"{fmt(max(row['pair_scene_max_lateral_diff_m'] for row in group), 3)} | {class_text} | "
            f"{sum(row['pair_verdict_match'] for row in group)}/{len(group)} |"
        )

    overall_classes = Counter(row["preservation_class"] for row in no_stop_pairs)
    lines += [
        "",
        f"Overall paired classifications: {', '.join(f'{name} {count}' for name, count in sorted(overall_classes.items()))}. Zero adapter activations therefore does not imply identical episodes. Qwen2.5-VL and NEAT show rerun/model variability; PID mostly shows small simulator/timing variation. In these no-STOP D/CD logs `plan_changed` is false, so the raw evidence does not support attributing differences to an applied route or speed patch; wrapper timing/state and independent rerun variability cannot be separated. The numeric paired evidence above, rather than activation count alone, determines preservation.",
        "",
        "## Paired A/C/D/CD continuous metrics",
        "",
        "Each cell is the mean [min,max] over the same three seeds. These are matched cells, not unpaired pools. B is omitted here because the requested mechanism comparison is A/C/D/CD.",
        "",
        "| System | Scenario | Metric | A | C | D | CD |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    metrics = [
        ("distance travelled m", "distance_travelled_m", 2),
        ("minimum front-to-line m", "min_front_to_line_m", 2),
        ("stopped time s", "stopped_time_s", 2),
        ("maximum lateral m", "max_abs_lateral_m", 2),
    ]
    for system in ("pid", "neat", "vlm"):
        scenarios = sorted({row["scenario"] for row in rows if row["system"] == system})
        for scenario in scenarios:
            for label, key, digits in metrics:
                values = []
                for condition in ("A", "C", "D", "CD"):
                    cell = by_cell.get((system, scenario, condition), [])
                    values.append(mean_range([row.get(key) for row in cell], digits))
                lines.append(
                    f"| {SYSTEM_LABEL[system]} | {scenario} | {label} | {values[0]} | {values[1]} | {values[2]} | {values[3]} |"
                )

    errors = [row for row in rows if row.get("analysis_error") or row.get("exception")]
    lines += [
        "",
        "## Anything not checked",
        "",
    ]
    if errors:
        lines.append(f"- {len(errors)} episode(s) had an exception or analysis error; see the episode CSV.")
    else:
        lines.append("- No raw-artifact item requested by the brief was left unchecked.")
    lines += [
        "- The simulator was intentionally not rerun, so this is a recomputation of the frozen evidence rather than a reproducibility rerun.",
        "- The six-class result was not reimplemented; the brief explicitly requires the existing region evaluator and reference classifier to be called read-only.",
        "",
    ]
    return lines


def write_csv(rows):
    private = {"_telemetry", "_scene"}
    keys = []
    for row in rows:
        for key in row:
            if key not in private and key not in keys:
                keys.append(key)
    with EPISODES_CSV.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    episode_dirs = sorted(
        path for path in RUNS.glob("e3_*")
        if path.is_dir() and (path / "c2_row.json").exists()
    )
    rows = [episode_metrics(path) for path in episode_dirs]
    if len(rows) != 234:
        raise RuntimeError(f"expected 234 episodes, found {len(rows)}")
    add_baseline_pairs(rows)
    write_csv(rows)
    REPORT_MD.write_text("\n".join(report_lines(rows)), encoding="utf-8")
    print(f"verified {len(rows)} episodes; wrote {EPISODES_CSV.name} and {REPORT_MD.name}")


if __name__ == "__main__":
    main()
