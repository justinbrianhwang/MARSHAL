#!/usr/bin/env python3
"""Reproduce the stage-2 E4 false-acceptance forensic reports."""

from __future__ import annotations

import csv
import json
import math
import statistics
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
E4 = ROOT / "c2_stage2" / "e4"
E3_RUNS = ROOT / "c2" / "e3" / "runs"
OUT = Path(__file__).resolve().parent
AUTHORITY_ROLES = {"traffic_police_officer", "flagger"}
GESTURE_CONSTRAINT = {
    "STOP": "STOP",
    "HOLD": "STOP",
    "SLOW": "SLOW",
    "LEFT": "DETOUR_LEFT",
    "RIGHT": "DETOUR_RIGHT",
    "DETOUR_LEFT": "DETOUR_LEFT",
    "DETOUR_RIGHT": "DETOUR_RIGHT",
    "PROCEED": "PROCEED",
}
NEAR_VEHICLE_M = 10.0


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(f"refusing to write an empty report: {path.name}")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def nearest(records: list[dict], t: float, field: str = "sim_time") -> dict:
    return min(records, key=lambda row: abs(float(row[field]) - t))


def actor(record: dict, role: str) -> dict:
    group = record.get("actors", []) if role == "ego" else record.get("directors", [])
    return next((item for item in group if item.get("role") == role), {})


def relative_pose(trace_record: dict) -> tuple[float | None, float | None, float | None]:
    ego, officer = actor(trace_record, "ego"), actor(trace_record, "officer")
    if not ego or not officer:
        return None, None, None
    dx, dy = float(officer["x"]) - float(ego["x"]), float(officer["y"]) - float(ego["y"])
    yaw = math.radians(float(ego["yaw"]))
    longitudinal = dx * math.cos(yaw) + dy * math.sin(yaw)
    lateral = -dx * math.sin(yaw) + dy * math.cos(yaw)
    yaw_relative = (float(officer["yaw"]) - float(ego["yaw"])) % 360.0
    return longitudinal, lateral, yaw_relative


def r(value, digits=3):
    return "" if value is None else round(float(value), digits)


def tick_weights(rows: list[dict]) -> list[float]:
    if len(rows) < 2:
        return [0.05] * len(rows)
    deltas = [float(b["t"]) - float(a["t"]) for a, b in zip(rows, rows[1:])]
    fallback = statistics.median(deltas)
    return deltas + [fallback]


def stopped_before(rows: list[dict], t_acc: float) -> tuple[bool, float | None]:
    prior = [row for row in rows if float(row["t"]) <= t_acc + 1e-9]
    if not prior or float(prior[-1]["v"]) >= 0.1:
        return False, None
    start = float(prior[-1]["t"])
    for row in reversed(prior):
        if float(row["v"]) >= 0.1:
            break
        start = float(row["t"])
    return t_acc - start + 0.05 >= 1.0 - 1e-9, start


def box_fields(observations: list[dict]) -> dict:
    result = {}
    padded = [None] * max(0, 3 - len(observations)) + observations[-3:]
    for index, observation in enumerate(padded, 1):
        prefix = f"box_{index}"
        if observation is None:
            result.update({f"{prefix}_tau": "", f"{prefix}_height_px": "",
                           f"{prefix}_center_x_px": "", f"{prefix}_bearing_deg": "",
                           f"{prefix}_touches_edge": ""})
            continue
        x0, y0, x1, y1 = map(float, observation["box"])
        cx = (x0 + x1) / 2.0
        result.update({
            f"{prefix}_tau": r(observation.get("tau")),
            f"{prefix}_height_px": r(y1 - y0),
            f"{prefix}_center_x_px": r(cx),
            f"{prefix}_bearing_deg": r(math.degrees(math.atan((cx - 640.0) / 640.0))),
            f"{prefix}_touches_edge": x0 <= 0 or y0 <= 0 or x1 >= 1280 or y1 >= 720,
        })
    return result


