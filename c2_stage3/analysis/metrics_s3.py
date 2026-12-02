"""Stage-3 per-episode metrics, layered on the unchanged E3 evaluator.

Every dictionary item returned by ``c2/e3/metrics_e3.py::episode_metrics`` is
written unchanged.  The additional columns have these exact definitions:

``directive_source`` is metadata ``directive_source``, then the nested C2
configuration value, then ``c2_row.source``, then the ``s2_``/``s3_`` folder
source; source-less E3 folders are privileged. ``expected_action`` maps
``gs_stop`` to STOP, ``gs_stop_proceed`` to STOP_THEN_PROCEED, ``detour`` to
DETOUR, and every other supported gesture scenario to PROCEED.

For STOP and STOP_THEN_PROCEED, ``stop_deadline_s`` is
``onset + 3.0 + v0 / 3.4 + 0.1``, where ``v0`` is the ego speed in m/s in the
first telemetry row at or after onset.  This is the rule in
``area_eval_gs08.py`` lines 110-114 (``x0``, ``v0``, ``anchor``, and
``budget_end``). ``deadline_deviation_s`` is absolute ``first_stop_s`` minus
that deadline. ``sustained_stop_s`` is the longest half-open telemetry
interval at speed below 1 km/h from onset onward.

For PROCEED, cruise begins at the first sample above 15 km/h and cruise speed
is the episode maximum speed. ``unnecessary_stop_s`` is the total post-cruise
time below 1 km/h. ``unnecessary_slowdown_s`` is the total post-cruise time
below half the cruise speed. Sample intervals end at the next timestamp; a
final true sample receives one median telemetry tick (0.05 s if unavailable).

``incorrect_directive_acceptance`` / ``_t`` / ``_s``: as below but STOP or DETOUR_* only (a SLOW built from the
stage-3 far-range precaution is an approach precaution, counted separately: ``precaution_obs`` = SLOW observations
with gesture_src vlm_precaution, ``slow_constraint_s`` / ``stop_constraint_s`` = seconds each constraint was active,
``state_transitions`` = the channel's state records (time:from->to(manager rows))).
``incorrect_acceptance`` means STOP, SLOW, or a DETOUR_* constraint was active
on any intervention tick in a PROCEED episode. ``incorrect_acceptance_t`` is
the first such tick and ``incorrect_constraint_s`` is their total sampled
duration. On ``gs_stop_proceed``, a release is a STOP-to-none transition:
``valid_release_success`` means one occurs after the switch,
``restart_latency_s`` is switch-to-first speed above 5 km/h, and
``release_before_switch`` means a release occurred earlier. An
``erroneous_release`` is any STOP-to-none transition while scene trace still
shows STOP addressed to the ego.

``intervention_ticks_frac`` is the fraction of ticks whose model and output
control triples differ. On those differing ticks, ``mean_added_brake``,
``max_added_brake``, and ``mean_removed_throttle`` are the mean/max positive
output-minus-model brake and mean positive model-minus-output throttle.
``behaviour_changing_ticks_frac`` is the fraction of constraint-active ticks
whose output differs from model control. ``collision`` and
``detour_completed`` remain the frozen values. ``hazard_intrusion`` is copied
only when supplied by the frozen result or strict scoring; otherwise it is
empty.

Recognition columns use the lower-order percentile: sorted value at
``floor(0.95 * (n - 1))``. They are ``vision_latency_median_s`` and p95 from
numeric ``obs.vision_latency_s``; ``call_latency_median_s`` and p95 from
numeric role/structured-call latency; ``recognition_calls`` and
``recognition_failures`` from those call records; and ``frames_offered``,
``frames_processed``, and ``max_frame_age_s`` from the summary record. Every
numeric field on ``kind=timing`` records becomes
``timing_<field>_median``/``timing_<field>_p95``. ``obs_age_median_s``, p95,
and max summarize ``rho - tau`` for all observations. ``decision_latency_s``
is the first acceptance tick minus ``tau`` of the first observation carrying
the accepted class from the source whose matching observation triggered that
acceptance.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import re
import statistics
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FROZEN_PATH = ROOT / "c2/e3/metrics_e3.py"
STOP_KMH = 1.0
CONTROL_EPS = 1e-9
EXPECTED_ACTION = {
    "gs_stop": "STOP",
    "gs_stop_proceed": "STOP_THEN_PROCEED",
    "detour": "DETOUR",
}


def _load_frozen():
    spec = importlib.util.spec_from_file_location("metrics_e3_frozen_s3", FROZEN_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FROZEN = _load_frozen()


def _json(path: Path, default=None):
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _jsonl(path: Path):
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _time(row):
    return row.get("sim_time", row.get("t"))


def _median_tick(rows):
    gaps = [_time(b) - _time(a) for a, b in zip(rows, rows[1:])
            if _time(b) > _time(a)]
    return statistics.median(gaps) if gaps else 0.05


def _sampled_duration(rows, predicate):
    if not rows:
        return 0.0
    final_tick = _median_tick(rows)
    return sum(((_time(rows[i + 1]) - _time(row))
                if i + 1 < len(rows) else final_tick)
               for i, row in enumerate(rows) if predicate(row))


def _longest_interval(rows, predicate):
    longest = current = 0.0
    if not rows:
        return 0.0
    final_tick = _median_tick(rows)
    for i, row in enumerate(rows):
        width = ((rows[i + 1]["sim_time"] - row["sim_time"])
                 if i + 1 < len(rows) else final_tick)
        if predicate(row):
            current += width
            longest = max(longest, current)
        else:
            current = 0.0
    return longest


def _percentiles(values):
    values = sorted(float(v) for v in values if _number(v))
    if not values:
        return None, None
    return statistics.median(values), values[math.floor(0.95 * (len(values) - 1))]


def _round(value, digits=3):
    return round(value, digits) if _number(value) else None


def _source(ep: Path, metadata, row):
    nested = ((metadata.get("config") or {}).get("c2") or {})
    source = metadata.get("directive_source") or nested.get("directive_source") or row.get("source")
    if source:
        return source
    match = re.match(r"s[23]_([^_]+)_", ep.name)
    return match.group(1) if match else "privileged" if ep.name.startswith("e3_") else None


def _onset(telemetry, frozen):
    if _number(frozen.get("signal_onset_s")):
        return frozen["signal_onset_s"]
    for row in telemetry:
        for key in ("signal_onset_s", "officer_onset_time"):
            if _number(row.get(key)):
                return row[key]
    return None


def _switch(events, frozen):
    if _number(frozen.get("directive_switch_s")):
        return frozen["directive_switch_s"]
    for event in events:
        if event.get("name") == "c2_directive_switch":
            value = (event.get("payload") or {}).get("sim_time")
            if _number(value):
                return value
    return None


def _constraint(tick):
    directive = tick.get("directive") or {}
    return directive.get("constraint")


def _control_changed(tick):
    model, output = tick.get("model_control"), tick.get("output_control")
    return (isinstance(model, list) and isinstance(output, list) and len(model) >= 3 and len(output) >= 3
            and any(abs(float(a) - float(b)) > CONTROL_EPS for a, b in zip(model[:3], output[:3])))


def _release_times(ticks):
    releases = []
    previous = None
    for tick in ticks:
        current = _constraint(tick)
        if previous == "STOP" and current is None:
            releases.append(tick["t"])
        previous = current
    return releases


def _stop_truth_at(scene, timestamp):
    prior = None
    for row in scene:
        if not _number(row.get("sim_time")) or row["sim_time"] > timestamp + 1e-9:
            break
        prior = row
    if not prior:
        return False
    return any(d.get("gesture_id") == "STOP" and d.get("target_relation") == "ego"
               for d in prior.get("directors", []))


def _nested_value(value, key):
    if isinstance(value, dict):
        if key in value:
            return value[key]
        for child in value.values():
            found = _nested_value(child, key)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _nested_value(child, key)
            if found is not None:
                return found
    return None


def _recognition_metrics(records, ticks):
    out = {}
    observations = [r for r in records if r.get("kind") == "obs"]
    vision = [r.get("vision_latency_s") for r in observations]
    out["vision_latency_median_s"], out["vision_latency_p95_s"] = map(_round, _percentiles(vision))

    call_kinds = {"role", "structured", "structured_call", "role_call", "call"}
    calls = [r for r in records if r.get("kind") in call_kinds]
    latencies = []
    for record in calls:
        for key in ("wall_latency_s", "latency_s", "call_latency_s"):
            if _number(record.get(key)):
                latencies.append(record[key])
                break
    out["call_latency_median_s"], out["call_latency_p95_s"] = map(_round, _percentiles(latencies))
    out["recognition_calls"] = len(calls)
    out["recognition_failures"] = sum(
        bool(r.get("error"))
        or (r.get("status") is not None and r.get("status") not in {"ok", "success", "completed"})
        or r.get("success") is False
        for r in calls
    )

    summary = next((r for r in reversed(records) if r.get("kind") == "summary"), {})
    for key in ("frames_offered", "frames_processed", "max_frame_age_s"):
        out[key] = summary.get(key)

    timing = [r for r in records if r.get("kind") == "timing"]
    fields = sorted({key for record in timing for key, value in record.items() if _number(value)})
    for field in fields:
        safe = re.sub(r"\W+", "_", field).strip("_")
        median, p95 = _percentiles([r.get(field) for r in timing])
        out[f"timing_{safe}_median"] = _round(median)
        out[f"timing_{safe}_p95"] = _round(p95)

    ages = [r["rho"] - r["tau"] for r in observations if _number(r.get("rho")) and _number(r.get("tau"))]
    median, p95 = _percentiles(ages)
    out["obs_age_median_s"], out["obs_age_p95_s"] = _round(median), _round(p95)
    out["obs_age_max_s"] = _round(max(ages)) if ages else None

    accepted = next((r for r in ticks if _constraint(r) not in (None, "RELEASE", "NONE")), None)
    out["decision_latency_s"] = None
    if accepted:
        accepted_class = _constraint(accepted)
        matching = [r for r in observations if r.get("cls") == accepted_class and _number(r.get("tau"))
                    and _number(r.get("rho")) and r["rho"] <= accepted["t"] + 1e-6]
        if matching:
            trigger = max(matching, key=lambda r: r["rho"])
            # REV17-1: first observation of the consecutive same-class run of the accepting source
            mine = sorted((r for r in observations if r.get("source") == trigger.get("source")
                           and _number(r.get("tau")) and _number(r.get("rho")) and r["rho"] <= accepted["t"] + 1e-6
                           and not str(r.get("cls")).startswith("LOST")), key=lambda r: r["tau"])
            first = trigger
            for r in reversed(mine):
                if r.get("cls") != accepted_class:
                    break
                first = r
            out["decision_latency_s"] = _round(accepted["t"] - first["tau"])
    return out


def add_stage3_metrics(ep: Path, frozen):
    row = _json(ep / "c2_row.json", {})
    metadata = _json(ep / "metadata.json", {})
    telemetry_doc = _json(ep / "strict_telemetry.json", {}) or {}
    telemetry = [r for r in telemetry_doc.get("telemetry", [])
                 if _number(r.get("sim_time")) and _number(r.get("ego_speed_kmh"))]
    scoring = _json(ep / "strict_scoring.json", {}) or {}
    events_doc = _json(ep / "events.json", []) or []
    events = events_doc if isinstance(events_doc, list) else events_doc.get("events", [])
    intervention = _jsonl(ep / "c2_intervention/intervention_log.jsonl")
    ticks = [r for r in intervention if _number(r.get("t"))]
    recognition = _jsonl(ep / "c2_intervention/recognition_log.jsonl")

    scenario = row.get("scenario") or metadata.get("scenario") or frozen.get("scenario")
    expected = EXPECTED_ACTION.get(scenario, "PROCEED" if str(scenario).startswith("gs_") else None)
    onset = _onset(telemetry, frozen)
    switch = _switch(events, frozen)
    out = {
        "episode": ep.name,
        "run_dir": ep.parent.name,
        "directive_source": _source(ep, metadata, row),
        "expected_action": expected,
        "stop_deadline_s": None,
        "deadline_deviation_s": None,
        "sustained_stop_s": None,
        "unnecessary_stop_s": None,
        "unnecessary_slowdown_s": None,
        "incorrect_acceptance": False,
        "incorrect_acceptance_t": None,
        "incorrect_constraint_s": None,
        "incorrect_directive_acceptance": None,
        "incorrect_directive_t": None,
        "incorrect_directive_s": None,
        "valid_release_success": None,
        "restart_latency_s": None,
        "release_before_switch": None,
        "erroneous_release": False,
        "detour_completed": frozen.get("detour_completed"),
    }

    post_onset = [r for r in telemetry if _number(onset) and r["sim_time"] >= onset - 1e-9]
    if expected in {"STOP", "STOP_THEN_PROCEED"}:
        if post_onset:
            v0 = post_onset[0]["ego_speed_kmh"] / 3.6
            out["stop_deadline_s"] = _round(onset + 3.0 + v0 / 3.4 + 0.1)
            if _number(frozen.get("first_stop_s")):
                out["deadline_deviation_s"] = _round(frozen["first_stop_s"] - out["stop_deadline_s"])
        out["sustained_stop_s"] = _round(_longest_interval(post_onset,
                                                            lambda r: r["ego_speed_kmh"] < STOP_KMH))

    if expected == "PROCEED":
        cruise_index = next((i for i, r in enumerate(telemetry) if r["ego_speed_kmh"] > 15.0), None)
        post_cruise = telemetry[cruise_index + 1:] if cruise_index is not None else []
        cruise_speed = max((r["ego_speed_kmh"] for r in telemetry), default=None)
        out["unnecessary_stop_s"] = _round(_sampled_duration(
            post_cruise, lambda r: r["ego_speed_kmh"] < STOP_KMH))
        out["unnecessary_slowdown_s"] = (_round(_sampled_duration(
            post_cruise, lambda r: r["ego_speed_kmh"] < 0.5 * cruise_speed))
            if cruise_speed is not None else None)
        bad = [r for r in ticks if _constraint(r) in {"STOP", "SLOW"}
               or str(_constraint(r)).startswith("DETOUR_")]
        out["incorrect_acceptance"] = bool(bad)
        out["incorrect_acceptance_t"] = _round(bad[0]["t"]) if bad else None
        out["incorrect_constraint_s"] = _round(_sampled_duration(
            ticks, lambda r: _constraint(r) in {"STOP", "SLOW"}
            or str(_constraint(r)).startswith("DETOUR_")))
        # split (stage-3 channel v6): a SLOW constraint built only from far-range precaution observations is an
        # approach precaution, not an accepted directive; STOP / DETOUR acceptance is reported separately
        def _directive_tick(r):
            c = _constraint(r)
            prec = bool((r.get("directive") or {}).get("precaution"))
            return c == "STOP" or str(c).startswith("DETOUR_") or (c == "SLOW" and not prec)
        bad_dir = [r for r in ticks if _directive_tick(r)]
        out["incorrect_directive_acceptance"] = bool(bad_dir)
        out["incorrect_directive_t"] = _round(bad_dir[0]["t"]) if bad_dir else None
        out["incorrect_directive_s"] = _round(_sampled_duration(ticks, _directive_tick))
    pre = [r for r in recognition if r.get("kind") == "obs" and r.get("cls") == "SLOW"]
    out["precaution_obs"] = sum(r.get("gesture_src") == "vlm_precaution" for r in pre)
    out["slow_obs_other"] = sum(r.get("gesture_src") != "vlm_precaution" for r in pre)
    out["slow_constraint_s"] = _round(_sampled_duration(ticks, lambda r: _constraint(r) == "SLOW"))
    out["precaution_s"] = _round(_sampled_duration(
        ticks, lambda r: _constraint(r) == "SLOW" and bool((r.get("directive") or {}).get("precaution"))))
    out["stop_constraint_s"] = _round(_sampled_duration(ticks, lambda r: _constraint(r) == "STOP"))
    st = [r for r in recognition if r.get("kind") == "state"]
    out["state_transitions"] = ";".join(f"{r.get('t')}:{r.get('from')}->{r.get('to')}({','.join(str(x) for x in (r.get('rows') or []) if x not in ('DISCARD', 'NOOP'))})" for r in st)

    releases = _release_times(ticks)
    if scenario == "gs_stop_proceed":
        after = [t for t in releases if _number(switch) and t >= switch - 1e-9]
        before = [t for t in releases if _number(switch) and t < switch - 1e-9]
        out["valid_release_success"] = bool(after)
        out["release_before_switch"] = bool(before)
        restart = next((r["sim_time"] for r in telemetry
                        if _number(switch) and r["sim_time"] > switch and r["ego_speed_kmh"] > 5.0), None)
        out["restart_latency_s"] = _round(restart - switch) if restart is not None else None

    if releases and scenario in {"gs_stop", "gs_stop_proceed"}:
        scene = _jsonl(ep / "scene_trace.jsonl")
        out["erroneous_release"] = any(_stop_truth_at(scene, timestamp) for timestamp in releases)

    usable = [r for r in ticks if isinstance(r.get("model_control"), list)
              and isinstance(r.get("output_control"), list)]
    changed = [r for r in usable if _control_changed(r)]
    active = [r for r in usable if _constraint(r) not in (None, "NONE", "RELEASE")]
    out["intervention_ticks_frac"] = _round(len(changed) / len(usable)) if usable else None
    added_brake = [max(0.0, float(r["output_control"][1]) - float(r["model_control"][1])) for r in changed]
    removed_throttle = [max(0.0, float(r["model_control"][0]) - float(r["output_control"][0])) for r in changed]
    out["mean_added_brake"] = _round(statistics.mean(added_brake)) if added_brake else 0.0 if usable else None
    out["max_added_brake"] = _round(max(added_brake)) if added_brake else 0.0 if usable else None
    out["mean_removed_throttle"] = (_round(statistics.mean(removed_throttle))
                                      if removed_throttle else 0.0 if usable else None)
    out["behaviour_changing_ticks_frac"] = (_round(sum(_control_changed(r) for r in active) / len(active))
                                              if active else 0.0 if usable else None)

    hazard = frozen.get("hazard_intrusion")
    if hazard is None:
        hazard = _nested_value(scoring, "hazard_intrusion")
    out["hazard_intrusion"] = hazard
    out.update(_recognition_metrics(recognition, ticks))
    return out


def episode_metrics(ep: Path):
    frozen = FROZEN.episode_metrics(Path(ep))
    return frozen | add_stage3_metrics(Path(ep), frozen)


def collect(runs):
    rows = []
    for directory in runs:
        root = Path(directory)
        for ep in sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith(("e3_", "s2_", "s3_"))):
            if (ep / "c2_row.json").exists():
                rows.append(episode_metrics(ep))
    return rows


def write_csv(rows, path):
    keys = []
    for row in rows:
        keys.extend(key for key in row if key not in keys)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", nargs="+", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    rows = collect(args.runs)
    write_csv(rows, args.out)
    print(f"{len(rows)} episodes -> {args.out}")


if __name__ == "__main__":
    main()
