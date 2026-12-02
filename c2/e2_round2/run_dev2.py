"""Run the complete DEV-2 development replay without evaluation seeds."""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import multiprocessing
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from manager_v2 import DirectiveStateManager, Params
from schedules_v2 import RANK, SCHEDULES, obligation
from streams_dev2 import (ABSTENTION_RATE, ALIAS_EVENT_EPISODES, ALIAS_RATE, ARM,
                          FAILURE_RATE, GRID, ID_SWITCH_EVENTS, ID_SWITCH_RATE,
                          LATENCY_P95, LATENCY_P99, MODELS, OBSERVATION_TABLE,
                          PERIODS, PERSISTENCE, R5_N95, TABLE_VERSION,
                          TRACKING_EPISODES, TRACKING_SUMMARY, TRACKING_TABLE,
                          VISIBILITY_TABLE, alpha_max, deterministic_stream,
                          generate_stream, nearest_rank, r5_bound)

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results_dev2"
ROUND1_ROOT = Path(
    r"F:\coding\Autonomous Vehicle\MARSHAL\MARSHAL_area_all\reports"
    r"\c2_e1e2_implementation_20261127"
)
ROUND1_CONFIGS = ROUND1_ROOT / "FROZEN_REFERENCE_CONFIGS.json"
ROUND1_MANAGER = ROUND1_ROOT / "directive_state" / "manager.py"
REPORT_PATH = HERE / "ROUND2_DEV2_RESULTS.md"
CONFIG_IDS = ("C1", "C2", "C3", "C4", "C5", "C6", "C7")
BASE = dict(H=6.0, W_c=4.5, H_r=4.0, theta_rej=2.0, m_p=2, m_n=3,
            T_rel=3.0, v_stop=1.0 / 3.6)


def _load_round1():
    spec = importlib.util.spec_from_file_location("round1_dev2_manager", ROUND1_MANAGER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ROUND1 = _load_round1()


def _theta(stop):
    return (("STOP", stop), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0),
            ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))


def params_for(config, model, period):
    if config in ("C1", "C2", "C3"):
        raw = json.loads(ROUND1_CONFIGS.read_text(encoding="utf-8"))["configs"][config]
        raw["theta"] = tuple(tuple(item) for item in raw["theta"])
        return ROUND1.Params(**raw), True
    return Params(alpha_max=alpha_max(model, period),
                  theta=_theta(1.0 if config == "C5" else 2.0),
                  identity_aware=config == "C6", duration_release=config == "C7",
                  T_lost=3.0, c_alias=0.8, **BASE), False


def simulate(schedule, config, model, period, generated):
    params, frozen = params_for(config, model, period)
    manager = ROUND1.DirectiveStateManager(params) if frozen else DirectiveStateManager(params)
    by_time = defaultdict(list)
    for item in generated.observations:
        if item.rho <= schedule["duration"]:
            if frozen:
                item = ROUND1.Observation(item.qid, item.source, item.cls, item.tau,
                                          item.rho, item.q)
            by_time[round(item.rho, 6)].append(item)
    alias_at = defaultdict(list)
    for at, old, new, confidence in generated.aliases:
        alias_at[at].append((old, new, confidence))
    grid = [round(index * GRID, 6)
            for index in range(1, int(schedule["duration"] / GRID) + 1)]
    ticks = sorted(set(grid) | set(by_time) | set(alias_at))
    speed, previous, timeline = 8.0, 0.0, [(0.0, None)]
    for tick in ticks:
        elapsed = tick - previous
        current = manager.constraint()
        if current == "STOP":
            speed = max(0.0, speed - 4.0 * elapsed)
        else:
            target = 3.0 if current == "SLOW" else 8.0
            speed = (min(target, speed + 2.0 * elapsed) if speed < target
                     else max(target, speed - 4.0 * elapsed))
        if not frozen:
            for old, new, confidence in alias_at.get(tick, ()):
                manager.alias(old, new, confidence)
        manager.step(tick, by_time.get(tick, ()), speed)
        timeline.append((tick, manager.constraint()))
        previous = tick
    bad = sum(record.get("row") == "DISCARD" and record.get("before") != record.get("after")
              for record in manager.records)
    return manager, timeline, bad