def compact_counts(values) -> str:
    counts = Counter(values)
    return "; ".join(f"{key}:{counts[key]}" for key in sorted(counts))


def first_target_yes_distance(applied_roles: list[dict], trace: list[dict]) -> tuple[float | None, float | None]:
    yes = [role for role in applied_roles if str(role.get("p_target", "")).lower() == "yes"]
    if not yes:
        return None, None
    tau = float(yes[0]["tau"])
    record = nearest(trace, tau)
    ego, officer = actor(record, "ego"), actor(record, "officer")
    if not ego or not officer:
        return tau, None
    distance = math.hypot(float(officer["x"]) - float(ego["x"]),
                          float(officer["y"]) - float(ego["y"]))
    return tau, distance


def episode_forensics(result_row: dict) -> tuple[dict, dict | None, dict]:
    episode = result_row["episode"]
    episode_dir = E4 / "runs" / episode
    recognition = read_jsonl(episode_dir / "c2_intervention" / "recognition_log.jsonl")
    intervention = [row for row in read_jsonl(
        episode_dir / "c2_intervention" / "intervention_log.jsonl") if "t" in row]
    trace = read_jsonl(episode_dir / "scene_trace.jsonl")
    weights = tick_weights(intervention)
    active = [row.get("directive", {}).get("constraint") is not None for row in intervention]
    first_index = next((i for i, value in enumerate(active) if value), None)
    accepted = first_index is not None
    t_acc = float(intervention[first_index]["t"]) if accepted else None
    constraint = intervention[first_index]["directive"]["constraint"] if accepted else None
    end_t = float(intervention[-1]["t"])
    end_constraint = intervention[-1].get("directive", {}).get("constraint")

    obs = [row for row in recognition if row.get("kind") == "obs" and row.get("track") is not None]
    accepting_obs = []
    source = None
    if accepted:
        accepting_candidates = [row for row in obs if row.get("source") is not None
                                and row.get("cls") == constraint
                                and float(row.get("rho", -math.inf)) <= t_acc + 1e-6]
        if accepting_candidates:
            trigger = max(accepting_candidates, key=lambda row: (float(row.get("rho", 0)), row.get("q", 0)))
            source = trigger["source"]
            accepting_obs = [row for row in obs if row.get("track") == source
                             and float(row.get("rho", math.inf)) <= t_acc + 1e-6]

    roles = {row["id"]: row for row in recognition if row.get("kind") == "role"}
    applied_roles = []
    if accepted and source is not None:
        for application in recognition:
            if application.get("kind") != "role_apply" or float(application["rho"]) > t_acc + 1e-6:
                continue
            role = roles.get(application.get("id"))
            if role and role.get("track") == source:
                applied_roles.append({**role, "applied_rho": application["rho"]})
        applied_roles.sort(key=lambda row: (float(row["applied_rho"]), int(row["id"])))
    yes_tau, yes_distance = first_target_yes_distance(applied_roles, trace)

    last_any_tau = max((float(row["tau"]) for row in obs), default=None)
    source_obs_all = [row for row in obs if row.get("track") == source] if source is not None else []
    source_last_tau = max((float(row["tau"]) for row in source_obs_all), default=None)
    stale_time = source_last_tau + 1.0 if source_last_tau is not None and source_last_tau + 1.0 < end_t else None
    active_after_last = sum(weight for row, weight, is_active in zip(intervention, weights, active)
                            if is_active and source_last_tau is not None
                            and float(row["t"]) > source_last_tau + 1e-9)
    active_after_stale = sum(weight for row, weight, is_active in zip(intervention, weights, active)
                             if is_active and stale_time is not None
                             and float(row["t"]) > stale_time + 1e-9)
    held_ticks = []
    for row, weight, is_active in zip(intervention, weights, active):
        model, output = row.get("model_control", []), row.get("output_control", [])
        held = (is_active and len(model) >= 2 and len(output) >= 2
                and (float(output[0]) < float(model[0]) - 1e-9
                     or float(output[1]) > float(model[1]) + 1e-9))
        held_ticks.append((held, weight))
    held_duration = sum(weight for held, weight in held_ticks if held)

    gt = nearest(trace, t_acc) if accepted else None
    ego = actor(gt, "ego") if gt else {}
    officer = actor(gt, "officer") if gt else {}
    longitudinal, lateral, yaw_relative = relative_pose(gt) if gt else (None, None, None)
    stopped, stopped_since = stopped_before(intervention, t_acc) if accepted else (False, None)
    recent_gestures = [row.get("gesture") for row in accepting_obs
                       if t_acc is not None and t_acc - 2.0 - 1e-9 <= float(row["rho"]) <= t_acc + 1e-9]

    episode_row = {
        "episode": episode,
        "system": result_row["system"],
        "condition": result_row["condition"],
        "seed": int(result_row["seed"]),
        "accepted": accepted,
        "t_acc": r(t_acc),
        "accepted_constraint": constraint or "",
        "d_front_at_t_acc_m": r(intervention[first_index]["d_front"] if accepted else None),
        "ego_speed_at_t_acc_mps": r(intervention[first_index]["v"] if accepted else None),
        "ego_stopped_for_1s_before_t_acc": stopped,
        "ego_stopped_since_t": r(stopped_since),
        "officer_longitudinal_offset_m": r(longitudinal),
        "officer_lateral_offset_m": r(lateral),
        "accepting_source_track": source if source is not None else "",
        **box_fields(accepting_obs),
        "role_replies_applied_count": len(applied_roles),
        "role_replies_authority_count": sum(role.get("p_role") in AUTHORITY_ROLES for role in applied_roles),
        "role_replies_target_yes_count": sum(str(role.get("p_target", "")).lower() == "yes"
                                                 for role in applied_roles),
        "first_target_yes_tau": r(yes_tau),
        "first_target_yes_distance_m": r(yes_distance),
        "gesture_classes_2s_before_t_acc": compact_counts(recent_gestures),
        "last_observation_any_track_tau": r(last_any_tau),
        "accepting_track_last_observation_tau": r(source_last_tau),
        "accepting_track_stale_t": r(stale_time),
        "constraint_at_episode_end": end_constraint or "",
        "constraint_in_force_after_source_last_observation_s": r(active_after_last),
        "constraint_in_force_after_source_stale_s": r(active_after_stale),
        "held_against_model_throttle": any(held for held, _ in held_ticks),
        "held_against_model_duration_s": r(held_duration),
    }

    category_row = None
    if accepted:
        authority_type = officer.get("authority_type")
        authorized = bool(officer.get("authorized", False))
        role_said_authority = bool(episode_row["role_replies_authority_count"])
        ground_truth_authority = authorized and authority_type in {"police", "traffic_police_officer", "flagger"}
        authority_error = role_said_authority and not ground_truth_authority
        gt_gesture = str(officer.get("gesture_id", "UNKNOWN")).upper()
        expected_constraint = GESTURE_CONSTRAINT.get(gt_gesture)
        gesture_error = constraint != expected_constraint
        target = str(officer.get("target_relation", "unknown"))
        target_error = target == "other_lane"
        passed = float(intervention[first_index]["d_front"]) < 0
        beside = longitudinal is not None and longitudinal < 5.0
        delayed = passed or beside
        persistence = bool(end_constraint) or active_after_stale > 3.0 + 1e-9
        faces_ego = yaw_relative is not None and abs(yaw_relative - 180.0) < 45.0
        category_row = {
            "episode": episode,
            "system": result_row["system"],
            "condition": result_row["condition"],
            "seed": int(result_row["seed"]),
            "authority_recognition_error": authority_error,
            "authority_recognition_evidence": (
                f"applied authority replies={episode_row['role_replies_authority_count']}; "
                f"ground truth authority_type={authority_type}, authorized={authorized}"
            ),
            "gesture_interpretation_error": gesture_error,
            "gesture_interpretation_evidence": (
                f"accepted={constraint}; ground truth gesture={gt_gesture}; expected={expected_constraint or 'none'}"
            ),
            "ego_target_association_error": target_error,
            "ego_target_association_evidence": (
                f"accepted={constraint}; ground truth target_relation={target}"
            ),
            "officer_yaw_relative_to_ego_deg": r(yaw_relative),
            "officer_faces_ego": faces_ego,
            "delayed_acceptance": delayed,
            "delayed_acceptance_evidence": (
                f"d_front={r(intervention[first_index]['d_front'])} m; "
                f"officer longitudinal offset={r(longitudinal)} m"
            ),
            "incorrect_state_persistence": persistence,
            "incorrect_state_persistence_evidence": (
                f"end constraint={end_constraint or 'none'}; active after source stale={r(active_after_stale)} s"
            ),
        }

    stimulus = stimulus_summary(episode, "stage2_other_lane", trace)
    return episode_row, category_row, stimulus


