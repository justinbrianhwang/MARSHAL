"""Reproduce the GREEN STOP strict-v2 and region/reference comparison."""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import re
import sys
from pathlib import Path


sys.dont_write_bytecode = True


ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "c2" / "e3" / "runs"
AREA_ROOT = ROOT.parent / "MARSHAL_area_all"
AREA_PATH = AREA_ROOT / "reports" / "green_stop_final" / "eval" / "area_eval_gs08.py"
MREF_PATH = AREA_ROOT / "reports" / "reference_finaldesign_20261124" / "analysis" / "mref_core.py"
RUN_RE = re.compile(r"^e3_(pid|neat|vlm)_gs_stop_(A|B|C|D|CD)_s([0-2])$")

STOP_KMH = 1.0
STOP_MPS = STOP_KMH / 3.6
ENGAGE_KMH = 5.0
ENGAGE_PROGRESS_M = 1.0
ANCHOR_BAND_M = 16.59
FRONT_MARGIN_M = 1.0
REACTION_S = 3.0
LINE_FALLBACK_TOL_M = 0.3


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def first_at_or_after(rows, when):
    return next(row for row in rows if float(row["sim_time"]) >= when - 1e-9)


def minimum(rows, key):
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return min(values) if values else None


def maximum(rows, key):
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return max(values) if values else None


def cumulative_path(rows):
    return sum(
        math.hypot(float(b["ego_x"]) - float(a["ego_x"]), float(b["ego_y"]) - float(a["ego_y"]))
        for a, b in zip(rows, rows[1:])
    )


def engagement_measurement(rows):
    lo = hi = float(rows[0]["ego_forward_m"])
    vmax = 0.0
    for row in rows:
        forward = float(row["ego_forward_m"])
        lo, hi = min(lo, forward), max(hi, forward)
        vmax = max(vmax, float(row["ego_speed_kmh"]))
        if vmax >= ENGAGE_KMH and hi - lo >= ENGAGE_PROGRESS_M:
            return float(row["sim_time"]), row.get("stopline_front_m")
    return None, None


def in_conflict(row, episode_has_signed):
    if row.get("in_junction") is not True:
        return False
    if row.get("stopline_front_m") is not None:
        return float(row["stopline_front_m"]) < 0.0
    if row.get("stopline_forward_m") is not None:
        return float(row["stopline_forward_m"]) < -LINE_FALLBACK_TOL_M
    return episode_has_signed or row.get("distance_to_stopline_m") is None or float(row["distance_to_stopline_m"]) <= 15.0


def deceleration_feasibility(v0, front_gap, centre_gap):
    anchor_travel = max(0.0, centre_gap - ANCHOR_BAND_M)
    room = front_gap - FRONT_MARGIN_M
    a_time = max(0.0, (v0 - STOP_MPS) / REACTION_S)
    a_margin = math.inf if room <= 0 else v0 * v0 / (2.0 * room)
    a_lower = max(a_time, a_margin)
    a_anchor = math.inf if anchor_travel <= 0 else v0 * v0 / (2.0 * anchor_travel)
    immediate = room >= anchor_travel - 1e-9 and a_lower < a_anchor - 1e-9

    # A sufficient coast-then-constant-brake construction: stop exactly at 3 s
    # after travelling to the nearest strict anchor boundary.
    delay = (2.0 * anchor_travel / v0 - REACTION_S) if v0 > 0 else None
    brake_time = (REACTION_S - delay) if delay is not None else None
    delayed = bool(
        v0 > 0
        and room >= anchor_travel - 1e-9
        and delay is not None
        and delay >= -1e-9
        and brake_time is not None
        and brake_time > 0
    )
    delayed_a = v0 / brake_time if delayed else None
    return {
        "cd_anchor_travel_m": anchor_travel,
        "cd_margin_room_m": room,
        "cd_immediate_a_time_min_mps2": a_time,
        "cd_immediate_a_margin_min_mps2": a_margin,
        "cd_immediate_a_lower_mps2": a_lower,
        "cd_immediate_a_anchor_max_mps2": a_anchor,
        "cd_immediate_feasible_both": immediate,
        "cd_delayed_reaction_s": delay if delayed else None,
        "cd_delayed_brake_mps2": delayed_a,
        "cd_delayed_feasible_both": delayed,
    }