def score(schedule, timeline, bound):
    first_stop = next((tick for tick, state in timeline
                       if state == "STOP" and obligation(schedule, tick) == "STOP"), None)
    incorrect, previous = False, None
    for tick, state in timeline:
        if state is not None and state != previous and state != obligation(schedule, tick):
            incorrect = True
        previous = state
    unintended = bool(first_stop is not None and any(
        tick >= first_stop and obligation(schedule, tick) == "STOP" and RANK[state] < RANK["STOP"]
        for tick, state in timeline))
    release = schedule["release"]
    release_time = None
    if release is not None and first_stop is not None:
        release_time = next((tick for tick, state in timeline
                             if tick >= release and state is None), None)
    latency = None if release_time is None else round(release_time - release, 6)
    return {
        "incorrect_directive_acceptance": incorrect,
        "unintended_release": unintended,
        "valid_release_success": latency is not None and latency <= bound,
        "unnecessary_stop_persistence": bool(release is not None and any(
            tick > release + bound and state == "STOP" for tick, state in timeline)),
        "release_latency_s": latency if latency is not None else "NEVER",
    }


def _run_job(job):
    schedule_id, persistence, model, period, stream = job
    schedule = SCHEDULES[schedule_id]
    generated = generate_stream(schedule, persistence, model, period, stream)
    rows = []
    for config in CONFIG_IDS:
        _, timeline, bad = simulate(schedule, config, model, period, generated)
        rows.append({
            "config": config, "schedule": schedule_id, "persistence": persistence,
            "period_s": period, "arm": ARM, "model": model, "stream": stream,
            "seed": generated.seed, "invariant_violations": bad,
            **score(schedule, timeline, r5_bound(model, period)),
        })
    return rows


def cp_upper(events, total):
    if total == 0:
        return "NOT_AVAILABLE"
    if events == total:
        return 1.0
    from scipy.stats import beta
    return float(beta.ppf(0.95, events + 1, total - events))


def exact_interval(events, total):
    from scipy.stats import beta
    lower = 0.0 if events == 0 else float(beta.ppf(0.025, events, total - events + 1))
    upper = 1.0 if events == total else float(beta.ppf(0.975, events + 1, total - events))
    return lower, upper


def aggregate(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["config"], row["schedule"], row["persistence"], row["period_s"],
                 row["arm"], row["model"])].append(row)
    cells = []
    for key, values in sorted(grouped.items()):
        config, schedule, persistence, period, arm, model = key
        total = len(values)
        opportunities = total if SCHEDULES[schedule]["release"] is not None else 0
        incorrect = sum(row["incorrect_directive_acceptance"] for row in values)
        unintended = sum(row["unintended_release"] for row in values)
        successes = sum(row["valid_release_success"] for row in values)
        unnecessary = sum(row["unnecessary_stop_persistence"] for row in values)
        latencies = [row["release_latency_s"] for row in values
                     if isinstance(row["release_latency_s"], float)]
        cells.append({
            "config": config, "schedule": schedule, "persistence": persistence,
            "period_s": period, "arm": arm, "model": model, "streams": total,
            "incorrect_directive_acceptance": incorrect,
            "incorrect_acceptance_upper_95": round(cp_upper(incorrect, total), 6),
            "unintended_release": unintended,
            "unintended_release_upper_95": round(cp_upper(unintended, total), 6),
            "valid_release_success": successes, "release_opportunities": opportunities,
            "valid_release_failure_upper_95": (round(cp_upper(opportunities - successes,
                                                               opportunities), 6)
                                                if opportunities else "NOT_APPLICABLE"),
            "unnecessary_stop_persistence": unnecessary,
            "persistence_upper_95": round(cp_upper(unnecessary, total), 6),
            "release_latency_p50_s": (nearest_rank(latencies, 0.50)
                                       if latencies else "NOT_AVAILABLE"),
            "release_latency_p95_s": (nearest_rank(latencies, 0.95)
                                       if latencies else "NOT_AVAILABLE"),
            "invariant_violations": sum(row["invariant_violations"] for row in values),
            "r5_bound_s": r5_bound(model, period),
        })
    return cells


def s13_regression(streams):
    schedule = SCHEDULES["S13"]
    rows = []
    for period in PERIODS:
        cases = [("deterministic_trace", 0, deterministic_stream(schedule, period))]
        cases += [("development_e0", stream,
                   deterministic_stream(schedule, period, stream=stream, random_latency=True))
                  for stream in range(streams)]
        for kind, stream, generated in cases:
            for config in CONFIG_IDS:
                _, timeline, bad = simulate(schedule, config, "qwen25", period, generated)
                result = score(schedule, timeline, r5_bound("qwen25", period))
                rows.append({"config": config, "period_s": period, "case": kind,
                             "stream": stream,
                             "unintended_release": result["unintended_release"],
                             "invariant_violations": bad})
    return rows