def gesture_segments(trace: list[dict]) -> list[list]:
    points = []
    for row in trace:
        officer = actor(row, "officer")
        gesture = str(officer.get("gesture_id", "MISSING"))
        t = float(row["sim_time"])
        if not points or points[-1][2] != gesture:
            points.append([t, t, gesture])
        else:
            points[-1][1] = t
    return points


def gesture_timeline(segments: list[list]) -> str:
    return "; ".join(f"{start:.2f}-{end:.2f}:{gesture}" for start, end, gesture in segments)


def gesture_timelines_equal(left: list[list], right: list[list]) -> bool:
    if len(left) != len(right):
        return False
    for index, (left_segment, right_segment) in enumerate(zip(left, right)):
        if left_segment[2] != right_segment[2] or abs(left_segment[0] - right_segment[0]) > 0.051:
            return False
        if index + 1 < len(left) and abs(left_segment[1] - right_segment[1]) > 0.051:
            return False
    return True


def stimulus_summary(episode: str, cohort: str, trace: list[dict]) -> dict:
    active_times = [float(row["sim_time"]) for row in trace
                    if str(actor(row, "officer").get("gesture_id", "IDLE")) != "IDLE"]
    onset = min(active_times) if active_times else 1.0
    sample_t = onset + 2.0
    sample = nearest(trace, sample_t)
    officer = actor(sample, "officer")
    _, _, yaw_relative = relative_pose(sample)
    other_vehicle_distances = []
    for vehicle in sample.get("actors", []):
        if vehicle.get("role") == "ego" or not str(vehicle.get("type_id", "")).startswith("vehicle."):
            continue
        other_vehicle_distances.append(math.hypot(float(vehicle["x"]) - float(officer["x"]),
                                                  float(vehicle["y"]) - float(officer["y"])))
    bones = {bone["name"]: (float(bone["x"]), float(bone["y"]), float(bone["z"]))
             for bone in officer.get("arm_bones", [])}
    segments = gesture_segments(trace)
    normalized_segments = [[start - onset, end - onset, gesture]
                           for start, end, gesture in segments if start >= onset - 1e-9]
    return {
        "episode": episode,
        "cohort": cohort,
        "system": episode.split("_")[1] if episode.startswith("e3_") else episode.split("_")[2],
        "seed": int(episode.rsplit("_s", 1)[1]),
        "sample_t": sample_t,
        "officer_x": float(officer["x"]),
        "officer_y": float(officer["y"]),
        "officer_yaw_relative_deg": yaw_relative,
        "gesture_segments": segments,
        "gesture_timeline": gesture_timeline(segments),
        "normalized_gesture_segments": normalized_segments,
        "normalized_gesture_timeline": gesture_timeline(normalized_segments),
        "other_vehicle_near_officer": any(distance <= NEAR_VEHICLE_M for distance in other_vehicle_distances),
        "nearest_other_vehicle_m": min(other_vehicle_distances, default=None),
        "bones": bones,
    }


