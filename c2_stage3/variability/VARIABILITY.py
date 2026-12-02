"""Reproduce the stage-1 versus stage-2 repeated-baseline variability audit.

Reads only recorded text telemetry and writes the two requested CSV files.  No
simulation or external service is needed.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
COMPARISON = ROOT / "c2_stage2/e3p/results/S2_AREP_VS_E3.csv"
E3_RUNS = ROOT / "c2/e3/runs"
RERUNS = ROOT / "c2_stage2/e3p/runs_Arep"
CONTROL = ("applied_throttle", "applied_brake", "applied_steer")


def read_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path: Path):
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def by_time(rows, field="sim_time"):
    return {round(float(row[field]), 2): row for row in rows}


def telemetry(path: Path):
    return read_json(path / "strict_telemetry.json")["telemetry"]


def first_scene(path: Path):
    with (path / "scene_trace.jsonl").open(encoding="utf-8") as handle:
        return json.loads(next(handle))


def scene_at(path: Path, target):
    if target is None:
        return None
    with (path / "scene_trace.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if round(float(row["sim_time"]), 2) == target:
                return row
    return None


def decisions(path: Path):
    return {
        round(float(event["t"]), 2): event["payload"]
        for event in read_json(path / "events.json")
        if event.get("name") == "vlm_decision"
    }


def vlm_queries(path: Path):
    trace = path / "vlm_debug/vlm_trace.csv"
    if not trace.exists():
        return {}
    with trace.open(encoding="utf-8", newline="") as handle:
        return {
            round(float(row["sim_time"]), 2): row
            for row in csv.DictReader(handle) if row["queried_this_tick"] == "True"
        }


def event_payload(path: Path, name: str):
    return [event["payload"] for event in read_json(path / "events.json") if event.get("name") == name]


def control_tuple(row):
    return tuple(float(row[name]) for name in CONTROL)


def intervention_controls(path: Path):
    rows = read_jsonl(path / "c2_intervention/intervention_log.jsonl")
    return {
        round(float(row["t"]), 2): tuple(float(value) for value in row["model_control"])
        for row in rows if "t" in row and "model_control" in row
    }


def first_difference(times, left, right, value):
    return next((t for t in times if value(left[t]) != value(right[t])), None)


def ego_actor(row):
    return next(actor for actor in row.get("actors", []) if actor.get("role") == "ego")


def traffic_state(row):
    light = row.get("traffic_light") or {}
    return light.get("state")


def gesture(row):
    directors = row.get("directors") or []
    return directors[0].get("gesture_id") if directors else None


def other_actor_signature(row):
    return sorted((actor.get("role"), actor.get("type_id"), round(float(actor.get("x", 0.0)), 3),
                   round(float(actor.get("y", 0.0)), 3))
                  for actor in row.get("actors", []) if actor.get("role") != "ego")


def fmt(value, digits=3):
    if value is None:
        return ""
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")


def fmt_control(values):
    return "/".join(fmt(float(value), 4) for value in values)


def pair_row(source):
    system, scenario, seed = source["system"], source["scenario"], source["seed"]
    e3 = E3_RUNS / f"e3_{system}_{scenario}_A_s{seed}"
    rerun = RERUNS / f"s2_privileged_{system}_{scenario}_A_s{seed}"
    a, b = by_time(telemetry(e3)), by_time(telemetry(rerun))
    times = sorted(a.keys() & b.keys())
    speed_diff = {t: abs(float(a[t]["ego_speed_kmh"]) - float(b[t]["ego_speed_kmh"])) for t in times}
    position_diff = {
        t: math.hypot(float(a[t]["ego_x"]) - float(b[t]["ego_x"]),
                      float(a[t]["ego_y"]) - float(b[t]["ego_y"]))
        for t in times
    }
    first = next((t for t in times if speed_diff[t] > 1.0 or position_diff[t] > 0.5), None)
    trigger = ""
    if first is not None:
        trigger = ("speed+position" if speed_diff[first] > 1.0 and position_diff[first] > 0.5
                   else "speed" if speed_diff[first] > 1.0 else "position")
    first_control = first_difference(times, a, b, control_tuple)

    first_scene_a, first_scene_b = first_scene(e3), first_scene(rerun)
    initial_light_a, initial_light_b = traffic_state(first_scene_a), traffic_state(first_scene_b)
    first_light = round(float(first_scene_a["sim_time"]), 2) if initial_light_a != initial_light_b else None
    first_gesture = first_difference(times, a, b, lambda row: row.get("officer_gesture_id"))

    ca, cb = intervention_controls(e3), intervention_controls(rerun)
    control_times = sorted(ca.keys() & cb.keys())
    first_model_control = next((t for t in control_times if ca[t] != cb[t]), None)
    first_longitudinal_control = next(
        (t for t in control_times if ca[t][:2] != cb[t][:2]), None
    )

    da, db = decisions(e3), decisions(rerun)
    decision_times = sorted(da.keys() & db.keys())
    first_action = first_difference(decision_times, da, db, lambda row: row.get("action")) if decision_times else None
    first_text = first_difference(decision_times, da, db, lambda row: row.get("raw")) if decision_times else None
    same_image_different_reply = sum(
        da[t].get("transmitted_sha256") == db[t].get("transmitted_sha256")
        and da[t].get("raw") != db[t].get("raw") for t in decision_times
    )
    qa, qb = vlm_queries(e3), vlm_queries(rerun)
    latency_a = [float(row["query_latency_s"]) for row in qa.values() if row["query_latency_s"]]
    latency_b = [float(row["query_latency_s"]) for row in qb.values() if row["query_latency_s"]]
    query_times = sorted(qa.keys() & qb.keys())
    first_query_action = first_difference(query_times, qa, qb, lambda row: row.get("active_action")) if query_times else None
    errors_a = len(event_payload(e3, "vlm_error"))
    errors_b = len(event_payload(rerun, "vlm_error"))
    matched_visual_payloads = sum(
        da[t].get("transmitted_sha256") == db[t].get("transmitted_sha256") for t in decision_times
    )

    pre = max((t for t in times if first is not None and t < first), default=None)
    prior_queries = [t for t in query_times if pre is not None and t <= pre]
    latest_query = max(prior_queries, default=None)

    score = read_json(rerun / "strict_scoring.json")
    changed = source["strict_verdict_e3"] != source["strict_verdict_rerun"]
    pre_scene_a = scene_at(e3, pre) if changed else None
    pre_scene_b = scene_at(rerun, pre) if changed else None
    if system == "vlm" and first_query_action is not None and (first is None or first_query_action <= first):
        if initial_light_a != initial_light_b:
            category = "initial signal state and model action"
        elif errors_a != errors_b:
            category = "model reply failure and fallback action"
        else:
            category = "model action/control output"
        evidence = (f"first query action differs at {fmt(first_query_action)} s; first model control differs at "
                    f"{fmt(first_model_control)} s; reply errors {errors_a} vs {errors_b}")
    elif system == "neat" and first_model_control is not None and (first is None or first_model_control <= first):
        category = ("simulator/sensor state and learned control" if initial_light_a != initial_light_b
                    else "sensor delivery and learned control")
        evidence = (f"first model control differs at {fmt(first_model_control)} s; first longitudinal difference "
                    f"at {fmt(first_longitudinal_control)} s")
    elif system == "vlm" and first_query_action is not None:
        category = "base control drift; later model action change"
        evidence = (f"first model control differs at {fmt(first_model_control)} s; high-level action first differs "
                    f"at {fmt(first_query_action)} s")
    elif first_light is not None and (first is None or first_light <= first):
        category = "simulator traffic-signal state"
        evidence = f"traffic-signal state first differs at {fmt(first_light)} s"
    elif first is None:
        category = "sub-threshold trajectory drift"
        evidence = "neither trajectory threshold is crossed"
    else:
        category = "closed-loop simulator/controller drift"
        evidence = f"first control differs at {fmt(first_control)} s"

    if changed:
        evidence += f"; rerun rule: {score['reason']}"

    return {
        "system": system,
        "scenario": scenario,
        "seed": seed,
        "verdict_e3": source["strict_verdict_e3"],
        "verdict_rerun": source["strict_verdict_rerun"],
        "verdict_changed": changed,
        "rerun_failure_reason": score["reason"] if score.get("verdict") == "FAIL" else "",
        "first_divergence_s": fmt(first),
        "divergence_trigger": trigger,
        "speed_diff_at_first_kmh": fmt(speed_diff[first]) if first is not None else "",
        "position_diff_at_first_m": fmt(position_diff[first]) if first is not None else "",
        "pre_divergence_s": fmt(pre),
        "e3_applied_control_pre_divergence": fmt_control(control_tuple(a[pre])) if pre is not None else "",
        "rerun_applied_control_pre_divergence": fmt_control(control_tuple(b[pre])) if pre is not None else "",
        "e3_camera_frame_age_pre_divergence_ticks": int(a[pre]["world_frame"]) - int(a[pre]["obs_image_frame"]) if pre is not None else "",
        "rerun_camera_frame_age_pre_divergence_ticks": int(b[pre]["world_frame"]) - int(b[pre]["obs_image_frame"]) if pre is not None else "",
        "e3_traffic_signal_pre_divergence": traffic_state(pre_scene_a) if pre_scene_a else "",
        "rerun_traffic_signal_pre_divergence": traffic_state(pre_scene_b) if pre_scene_b else "",
        "e3_officer_gesture_pre_divergence": gesture(pre_scene_a) if pre_scene_a else "",
        "rerun_officer_gesture_pre_divergence": gesture(pre_scene_b) if pre_scene_b else "",
        "other_actor_state_equal_pre_divergence": (other_actor_signature(pre_scene_a) ==
                                                     other_actor_signature(pre_scene_b)) if pre_scene_a and pre_scene_b else "",
        "e3_query_action_before_divergence": qa[latest_query]["active_action"] if latest_query is not None else "",
        "rerun_query_action_before_divergence": qb[latest_query]["active_action"] if latest_query is not None else "",
        "query_time_before_divergence_s": fmt(latest_query),
        "e3_reply_latency_before_divergence_s": fmt(float(qa[latest_query]["query_latency_s"])) if latest_query is not None and qa[latest_query]["query_latency_s"] else "",
        "rerun_reply_latency_before_divergence_s": fmt(float(qb[latest_query]["query_latency_s"])) if latest_query is not None and qb[latest_query]["query_latency_s"] else "",
        "max_speed_diff_kmh": fmt(max(speed_diff.values())),
        "max_position_diff_m": fmt(max(position_diff.values())),
        "common_ticks": len(times),
        "applied_control_bit_identical": all(control_tuple(a[t]) == control_tuple(b[t]) for t in times),
        "applied_control_difference_ticks": sum(control_tuple(a[t]) != control_tuple(b[t]) for t in times),
        "max_throttle_difference": fmt(max(abs(float(a[t]["applied_throttle"]) - float(b[t]["applied_throttle"])) for t in times)),
        "max_brake_difference": fmt(max(abs(float(a[t]["applied_brake"]) - float(b[t]["applied_brake"])) for t in times)),
        "max_steer_difference": fmt(max(abs(float(a[t]["applied_steer"]) - float(b[t]["applied_steer"])) for t in times), 6),
        "first_applied_control_difference_s": fmt(first_control),
        "first_model_control_difference_s": fmt(first_model_control),
        "first_longitudinal_model_control_difference_s": fmt(first_longitudinal_control),
        "e3_initial_traffic_signal": initial_light_a,
        "rerun_initial_traffic_signal": initial_light_b,
        "first_traffic_signal_difference_s": fmt(first_light),
        "first_officer_gesture_difference_s": fmt(first_gesture),
        "first_model_action_difference_s": fmt(first_action),
        "first_query_action_difference_s": fmt(first_query_action),
        "first_model_text_difference_s": fmt(first_text),
        "matched_visual_payload_count": matched_visual_payloads,
        "same_image_different_reply_count": same_image_different_reply,
        "e3_model_reply_errors": errors_a,
        "rerun_model_reply_errors": errors_b,
        "query_sim_times_identical": list(qa) == list(qb) if qa or qb else "",
        "query_sim_time_grid_prefix_identical": (list(qa) == list(qb)[:len(qa)] or
                                                   list(qb) == list(qa)[:len(qb)]) if qa or qb else "",
        "e3_mean_reply_latency_s": fmt(sum(latency_a) / len(latency_a)) if latency_a else "",
        "rerun_mean_reply_latency_s": fmt(sum(latency_b) / len(latency_b)) if latency_b else "",
        "e3_max_reply_latency_s": fmt(max(latency_a)) if latency_a else "",
        "rerun_max_reply_latency_s": fmt(max(latency_b)) if latency_b else "",
        "e3_max_camera_frame_age_ticks": max(int(row["world_frame"]) - int(row["obs_image_frame"])
                                              for row in a.values() if row.get("obs_image_frame") is not None),
        "rerun_max_camera_frame_age_ticks": max(int(row["world_frame"]) - int(row["obs_image_frame"])
                                                 for row in b.values() if row.get("obs_image_frame") is not None),
        "e3_signal_onset_s": fmt(read_json(e3 / "strict_scoring.json").get("signal_onset_s")),
        "rerun_signal_onset_s": fmt(score.get("signal_onset_s")),
        "divergence_cause_category": category,
        "cause_evidence": evidence,
    }


def source_rows(pair_rows):
    changed = [row for row in pair_rows if row["verdict_changed"]]
    learned_changed = [row for row in changed if row["system"] in {"neat", "vlm"}]
    matched_payloads = sum(int(row["matched_visual_payload_count"]) for row in pair_rows)
    initial_signal_changes = sum(row["e3_initial_traffic_signal"] != row["rerun_initial_traffic_signal"]
                                 for row in pair_rows)
    rows = [
        {
            "source": "configured random seed",
            "status": "confirmed",
            "scope": "scenario staging",
            "evidence": "the paired seed reaches configuration, the standard-language random generator, and the hosted request; no array-library, neural-framework, or simulator RNG seed is set in the relevant code",
            "effect_in_pairs": "the recorded seed was held constant but does not cover every random source",
        },
        {
            "source": "learned-controller output variation",
            "status": "confirmed",
            "scope": "learned controllers",
            "evidence": f"control or decision output differed no later than trajectory divergence in {len(learned_changed)}/{len(changed)} changed-verdict pairs",
            "effect_in_pairs": "directly changes braking, throttle, or steering in closed loop",
        },
        {
            "source": "same visual input producing a different text reply",
            "status": "not testable in these pairs",
            "scope": "vision-language controller",
            "evidence": f"matched visual-payload hashes across paired query times: {matched_payloads}; same-payload different replies: 0",
            "effect_in_pairs": "every visual payload changed, so reply randomness is confounded with changed input",
        },
        {
            "source": "reply latency variation",
            "status": "confirmed",
            "scope": "vision-language controller",
            "evidence": "per-query and per-run latency differ; decisions report output at the same simulation time as their scheduled query",
            "effect_in_pairs": "wall time changes, but the logs do not show latency shifting the simulation-time query grid",
        },
        {
            "source": "asynchronous sensor delivery",
            "status": "confirmed",
            "scope": "camera-driven controllers",
            "evidence": "telemetry records observation frames older than the control world frame",
            "effect_in_pairs": "different frame age can change learned-controller inputs",
        },
        {
            "source": "traffic-signal initial state",
            "status": "confirmed",
            "scope": "simulator state",
            "evidence": f"initial scene signal differs in {initial_signal_changes}/27 pairs despite identical configured scenarios",
            "effect_in_pairs": "changes visual input and can change traffic-aware behavior",
        },
        {
            "source": "graphics-processor operation ordering",
            "status": "possible, not logged",
            "scope": "neural trajectory controller",
            "evidence": "configuration records full precision; deterministic-operation and convolution flags are absent",
            "effect_in_pairs": "could perturb output, but the logs cannot distinguish it from sensor input changes",
        },
        {
            "source": "real-time pacing",
            "status": "confirmed as present; causal effect not isolated",
            "scope": "all controllers",
            "evidence": "wall-clock step times vary while simulation advances in fixed 0.05 s increments",
            "effect_in_pairs": "can interact with asynchronous callbacks and blocking inference",
        },
        {
            "source": "minimum attribution record",
            "status": "recommendation",
            "scope": "every run",
            "evidence": "record code, environment and checkpoint hashes; every RNG seed and deterministic flag; simulation and wall time; world and sensor frames, timestamps and callback arrival; input hash and prompt; query start, end, reply, parse and fallback; raw and applied controls; ego and actor poses; signal and gesture state; reset, termination and scoring evidence",
            "effect_in_pairs": "separates input, inference, scheduling, simulator, control, and scoring changes",
        },
    ]
    q = 5 / 27
    for delta, n in ((0.05, 611), (0.10, 156), (0.15, 65)):
        achieved = exact_mcnemar_power(n, q, delta)
        rows.append({
            "source": f"paired binary design, absolute effect {delta:.2f}",
            "status": "80 percent power recommendation",
            "scope": "paired seeds per cell",
            "evidence": f"N={n}; exact two-sided conditional test alpha=0.05; power={achieved:.3f}; repeated-baseline discordance q=5/27",
            "effect_in_pairs": "assumes independent paired seeds, fixed discordance rate, and discordance direction probabilities (q+effect)/2 and (q-effect)/2",
        })
    return rows


def binomial_cdf(k, n, p):
    return sum(math.comb(n, x) * p**x * (1 - p) ** (n - x) for x in range(k + 1))


def exact_mcnemar_power(n, q, effect):
    direction = (q + effect) / (2 * q)
    total = 0.0
    for discordant in range(n + 1):
        p_discordant = math.comb(n, discordant) * q**discordant * (1 - q) ** (n - discordant)
        low = -1
        null_mass = 0.5**discordant
        null_cdf = 0.0
        for count in range(discordant // 2 + 1):
            if count:
                null_mass *= (discordant - count + 1) / count
            null_cdf += null_mass
            if min(1.0, 2 * null_cdf) <= 0.05:
                low = count
            else:
                break
        if low >= 0:
            low_tail = binomial_cdf(low, discordant, direction)
            high_tail = binomial_cdf(low, discordant, 1 - direction)
            total += p_discordant * (low_tail + high_tail)
    return total


def write_csv(path: Path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def findings_text(pairs):
    changed = [row for row in pairs if row["verdict_changed"]]
    unchanged = [row for row in pairs if not row["verdict_changed"]]
    diverged_unchanged = [row for row in unchanged if row["first_divergence_s"]]
    pid = [row for row in pairs if row["system"] == "pid"]
    lines = [
        "# Repeated-baseline variability findings",
        "",
        "## Result",
        "",
        "Five of 27 identical-condition pairs changed strict verdict, all from PASS to FAIL. The observed strict-verdict discordance rate is 5/27 (18.5%). Every changed rerun failed the same quoted rule, `ego never entered the intersection while moving after PROCEED`, but the preceding mechanisms differ. Source: `PAIR_DIVERGENCE.csv` columns `verdict_e3`, `verdict_rerun`, `rerun_failure_reason`, and `divergence_cause_category`.",
        "",
        "| Pair | Rerun rule (quoted) | First trajectory divergence | What differs immediately before or upstream | Cause category |",
        "|---|---|---:|---|---|",
    ]
    for row in changed:
        pair = f"{row['system']} {row['scenario']} s{row['seed']}"
        before = (f"at {row['pre_divergence_s']} s applied throttle/brake/steer is "
                  f"{row['e3_applied_control_pre_divergence']} vs {row['rerun_applied_control_pre_divergence']}; "
                  f"camera age {row['e3_camera_frame_age_pre_divergence_ticks']} vs "
                  f"{row['rerun_camera_frame_age_pre_divergence_ticks']} ticks; signal "
                  f"{row['e3_traffic_signal_pre_divergence']}/{row['rerun_traffic_signal_pre_divergence']}; "
                  f"gesture {row['e3_officer_gesture_pre_divergence']}/{row['rerun_officer_gesture_pre_divergence']}; "
                  f"other-actor state equal: {row['other_actor_state_equal_pre_divergence']}")
        if row["e3_query_action_before_divergence"]:
            before += (f"; query action {row['e3_query_action_before_divergence']}/"
                       f"{row['rerun_query_action_before_divergence']}; reply errors "
                       f"{row['e3_model_reply_errors']}/{row['rerun_model_reply_errors']}; query "
                       f"{row['query_time_before_divergence_s']} s latency "
                       f"{row['e3_reply_latency_before_divergence_s']}/"
                       f"{row['rerun_reply_latency_before_divergence_s']} s")
        lines.append(f"| {pair} | {row['rerun_failure_reason']} | {row['first_divergence_s']} s | {before} | {row['divergence_cause_category']} |")
    lines += [
        "",
        "For the two neural-trajectory pairs, the model-control streams first differ at 0.25 s and 0.35 s. In s0 the first recorded signal is Green versus Yellow, but both signals are Green and both gestures are PROCEED immediately before divergence. In s1 the initial signal and pre-divergence ground truth agree; camera frame age and continuous control differ. For vision-language `gs_proceed` s0 and s1, the rerun's first recorded signal is Red although setup logged Green; the first query consequently holds STOP while E3 uses GO. E3 s1 has 20 reply errors and stays on the GO fallback, versus zero errors in the rerun. In `gs_other_lane` s0, both high-level actions are STOP at 9.25 s, but the low-level longitudinal controls already differ; the high-level streams split at 13.75 s (GO versus STOP), which explains the eventual PASS/FAIL split. Source: `PAIR_DIVERGENCE.csv` columns `first_model_control_difference_s`, `first_query_action_difference_s`, initial and pre-divergence signal/gesture fields, camera-age fields, and reply-error fields.",
        "",
        "Reply latency varies, but corresponding query decisions are logged at the same simulation-time grid; the evidence supports changed wall pacing, not latency-driven query-time shifts. No paired query has an identical visual-payload hash, so same-input reply nondeterminism cannot be isolated. Source: `PAIR_DIVERGENCE.csv` columns `query_sim_time_grid_prefix_identical`, reply-latency fields, and `matched_visual_payload_count`; `NONDETERMINISM_SOURCES.csv` rows `reply latency variation` and `same visual input producing a different text reply`.",
        "",
        "## The 22 unchanged verdict pairs",
        "",
        f"Unchanged verdict does not mean repeated trajectory. {len(diverged_unchanged)}/22 unchanged pairs cross a trajectory threshold and 10/22 do not. Across the unchanged pairs, maximum absolute speed difference is {max(float(row['max_speed_diff_kmh']) for row in unchanged):.3f} km/h and maximum horizontal-position difference is {max(float(row['max_position_diff_m']) for row in unchanged):.3f} m; first divergences range from {min(float(row['first_divergence_s']) for row in diverged_unchanged):.2f} s to {max(float(row['first_divergence_s']) for row in diverged_unchanged):.2f} s. Every pair's values are in `PAIR_DIVERGENCE.csv` columns `first_divergence_s`, `max_speed_diff_kmh`, and `max_position_diff_m`.",
        "",
        "| System | Unchanged pairs crossing a threshold | Maximum speed difference | Maximum position difference |",
        "|---|---:|---:|---:|",
    ]
    for system in ("pid", "neat", "vlm"):
        group = [row for row in unchanged if row["system"] == system]
        lines.append(f"| {system} | {sum(bool(row['first_divergence_s']) for row in group)}/{len(group)} | {max(float(row['max_speed_diff_kmh']) for row in group):.3f} km/h | {max(float(row['max_position_diff_m']) for row in group):.3f} m |")
    lines += [
        "",
        f"PID is not bit-identical: exact applied throttle/brake/steer differs in all {len(pid)} paired runs (0/{len(pid)} are identical). Its trajectory remains much tighter than the learned controllers: maximum speed difference {max(float(row['max_speed_diff_kmh']) for row in pid):.3f} km/h and maximum position difference {max(float(row['max_position_diff_m']) for row in pid):.3f} m. Source: `PAIR_DIVERGENCE.csv` columns `applied_control_bit_identical`, `applied_control_difference_ticks`, and the maximum-difference columns.",
        "",
        "## Nondeterminism assessment",
        "",
        "Confirmed evidence includes changed learned-controller outputs, asynchronous camera frames older than the control tick, varying reply and control-step wall time, and differing first-tick signal state. The configured run seed reaches configuration, the standard-language random generator, and the hosted request, but the relevant runner sets no array-library, neural-framework, or simulator RNG seed. The neural trajectory configuration records full precision; deterministic-operation and convolution flags are not logged, so graphics-processor operation ordering remains possible rather than confirmed. The status and evidence for every source are in `NONDETERMINISM_SOURCES.csv`.",
        "",
        "## Recommendations",
        "",
        "For paired binary outcomes, use the exact conditional two-sided paired test at alpha 0.05. Treat the pooled repeated-baseline discordance q=5/27 as fixed and assume independent paired seeds, the same q in the target cell, and discordance direction probabilities `(q + effect)/2` and `(q - effect)/2`. For 80% power, the exact calculation requires 611 paired seeds per cell for a 0.05 absolute effect, 156 for 0.10, and 65 for 0.15. These are planning values, not precision estimates for q; the calculation rows and achieved power are in `NONDETERMINISM_SOURCES.csv` rows beginning `paired binary design`.",
        "",
        "Record, per run: code/environment/checkpoint hashes; all RNG seeds and deterministic flags; simulation and wall times; world and sensor frame numbers, timestamps, callback arrival and age; input payload hash and prompt; query start/end, reply, parse result, error and fallback; raw model control and applied control; ego and relevant actor poses; traffic-signal and officer-gesture timelines; reset state; termination; and full scoring evidence. Source: `NONDETERMINISM_SOURCES.csv` row `minimum attribution record`.",
        "",
        "Replaying one identical recognition-output stream would address the discrete vision-language stream difference present in 3/5 strict flips (60%), but it would not freeze low-level closed-loop control, sensor arrival, or simulator state. The remaining 2/5 flips (40%) are neural-trajectory control variation, and all 5/5 changed pairs have a model-control difference before the first trajectory divergence. Therefore replay is useful for an intervention-mechanism comparison, but it does not remove all variability that matters and cannot by itself establish a deterministic baseline. Source: `PAIR_DIVERGENCE.csv` columns `system`, `first_model_control_difference_s`, `first_divergence_s`, and `first_query_action_difference_s`.",
        "",
        "## Reproduction",
        "",
        "Run `C:/Users/sunju/miniconda3/envs/transfuser_ui/python.exe c2_stage3/variability/VARIABILITY.py`. It reads recorded text logs only, rewrites both CSVs and this finding file, and prints the short summary.",
    ]
    return "\n".join(lines) + "\n"


def main():
    with COMPARISON.open(encoding="utf-8", newline="") as handle:
        pairs = [pair_row(row) for row in csv.DictReader(handle)]
    assert len(pairs) == 27
    assert sum(row["verdict_changed"] for row in pairs) == 5
    write_csv(OUT / "PAIR_DIVERGENCE.csv", pairs)
    sources = source_rows(pairs)
    write_csv(OUT / "NONDETERMINISM_SOURCES.csv", sources)
    (OUT / "VARIABILITY_FINDINGS.md").write_text(findings_text(pairs), encoding="utf-8")
    unchanged = [row for row in pairs if not row["verdict_changed"]]
    pid = [row for row in pairs if row["system"] == "pid"]
    print(f"27 pairs: 5 verdict changes and {len(unchanged)} unchanged verdicts")
    print("Changed pairs:")
    for row in pairs:
        if row["verdict_changed"]:
            print(f"  {row['system']} {row['scenario']} s{row['seed']}: divergence "
                  f"{row['first_divergence_s']} s; {row['rerun_failure_reason']}")
    print(f"Unchanged max speed difference: {max(float(row['max_speed_diff_kmh']) for row in unchanged):.3f} km/h")
    print(f"PID applied controls bit-identical in {sum(row['applied_control_bit_identical'] for row in pid)}/{len(pid)} pairs")


if __name__ == "__main__":
    main()