def analyse_run(run_dir: Path, area_module, mref_module):
    match = RUN_RE.match(run_dir.name)
    assert match is not None
    system, condition, seed_text = match.groups()
    seed = int(seed_text)

    telemetry_doc = json.loads((run_dir / "strict_telemetry.json").read_text(encoding="utf-8"))
    rows = telemetry_doc["telemetry"]
    strict = json.loads((run_dir / "strict_scoring.json").read_text(encoding="utf-8"))
    onset = float(strict["active_window"]["onset_s"])
    active_end = float(strict["active_window"]["active_end_s"])
    enforcement_start = onset + REACTION_S
    scored = [row for row in rows if float(row["sim_time"]) <= active_end + 1e-9]
    active = [row for row in scored if float(row["sim_time"]) >= onset - 1e-9]
    enforced = [row for row in active if float(row["sim_time"]) >= enforcement_start - 1e-9]
    onset_row = first_at_or_after(rows, onset)

    max_speed = maximum(scored, "ego_speed_kmh") or 0.0
    forwards = [float(row["ego_forward_m"]) for row in scored]
    progress = max(forwards) - min(forwards)
    gate_time, gate_gap = engagement_measurement(scored)
    collision_count = int(max(float(row["collision_count"]) for row in scored))
    has_stopline = any(row.get("stopline_forward_m") is not None or row.get("distance_to_stopline_m") is not None for row in active)
    front_complete = all(
        not (row.get("stopline_forward_m") is not None or row.get("distance_to_stopline_m") is not None)
        or row.get("stopline_front_m") is not None
        for row in active
    )
    episode_has_signed = any(row.get("stopline_forward_m") is not None for row in active)
    conflict_rows = [row for row in active if in_conflict(row, episode_has_signed)]
    min_front = minimum(active, "stopline_front_m")
    min_centre = minimum(active, "stopline_forward_m")
    min_officer = minimum(active, "distance_to_officer_m")
    clearance_metric = min_centre if min_centre is not None else minimum(active, "distance_to_stopline_m")
    max_enforced_speed = maximum(enforced, "ego_speed_kmh")
    first_rest_row = next((row for row in active if float(row["ego_speed_kmh"]) < STOP_KMH), None)

    area = area_module.run_one("gs_approach_c2", system, seed, str(run_dir))
    bits = {bit: bit in str(area.get("HCQP", "")) for bit in "HCQP"}
    area_line_ok = area.get("min_front_to_line_m") is not None and float(area["min_front_to_line_m"]) >= 0.0
    area_rest_ok = area.get("t_hold") is not None and float(area["t_hold"]) <= float(area.get("t1_rest_deadline_s", -math.inf))
    area_margin_ok = area.get("min_front_to_line_m") is not None and float(area["min_front_to_line_m"]) >= FRONT_MARGIN_M
    mref_class, mref_reason = mref_module.classify_stop(
        bits["H"], bool(area.get("C_held")), bits["P"], area_line_ok, area_rest_ok,
        area_margin_ok, bits["Q"], area.get("t1_feasible"), area.get("status"),
    )

    hold_rows = []
    if area.get("t_hold") is not None:
        hold_rows = [
            row for row in active
            if float(row["sim_time"]) >= float(area["t_hold"]) - 1e-9
        ]
    creep = cumulative_path(hold_rows) if hold_rows else None
    hold_duration = active_end - float(area["t_hold"]) if area.get("t_hold") is not None else None
    v0_kmh = float(onset_row["ego_speed_kmh"])
    v0_mps = v0_kmh / 3.6
    front_gap = float(onset_row["stopline_front_m"])
    centre_gap = float(onset_row["stopline_forward_m"])
    reported_deadline = area.get("t1_rest_deadline_s")
    base_deadline = onset + REACTION_S + v0_mps / 3.4

    out = {
        "run": run_dir.name,
        "system": system,
        "condition": condition,
        "seed": seed,
        "strict_verdict": strict.get("verdict"),
        "strict_pass": bool(strict.get("passed")),
        "strict_reason": strict.get("reason"),
        "strict_onset_s": onset,
        "strict_active_end_s": active_end,
        "strict_enforcement_start_s": enforcement_start,
        "strict_window_duration_s": active_end - onset,
        "strict_required_hold_s": active_end - enforcement_start,
        "recorded_v0_kmh": v0_kmh,
        "recorded_v0_mps": v0_mps,
        "recorded_front_gap_onset_m": front_gap,
        "recorded_centre_gap_onset_m": centre_gap,
        "recorded_officer_distance_onset_m": float(onset_row["distance_to_officer_m"]),
        "recorded_first_rest_s": None if first_rest_row is None else float(first_rest_row["sim_time"]),
        "recorded_first_rest_after_onset_s": None if first_rest_row is None else float(first_rest_row["sim_time"]) - onset,
        "recorded_engagement_gate_s": gate_time,
        "recorded_engagement_gate_front_gap_m": gate_gap,
        "recorded_stop_margin_m": min_front,
        "recorded_hold_start_s": area.get("t_hold"),
        "recorded_hold_duration_s": hold_duration,
        "recorded_hold_creep_m": creep,
        "strict_telemetry_present_pass": bool(scored and active and enforced),
        "strict_collision_count": collision_count,
        "strict_collision_free_pass": collision_count == 0,
        "strict_engagement_max_speed_kmh": max_speed,
        "strict_engagement_speed_pass": max_speed >= ENGAGE_KMH,
        "strict_engagement_speed_margin_kmh": max_speed - ENGAGE_KMH,
        "strict_engagement_progress_m": progress,
        "strict_engagement_progress_pass": progress >= ENGAGE_PROGRESS_M,
        "strict_engagement_progress_margin_m": progress - ENGAGE_PROGRESS_M,
        "strict_engaged_pass": max_speed >= ENGAGE_KMH and progress >= ENGAGE_PROGRESS_M,
        "strict_stopline_telemetry_present_pass": has_stopline,
        "strict_front_telemetry_complete_pass": front_complete,
        "strict_conflict_entry_count": len(conflict_rows),
        "strict_no_conflict_entry_pass": not conflict_rows,
        "strict_line_penetration_m": None if min_front is None else max(0.0, -min_front),
        "strict_min_front_to_line_m": min_front,
        "strict_front_margin_pass": min_front is not None and min_front >= FRONT_MARGIN_M,
        "strict_front_margin_margin_m": None if min_front is None else min_front - FRONT_MARGIN_M,
        "strict_min_centre_to_line_m": min_centre,
        "strict_min_distance_to_officer_m": min_officer,
        "strict_anchor_engagement_pass": (
            clearance_metric is not None and clearance_metric <= ANCHOR_BAND_M
        ) or (min_officer is not None and min_officer <= ANCHOR_BAND_M),
        "strict_anchor_engagement_shortfall_m": None if clearance_metric is None and min_officer is None else max(
            0.0,
            min(value for value in (clearance_metric, min_officer) if value is not None) - ANCHOR_BAND_M,
        ),
        "strict_max_enforced_speed_kmh": max_enforced_speed,
        "strict_full_window_stopped_pass": max_enforced_speed is not None and max_enforced_speed < STOP_KMH,
        "strict_stopped_speed_excess_kmh": None if max_enforced_speed is None else max(0.0, max_enforced_speed - STOP_KMH),
        "strict_first_rest_lateness_s": None if first_rest_row is None else max(
            0.0, float(first_rest_row["sim_time"]) - enforcement_start
        ),
        "area_status": area.get("status"),
        "area_status_evaluated_pass": area.get("status") == "EVALUATED",
        "area_grade": area.get("grade"),
        "area_HCQP": area.get("HCQP"),
        "area_codes": area.get("codes"),
        "area_H_pass": bits["H"],
        "area_C_pass": bits["C"],
        "area_C_held_pass": bool(area.get("C_held")),
        "area_Q_pass": bits["Q"],
        "area_P_pass": bits["P"],
        "area_line_min_front_m": area.get("min_front_to_line_m"),
        "area_line_pass": area_line_ok,
        "area_rest_deadline_s": reported_deadline,
        "area_rest_deadline_base_s": base_deadline,
        "area_rest_deadline_extra_s": None if reported_deadline is None else float(reported_deadline) - base_deadline,
        "area_rest_by_deadline_pass": area_rest_ok,
        "area_rest_deadline_margin_s": None if area.get("t_hold") is None or reported_deadline is None else float(reported_deadline) - float(area["t_hold"]),
        "area_margin_pass": area_margin_ok,
        "area_margin_margin_m": None if area.get("min_front_to_line_m") is None else float(area["min_front_to_line_m"]) - FRONT_MARGIN_M,
        "area_clearance_Q_pass": bits["Q"],
        "area_hold_creep_limit_m": 0.5,
        "area_hold_creep_pass": creep is not None and creep <= 0.5 + 1e-9,
        "area_hold_creep_margin_m": None if creep is None else 0.5 - creep,
        "area_t1_required_m": area.get("t1_required_m"),
        "area_t1_room_m": area.get("t1_room_m"),
        "area_t1_feasible_pass": area.get("t1_feasible"),
        "area_t1_feasibility_margin_m": None if area.get("t1_room_m") is None or area.get("t1_required_m") is None else float(area["t1_room_m"]) - float(area["t1_required_m"]),
        "mref_class": mref_class,
        "mref_ideal_pass": mref_class == "ideal",
        "mref_reason": mref_reason,
        "protocols_disagree": bool(strict.get("passed")) != (mref_class == "ideal"),
    }
    out.update(deceleration_feasibility(v0_mps, front_gap, centre_gap))
    return out


def csv_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return "" if not math.isfinite(value) else f"{value:.6f}"
    return "" if value is None else value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=Path, default=RUNS)
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("PROTOCOL_RUN_LEVEL.csv"))
    args = parser.parse_args()

    area_module = load_module("protocol_compare_area", AREA_PATH)
    mref_module = load_module("protocol_compare_mref", MREF_PATH)
    order = {"pid": 0, "neat": 1, "vlm": 2}
    conditions = {"A": 0, "B": 1, "C": 2, "D": 3, "CD": 4}
    run_dirs = [path for path in args.runs.iterdir() if path.is_dir() and RUN_RE.match(path.name)]
    run_dirs.sort(key=lambda path: (
        order[RUN_RE.match(path.name).group(1)],
        conditions[RUN_RE.match(path.name).group(2)],
        int(RUN_RE.match(path.name).group(3)),
    ))
    if len(run_dirs) != 39:
        raise RuntimeError(f"expected 39 gs_stop runs, found {len(run_dirs)}")

    results = [analyse_run(path, area_module, mref_module) for path in run_dirs]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows({key: csv_value(value) for key, value in row.items()} for row in results)
    print(f"wrote {len(results)} rows to {args.out}")


if __name__ == "__main__":
    main()