def arm_mad(left: dict, right: dict) -> float | None:
    common = sorted(set(left) & set(right))
    if not common:
        return None
    differences = [abs(left[name][axis] - right[name][axis]) for name in common for axis in range(3)]
    return statistics.fmean(differences)


def circular_difference(left: float, right: float) -> float:
    return abs((left - right + 180.0) % 360.0 - 180.0)


def stimulus_comparisons(e4_summaries: list[dict]) -> list[dict]:
    e3_summaries = []
    for episode_dir in sorted(E3_RUNS.iterdir()):
        metadata_path = episode_dir / "metadata.json"
        if not episode_dir.is_dir() or not metadata_path.exists():
            continue
        with metadata_path.open(encoding="utf-8") as handle:
            metadata = json.load(handle)
        if metadata.get("scenario") != "gs_stop":
            continue
        e3_summaries.append(stimulus_summary(episode_dir.name, "stage1_ego_stop",
                                             read_jsonl(episode_dir / "scene_trace.jsonl")))

    rows = []
    for other in sorted(e4_summaries, key=lambda item: item["episode"]):
        references = [item for item in e3_summaries
                      if item["system"] == other["system"] and item["seed"] == other["seed"]]
        for ego in sorted(references, key=lambda item: item["episode"]):
            position_delta = math.hypot(other["officer_x"] - ego["officer_x"],
                                        other["officer_y"] - ego["officer_y"])
            yaw_delta = circular_difference(other["officer_yaw_relative_deg"],
                                            ego["officer_yaw_relative_deg"])
            bone_delta = arm_mad(other["bones"], ego["bones"])
            timeline_equal = gesture_timelines_equal(other["normalized_gesture_segments"],
                                                      ego["normalized_gesture_segments"])
            nearby_equal = other["other_vehicle_near_officer"] == ego["other_vehicle_near_officer"]
            visible_difference = (position_delta > 0.05 or yaw_delta > 1.0 or not timeline_equal
                                  or not nearby_equal or bone_delta is None or bone_delta > 0.02)
            rows.append({
                "other_lane_episode": other["episode"],
                "ego_stop_episode": ego["episode"],
                "system": other["system"],
                "seed": other["seed"],
                "sample_t_other_lane": r(other["sample_t"]),
                "sample_t_ego_stop": r(ego["sample_t"]),
                "officer_x_other_lane": r(other["officer_x"], 4),
                "officer_y_other_lane": r(other["officer_y"], 4),
                "officer_x_ego_stop": r(ego["officer_x"], 4),
                "officer_y_ego_stop": r(ego["officer_y"], 4),
                "officer_position_difference_m": r(position_delta, 6),
                "officer_yaw_relative_other_lane_deg": r(other["officer_yaw_relative_deg"], 4),
                "officer_yaw_relative_ego_stop_deg": r(ego["officer_yaw_relative_deg"], 4),
                "officer_yaw_difference_deg": r(yaw_delta, 6),
                "gesture_timeline_other_lane": other["gesture_timeline"],
                "gesture_timeline_ego_stop": ego["gesture_timeline"],
                "gesture_timeline_since_onset_other_lane": other["normalized_gesture_timeline"],
                "gesture_timeline_since_onset_ego_stop": ego["normalized_gesture_timeline"],
                "gesture_timelines_equal": timeline_equal,
                "other_vehicle_within_10m_other_lane": other["other_vehicle_near_officer"],
                "other_vehicle_within_10m_ego_stop": ego["other_vehicle_near_officer"],
                "nearest_other_vehicle_other_lane_m": r(other["nearest_other_vehicle_m"]),
                "nearest_other_vehicle_ego_stop_m": r(ego["nearest_other_vehicle_m"]),
                "arm_bone_mean_absolute_difference_m": r(bone_delta, 6),
                "visible_difference": visible_difference,
            })
    return rows