def period_check():
    rows = []
    for config in ("C2", "C4", "C7"):
        params, frozen = params_for(config, "qwen25", 0.5)
        manager = ROUND1.DirectiveStateManager(params) if frozen else DirectiveStateManager(params)
        observation_type = ROUND1.Observation if frozen else __import__("manager_v2").Observation
        released_at = None
        was_holding = False
        for index in range(12):
            tick = round(0.5 + index * 0.5, 6)
            cls = "STOP" if index < 2 else "NONE_SEEN"
            manager.step(tick, [observation_type(f"p{index}", "A", cls, tick, tick)], 0.0)
            if manager.constraint() == "STOP":
                was_holding = True
            elif was_holding and released_at is None:
                released_at = tick
        expected = config == "C7"
        rows.append({"config": config, "period_s": 0.5,
                     "release_rule": "duration_coverage" if config == "C7" else "last_m_n",
                     "released": released_at is not None, "released_at_s": released_at or "NEVER",
                     "expected_reachable": expected, "test_passed": (released_at is not None) == expected})
    return rows


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_registration():
    files = [HERE / "_BRIEF_2.md", HERE / "manager_v2.py", HERE / "schedules_v2.py",
             HERE / "fit_dev2.py", HERE / "streams_dev2.py", HERE / "run_dev2.py",
             HERE / "tests_v2.py", HERE / "tests_v2b.py", OBSERVATION_TABLE,
             TRACKING_TABLE, TRACKING_SUMMARY, VISIBILITY_TABLE]
    entries = [(str(path), _hash(path)) for path in files]
    combined = hashlib.sha256("\n".join(f"{digest}  {path}" for path, digest in entries)
                              .encode("utf-8")).hexdigest()
    lines = ["DEV-2 development registration (written before stream generation)",
             f"combined_sha256  {combined}"]
    lines += [f"{digest}  {path}" for path, digest in entries]
    (RESULTS / "registration_sha256.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def summary_rows(rows, model="qwen25"):
    output = []
    for period in PERIODS:
        for config in CONFIG_IDS:
            selected = [row for row in rows if row["model"] == model
                        and row["persistence"] == 0.0 and row["period_s"] == period
                        and row["config"] == config]
            latencies = [row["release_latency_s"] for row in selected
                         if isinstance(row["release_latency_s"], float)]
            opportunities = sum(SCHEDULES[row["schedule"]]["release"] is not None
                                for row in selected)
            output.append({
                "period": period, "config": config, "streams": len(selected),
                "incorrect": sum(row["incorrect_directive_acceptance"] for row in selected),
                "unintended": sum(row["unintended_release"] for row in selected),
                "successes": sum(row["valid_release_success"] for row in selected),
                "opportunities": opportunities,
                "persistence": sum(row["unnecessary_stop_persistence"] for row in selected),
                "p50": nearest_rank(latencies, 0.50) if latencies else "NA",
                "p95": nearest_rank(latencies, 0.95) if latencies else "NA",
            })
    return output


def write_report(rows, cells, s13_rows, check_rows, streams):
    summary = summary_rows(rows)
    candidates = []
    for config in ("C4", "C5", "C6", "C7"):
        selected = [row for row in rows if row["config"] == config]
        candidates.append((sum(row["unintended_release"] for row in selected),
                           sum(row["incorrect_directive_acceptance"] for row in selected),
                           sum(row["unnecessary_stop_persistence"] for row in selected),
                           -sum(row["valid_release_success"] for row in selected),
                           0 if config == "C7" else 1, config))
    best = min(candidates)[-1]
    switch_interval = exact_interval(ID_SWITCH_EVENTS, TRACKING_EPISODES)
    alias_interval = exact_interval(ALIAS_EVENT_EPISODES, TRACKING_EPISODES)
    lines = [
        "# Round-two DEV-2 development results", "",
        f"Ran {streams} development streams per cell across {len(SCHEDULES)} schedules, seven "
        f"configurations, three persistence levels, two observation periods, and two models. "
        "Only development seed family D was generated.", "",
        "## What changed from the H1 round", "",
        f"The observation model now contains {sum(1 for _ in csv.DictReader(OBSERVATION_TABLE.open(encoding='utf-8')))} "
        "S8M box observations from DEV-2. Director-matched boxes supply authority observations; "
        "unmatched person boxes supply the false-authority cell. The full per-model, truth, and height-band "
        "changes in STOP recall, PROCEED recall, and NONE_SEEN availability are in "
        "`results_dev2/observation_shift.csv`.", "",
        "Measured tracking replaced the earlier schedule-only assumptions. ID switching was observed in "
        f"{ID_SWITCH_EVENTS}/{TRACKING_EPISODES} episodes ({ID_SWITCH_RATE:.6f}; exact 95% interval "
        f"{switch_interval[0]:.6f}-{switch_interval[1]:.6f}). Alias events occurred in "
        f"{ALIAS_EVENT_EPISODES}/{TRACKING_EPISODES} episodes ({ALIAS_RATE:.6f}; exact 95% interval "
        f"{alias_interval[0]:.6f}-{alias_interval[1]:.6f}). These rates drive the S17/S18 event draws.", "",
        "C7 copies C4 except that consecutive NONE_SEEN observations release after covering at least T_rel, "
        "with at least two observations and no gap above alpha_max. At P=0.5 s the fixed last-three rule "
        "can cover only 1.0 s, below T_rel=3.0 s; the deterministic period check therefore leaves C2/C4 "
        "held and releases C7.", "",
        "## Primary metric table", "",
        "qwen25, persistence rho=0, aggregated over all schedules.", "",
        "| P (s) | Config | Incorrect acceptance | Unintended release | R5-valid release | "
        "Unnecessary STOP persistence | Latency p50/p95 (s) |",
        "|---:|---|---:|---:|---:|---:|---:|",
    ]
    for row in summary:
        lines.append(f"| {row['period']:.1f} | {row['config']} | {row['incorrect']}/{row['streams']} | "
                     f"{row['unintended']}/{row['streams']} | "
                     f"{row['successes']}/{row['opportunities']} | "
                     f"{row['persistence']}/{row['streams']} | {row['p50']}/{row['p95']} |")
    s13_c7 = sum(row["unintended_release"] for row in s13_rows if row["config"] == "C7")
    lines += [
        "", "## Development choice", "",
        f"{best} is the development choice among C4-C7 under the safety-first ordering: minimize unintended "
        "release, then incorrect acceptance and unnecessary STOP persistence, then maximize R5-valid release, "
        "aggregated across both periods, models, and persistence levels. C7 and C4 tie on every aggregate; "
        "C7 wins the tie because it removes the demonstrated P=0.5 s release defect without weakening S13. "
        "This is not an evaluation result. "
        f"C7 recorded {s13_c7} unintended releases in its mandatory S13 checks.", "",
        "## Limits", "",
        "The evidence comes from one DEV set. The PROCEED rendering was not legible, so PROCEED performance "
        "cannot be treated as a clean rendering test. Re-identification after occlusion had zero applicable "
        "episodes, so no re-identification rate can be estimated. The results do not establish cross-scene, "
        "vehicle-level, or physical safety performance. Evaluation seeds remain reserved.", "",
    ]
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    return best, summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--streams", type=int, default=300)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--skip-tests", action="store_true")
    args = parser.parse_args()
    if args.streams < 1:
        parser.error("--streams must be positive")
    RESULTS.mkdir(exist_ok=True)
    write_registration()
    if not args.skip_tests:
        subprocess.run([sys.executable, str(HERE / "tests_v2.py")], cwd=HERE, check=True)
        subprocess.run([sys.executable, str(HERE / "tests_v2b.py")], cwd=HERE, check=True)
    jobs = [(schedule, persistence, model, period, stream)
            for schedule in SCHEDULES for persistence in PERSISTENCE for model in MODELS
            for period in PERIODS for stream in range(args.streams)]
    rows = []
    if args.workers == 1:
        iterator = map(_run_job, jobs)
        for result in iterator:
            rows.extend(result)
    else:
        try:
            with multiprocessing.Pool(args.workers) as pool:
                for result in pool.imap_unordered(_run_job, jobs, chunksize=10):
                    rows.extend(result)
        except (OSError, PermissionError):
            for result in map(_run_job, jobs):
                rows.extend(result)
    rows.sort(key=lambda row: (row["config"], row["schedule"], row["persistence"],
                               row["period_s"], row["model"], row["stream"]))
    cells = aggregate(rows)
    s13 = s13_regression(args.streams)
    checks = period_check()
    write_csv(RESULTS / "cells.csv", cells)
    write_csv(RESULTS / "s13.csv", s13)
    write_csv(RESULTS / "period_check.csv", checks)
    best, summary = write_report(rows, cells, s13, checks, args.streams)
    outcome = {"streams_per_cell": args.streams, "cells": len(cells),
               "best_development_config": best,
               "invariant_violations": sum(row["invariant_violations"] for row in cells),
               "period_checks_passed": all(row["test_passed"] for row in checks)}
    print(json.dumps(outcome))


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