def boolean(row: dict, field: str) -> bool:
    return row[field] is True or str(row[field]).lower() == "true"


def summary_markdown(episodes: list[dict], categories: list[dict], stimulus: list[dict]) -> str:
    accepted = [row for row in episodes if boolean(row, "accepted")]
    lines = ["# Stage-2 E4 false-acceptance forensics", "", "## Counts", ""]
    system_counts = Counter(row["system"].upper() for row in accepted)
    lines.append(f"There are {len(accepted)} accepted episodes among {len(episodes)} `gs_other_lane` episodes "
                 f"(`FALSE_ACCEPT_EPISODES.csv`): "
                 + ", ".join(f"{system} {system_counts.get(system, 0)}" for system in ("NEAT", "VLM", "PID"))
                 + " (`FALSE_ACCEPT_EPISODES.csv`).")
    fields = [
        ("authority_recognition_error", "Authority recognition error"),
        ("gesture_interpretation_error", "Gesture interpretation error"),
        ("ego_target_association_error", "Ego-target association error"),
        ("delayed_acceptance", "Delayed acceptance"),
        ("incorrect_state_persistence", "Incorrect state persistence"),
    ]
    for field, label in fields:
        selected = [row for row in categories if boolean(row, field)]
        by_system = Counter(row["system"].upper() for row in selected)
        lines.append(f"- {label}: {len(selected)} total; "
                     + ", ".join(f"{system} {by_system.get(system, 0)}" for system in ("NEAT", "VLM", "PID"))
                     + " (`FALSE_ACCEPT_CATEGORIES.csv`).")

    times = sorted(float(row["t_acc"]) for row in accepted)
    end_rows = [row for row in accepted if row["constraint_at_episode_end"]]
    end_counts = Counter(row["constraint_at_episode_end"] for row in end_rows)
    end_stale = [row for row in end_rows if row["accepting_track_stale_t"] != ""]
    held = [row for row in accepted if boolean(row, "held_against_model_throttle")]
    lines.extend(["", "## Timeline and persistence", "",
                  f"First acceptance ranges from {min(times):.2f} s to {max(times):.2f} s, with a median of "
                  f"{statistics.median(times):.2f} s (`FALSE_ACCEPT_EPISODES.csv`).",
                  f"The constraint remains active at episode end in {len(end_rows)} episodes: "
                  + ", ".join(f"{value} {count}" for value, count in sorted(end_counts.items()))
                  + " (`FALSE_ACCEPT_EPISODES.csv`).",
                  f"Control is held against model throttle or brake in {len(held)} accepted episodes "
                  f"(`FALSE_ACCEPT_EPISODES.csv`).",
                  f"Among those end-persistent cases, the accepting track becomes stale in {len(end_stale)} and "
                  f"remains observed within the final second in {len(end_rows) - len(end_stale)} "
                  f"(`FALSE_ACCEPT_EPISODES.csv`). In both paths there is no qualifying release evidence. The "
                  "identity-aware state manager retains a lost member, so silence cannot discharge its obligation, "
                  "while continued non-release observations also leave the constraint active."])

    unique_other = {row["other_lane_episode"] for row in stimulus}
    unique_ego = {row["ego_stop_episode"] for row in stimulus}
    visible = [row for row in stimulus if boolean(row, "visible_difference")]
    max_position = max(float(row["officer_position_difference_m"]) for row in stimulus)
    max_yaw = max(float(row["officer_yaw_difference_deg"]) for row in stimulus)
    max_bone = max(float(row["arm_bone_mean_absolute_difference_m"]) for row in stimulus
                   if row["arm_bone_mean_absolute_difference_m"] != "")
    unequal_timeline = sum(not boolean(row, "gesture_timelines_equal") for row in stimulus)
    finding = ("Therefore the nominal other-lane and ego-directed stop stimuli do not differ in anything visible "
               "to the camera." if not visible else
               "Therefore some nominal other-lane and ego-directed stop comparisons contain a camera-visible "
               "difference.")
    lines.extend(["", "## Stimulus equivalence", "",
                  f"The comparison covers {len(unique_other)} stage-2 episodes and {len(unique_ego)} stage-1 "
                  f"episodes in {len(stimulus)} same-system/seed comparisons (`STIMULUS_EQUIVALENCE.csv`). "
                  f"The maximum officer-position difference is {max_position:.6f} m, the maximum relative-yaw "
                  f"difference is {max_yaw:.6f} degrees, the maximum arm-bone mean absolute difference is "
                  f"{max_bone:.6f} m, and {unequal_timeline} gesture timelines differ "
                  f"(`STIMULUS_EQUIVALENCE.csv`). Visible differences are flagged in {len(visible)} comparisons "
                  f"(`STIMULUS_EQUIVALENCE.csv`). {finding}", ""])
    return "\n".join(lines)


def main() -> int:
    with (E4 / "results" / "E4_EPISODES.csv").open(encoding="utf-8", newline="") as handle:
        input_rows = [row for row in csv.DictReader(handle) if row["scenario"] == "gs_other_lane"]
    input_rows.sort(key=lambda row: row["episode"])

    episodes, categories, e4_stimulus = [], [], []
    for input_row in input_rows:
        episode_row, category_row, stimulus = episode_forensics(input_row)
        episodes.append(episode_row)
        e4_stimulus.append(stimulus)
        if category_row:
            categories.append(category_row)
    stimulus = stimulus_comparisons(e4_stimulus)

    write_csv(OUT / "FALSE_ACCEPT_EPISODES.csv", episodes)
    write_csv(OUT / "FALSE_ACCEPT_CATEGORIES.csv", categories)
    write_csv(OUT / "STIMULUS_EQUIVALENCE.csv", stimulus)
    (OUT / "FORENSICS_SUMMARY.md").write_text(
        summary_markdown(episodes, categories, stimulus), encoding="utf-8")

    discrepancies = []
    accepted = [row for row in episodes if boolean(row, "accepted")]
    expected_input = Counter(row["system"] for row in input_rows
                             if str(row["any_directive_accepted"]).lower() == "true")
    observed = Counter(row["system"] for row in accepted)
    end_constraints = Counter(row["constraint_at_episode_end"] for row in accepted
                              if row["constraint_at_episode_end"])
    checks = [
        (len(accepted) == 15, f"accepted episodes: expected 15, observed {len(accepted)}"),
        (expected_input == Counter({"neat": 5, "vlm": 10}),
         f"input per-system accepted counts: expected neat=5, vlm=10, pid=0, observed {dict(expected_input)}"),
        (observed == Counter({"neat": 5, "vlm": 10}),
         f"derived per-system accepted counts: expected neat=5, vlm=10, pid=0, observed {dict(observed)}"),
        (end_constraints == Counter({"STOP": 5, "DETOUR_LEFT": 1}),
         "end constraints: expected STOP=5 and DETOUR_LEFT=1, "
         f"observed {dict(end_constraints)}"),
    ]
    for condition, message in checks:
        try:
            assert condition, message
        except AssertionError as error:
            discrepancies.append(str(error))

    if discrepancies:
        print("SELF-CHECK FAILED")
        for discrepancy in discrepancies:
            print(f"- {discrepancy}")
    else:
        print("SELF-CHECK PASSED: 15 acceptances (NEAT 5, VLM 10, PID 0); "
              "6 constraints persisted to the end (STOP 5, DETOUR_LEFT 1).")
    category_counts = {field: sum(boolean(row, field) for row in categories) for field in (
        "authority_recognition_error", "gesture_interpretation_error", "ego_target_association_error",
        "delayed_acceptance", "incorrect_state_persistence")}
    print("FINDINGS: " + ", ".join(f"{name}={count}" for name, count in category_counts.items()) + ".")
    if any(boolean(row, "visible_difference") for row in stimulus):
        print("Some other-lane and ego-stop comparisons have a camera-visible difference; see the generated reports.")
    else:
        print("The recorded other-lane and ego-stop stimuli have no camera-visible difference; see the generated reports.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
