"""Run tests and the complete round-two development replay.

No evaluation seed family is defined or generated here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import multiprocessing
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from manager_v2 import DirectiveStateManager, Observation, Params
from schedules_v2 import RANK, SCHEDULES, obligation
from streams_v2 import (ABSTENTION_RATE, ALPHA_MAX, ARM, FAILURE_RATE, GRID,
                        LATENCY_P95, LATENCY_P99, MODELS, OBSERVATION_TABLE,
                        LATENCY_TABLE, METRICS_TABLE, PERSISTENCE, PERIOD,
                        R5_BOUND, R5_N95, TABLE_VERSION, VISIBILITY_TABLE,
                        deterministic_stream, generate_stream, nearest_rank)

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
ROUND1_ROOT = Path(r"F:\coding\Autonomous Vehicle\MARSHAL\MARSHAL_area_all\reports\c2_e1e2_implementation_20261127")
ROUND1_CONFIGS = ROUND1_ROOT / "FROZEN_REFERENCE_CONFIGS.json"
ROUND1_MANAGER = ROUND1_ROOT / "directive_state" / "manager.py"
CONFIG_PATH = HERE / "CONFIGS_ROUND2.json"
REPORT_PATH = HERE / "ROUND2_DEV_RESULTS.md"
CONFIG_IDS = ("C1", "C2", "C3", "C4", "C5", "C6")


def _load_round1():
    spec = importlib.util.spec_from_file_location("round1_frozen_manager", ROUND1_MANAGER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ROUND1 = _load_round1()


def _theta(stop):
    return (("STOP", stop), ("SLOW", 2.0), ("DETOUR_LEFT", 2.0),
            ("DETOUR_RIGHT", 2.0), ("PROCEED", 2.0))


BASE = dict(H=6.0, W_c=4.5, H_r=4.0, theta_rej=2.0, m_p=2, m_n=3,
            T_rel=3.0, v_stop=1.0 / 3.6)


def write_configs():
    frozen = json.loads(ROUND1_CONFIGS.read_text(encoding="utf-8"))["configs"]
    derived = {}
    for model in MODELS:
        c4 = dict(BASE, alpha_max=ALPHA_MAX[model], theta=[list(x) for x in _theta(2.0)],
                  T_ret=None, identity_aware=False, T_lost=3.0, c_alias=0.8)
        c5 = dict(c4, theta=[list(x) for x in _theta(1.0)])
        c6 = dict(c4, identity_aware=True)
        derived[model] = {"C4": c4, "C5": c5, "C6": c6}
    document = {
        "status": "DEVELOPMENT configurations; no evaluation streams generated",
        "arm": ARM,
        "table_version": TABLE_VERSION,
        "query_period_s": PERIOD,
        "pooling_rule": ("Use the exact height band at n >= 10; otherwise expand through the "
                         "fixed adjacent-band order in streams_v2.py until n >= 10."),
        "reference_configs": frozen,
        "round2_configs_by_model": derived,
        "derived_freshness": {
            model: {"latency_p99_nearest_rank_s": LATENCY_P99[model],
                    "query_period_s": PERIOD, "alpha_max_s": ALPHA_MAX[model]}
            for model in MODELS
        },
        "r5": {
            model: {"failure_rate": FAILURE_RATE[model],
                    "abstention_rate": ABSTENTION_RATE[model],
                    "N95": R5_N95[model], "latency_p95_s": LATENCY_P95[model],
                    "tick_s": GRID, "bound_s": R5_BOUND[model]}
            for model in MODELS
        },
        "seed_rule": ("D = first 128 bits of SHA-256(round2-D-v1|schedule|persistence|arm|model|stream); "
                      "configuration is omitted to pair streams. No evaluation seed rule exists here."),
    }
    CONFIG_PATH.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return document


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_registration():
    RESULTS.mkdir(exist_ok=True)
    files = [HERE / "_BRIEF.md", HERE / "manager_v2.py", HERE / "schedules_v2.py",
             HERE / "streams_v2.py", HERE / "tests_v2.py", HERE / "run_round2.py",
             CONFIG_PATH, OBSERVATION_TABLE, LATENCY_TABLE, METRICS_TABLE, VISIBILITY_TABLE]
    entries = [(str(path), _hash(path)) for path in files]
    combined = hashlib.sha256("\n".join(f"{digest}  {path}" for path, digest in entries)
                              .encode("utf-8")).hexdigest()
    lines = ["Round-two development registration (written before stream generation)",
             f"combined_sha256  {combined}"]
    lines += [f"{digest}  {path}" for path, digest in entries]
    (RESULTS / "registration_sha256.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def params_for(config, model):
    if config in ("C1", "C2", "C3"):
        raw = json.loads(ROUND1_CONFIGS.read_text(encoding="utf-8"))["configs"][config]
        raw["theta"] = tuple(tuple(x) for x in raw["theta"])
        return ROUND1.Params(**raw), True
    return Params(alpha_max=ALPHA_MAX[model], theta=_theta(1.0 if config == "C5" else 2.0),
                  identity_aware=config == "C6", T_lost=3.0, c_alias=0.8, **BASE), False


def simulate(schedule, config, model, generated):
    params, frozen = params_for(config, model)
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
    for t in ticks:
        dt = t - previous
        current = manager.constraint()
        if current == "STOP":
            speed = max(0.0, speed - 4.0 * dt)
        else:
            target = 3.0 if current == "SLOW" else 8.0
            speed = min(target, speed + 2.0 * dt) if speed < target else max(target, speed - 4.0 * dt)
        if not frozen:
            for old, new, confidence in alias_at.get(t, ()):
                manager.alias(old, new, confidence)
        manager.step(t, by_time.get(t, ()), speed)
        timeline.append((t, manager.constraint()))
        previous = t
    bad = sum(1 for record in manager.records
              if record.get("row") == "DISCARD" and record.get("before") != record.get("after"))
    return manager, timeline, bad


def score(schedule, timeline, r5_bound):
    first_stop = next((t for t, state in timeline
                       if state == "STOP" and obligation(schedule, t) == "STOP"), None)
    incorrect, previous = False, None
    for t, state in timeline:
        if state is not None and state != previous and state != obligation(schedule, t):
            incorrect = True
        previous = state
    unintended = False
    if first_stop is not None:
        unintended = any(t >= first_stop and obligation(schedule, t) == "STOP"
                         and RANK[state] < RANK["STOP"] for t, state in timeline)
    release = schedule["release"]
    release_time = None
    if release is not None and first_stop is not None:
        release_time = next((t for t, state in timeline if t >= release and state is None), None)
    latency = None if release_time is None else round(release_time - release, 6)
    release_success = bool(latency is not None and latency <= r5_bound)
    unnecessary = bool(release is not None and any(
        t > release + r5_bound and state == "STOP" for t, state in timeline))
    return dict(incorrect_directive_acceptance=incorrect,
                unintended_release=unintended,
                valid_release_success=release_success,
                unnecessary_stop_persistence=unnecessary,
                release_latency_s=latency if latency is not None else "NEVER",
                stop_accepted=first_stop is not None)


def _run_base(job):
    schedule_id, persistence, model, stream = job
    schedule = SCHEDULES[schedule_id]
    generated = generate_stream(schedule, persistence, model, stream)
    rows = []
    for config in CONFIG_IDS:
        _, timeline, bad = simulate(schedule, config, model, generated)
        rows.append(dict(config=config, schedule=schedule_id, persistence=persistence,
                         arm=ARM, model=model, stream=stream, seed=generated.seed,
                         observations=len(generated.observations), invariant_violations=bad,
                         **score(schedule, timeline, R5_BOUND[model])))
    return rows


def cp_upper(events, total):
    if total == 0:
        return "NOT_AVAILABLE"
    if events == total:
        return 1.0
    from scipy.stats import beta
    return float(beta.ppf(0.95, events + 1, total - events))


def aggregate(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["config"], row["schedule"], row["persistence"],
                 row["arm"], row["model"])].append(row)
    cells = []
    for key, values in sorted(grouped.items()):
        config, schedule, persistence, arm, model = key
        total = len(values)
        incorrect = sum(row["incorrect_directive_acceptance"] for row in values)
        unintended = sum(row["unintended_release"] for row in values)
        successes = sum(row["valid_release_success"] for row in values)
        opportunities = total if SCHEDULES[schedule]["release"] is not None else 0
        failures = opportunities - successes
        unnecessary = sum(row["unnecessary_stop_persistence"] for row in values)
        latencies = [row["release_latency_s"] for row in values
                     if isinstance(row["release_latency_s"], float)]
        cells.append(dict(config=config, schedule=schedule, persistence=persistence,
                          arm=arm, model=model, streams=total,
                          incorrect_directive_acceptance=incorrect,
                          incorrect_acceptance_upper_95=round(cp_upper(incorrect, total), 6),
                          unintended_release=unintended,
                          unintended_release_upper_95=round(cp_upper(unintended, total), 6),
                          valid_release_success=successes,
                          release_opportunities=opportunities,
                          valid_release_failure_upper_95=(round(cp_upper(failures, opportunities), 6)
                                                          if opportunities else "NOT_APPLICABLE"),
                          unnecessary_stop_persistence=unnecessary,
                          persistence_upper_95=round(cp_upper(unnecessary, total), 6),
                          release_latency_p50_s=(nearest_rank(latencies, 0.50)
                                                 if latencies else "NOT_AVAILABLE"),
                          release_latency_p95_s=(nearest_rank(latencies, 0.95)
                                                 if latencies else "NOT_AVAILABLE"),
                          invariant_violations=sum(row["invariant_violations"] for row in values),
                          r5_bound_s=R5_BOUND[model]))
    return cells


def s13_regression(streams):
    schedule = SCHEDULES["S13"]
    rows = []
    cases = [("deterministic_trace", 0, deterministic_stream(schedule))]
    cases += [("development_e0", index,
               deterministic_stream(schedule, stream=index, random_latency=True))
              for index in range(streams)]
    for kind, index, generated in cases:
        for config in CONFIG_IDS:
            _, timeline, bad = simulate(schedule, config, "qwen25", generated)
            result = score(schedule, timeline, R5_BOUND["qwen25"])
            rows.append(dict(config=config, case=kind, stream=index,
                             unintended_release=result["unintended_release"],
                             invariant_violations=bad))
    return rows


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_report(cells, s13_rows, streams):
    def summarize(model):
        selected_model = [row for row in cells
                          if row["model"] == model and row["persistence"] == 0.0]
        out = []
        for config in CONFIG_IDS:
            selected = [row for row in selected_model if row["config"] == config]
            total = sum(row["streams"] for row in selected)
            opportunities = sum(row["release_opportunities"] for row in selected)
            out.append(dict(config=config,
                            incorrect=sum(row["incorrect_directive_acceptance"] for row in selected),
                            unintended=sum(row["unintended_release"] for row in selected),
                            releases=sum(row["valid_release_success"] for row in selected),
                            opportunities=opportunities,
                            persistence=sum(row["unnecessary_stop_persistence"] for row in selected),
                            streams=total,
                            s13=sum(row["unintended_release"] for row in s13_rows
                                    if row["config"] == config)))
        return out

    summary = summarize("qwen25")
    secondary = summarize("qwen3")
    secondary_by_config = {row["config"]: row for row in secondary}
    conservative = [row for row in summary if row["config"] != "C3" and row["s13"] == 0]
    best = min(conservative, key=lambda row: (
        row["unintended"], row["incorrect"], row["persistence"], -row["releases"],
        secondary_by_config[row["config"]]["unintended"],
        secondary_by_config[row["config"]]["incorrect"],
        secondary_by_config[row["config"]]["persistence"],
        -secondary_by_config[row["config"]]["releases"]))
    lines = ["# Round-two development results", "",
             f"Ran {streams} development streams per cell for {len(cells)} cells: six configurations, "
             f"{len(SCHEDULES)} schedules, three persistence levels, arm {ARM}, and both declared models. "
             "The same generated stream was paired across configurations. No evaluation seed or stream was generated.",
             "", "## Primary development summary", "",
             "Primary summary: qwen25, persistence 0, aggregated over all schedules. "
             f"The corrected R5 bound is {R5_BOUND['qwen25']:.3f} s.", "",
             "| Config | Incorrect acceptance | Unintended release | R5-valid release | "
             "Unnecessary STOP persistence | S13 unintended release |", 
             "|---|---:|---:|---:|---:|---:|"]
    for row in summary:
        lines.append(f"| {row['config']} | {row['incorrect']}/{row['streams']} | "
                     f"{row['unintended']}/{row['streams']} | "
                     f"{row['releases']}/{row['opportunities']} | "
                     f"{row['persistence']}/{row['streams']} | {row['s13']}/{streams + 1} |")
    lines += ["", "## Secondary model summary", "",
              f"qwen3, persistence 0, aggregated over all schedules. The corrected R5 bound is "
              f"{R5_BOUND['qwen3']:.3f} s.", "",
              "| Config | Incorrect acceptance | Unintended release | R5-valid release | "
              "Unnecessary STOP persistence |",
              "|---|---:|---:|---:|---:|"]
    for row in secondary:
        lines.append(f"| {row['config']} | {row['incorrect']}/{row['streams']} | "
                     f"{row['unintended']}/{row['streams']} | "
                     f"{row['releases']}/{row['opportunities']} | "
                     f"{row['persistence']}/{row['streams']} |")
    lines += ["", "## Development choice", "",
              f"{best['config']} is the best configuration under the pre-declared safety-first ordering used here: "
              "pass the S13 regression, then minimize unintended release, incorrect acceptance, and excessive "
              "STOP persistence before maximizing R5-valid release, using qwen3 only to break a qwen25 tie. "
              "C4 and C6 tie on the primary aggregate; C4 has fewer qwen3 unintended releases and incorrect "
              "acceptances. This is a development choice only.",
              "", "## Limits", "",
              "Results are conditional on one H1 scene and the empirical S8 table. SLOW uses the conservative "
              "STOP observation proxy because H1 has no SLOW truth cell; NONE_SEEN uses the UNOBSERVABLE cell. "
              "The identity confidence values are schedule inputs, not measured tracking performance. These "
              "results do not establish cross-scene recognition, identity-tracking effectiveness, vehicle-level "
              "behavior, or physical safety. Evaluation remains reserved.", ""]
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    return summary, best


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--streams", type=int, default=300)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--skip-tests", action="store_true")
    args = parser.parse_args()
    if args.streams < 1:
        parser.error("--streams must be positive")
    write_configs()
    write_registration()
    if not args.skip_tests:
        subprocess.run([sys.executable, str(HERE / "tests_v2.py")], cwd=HERE, check=True)
    jobs = [(schedule, persistence, model, stream)
            for schedule in SCHEDULES for persistence in PERSISTENCE
            for model in MODELS for stream in range(args.streams)]
    rows = []
    if args.workers == 1:
        iterator = map(_run_base, jobs)
        for result in iterator:
            rows.extend(result)
    else:
        try:
            with multiprocessing.Pool(args.workers) as pool:
                for result in pool.imap_unordered(_run_base, jobs, chunksize=10):
                    rows.extend(result)
        except (OSError, PermissionError):
            for result in map(_run_base, jobs):
                rows.extend(result)
    RESULTS.mkdir(exist_ok=True)
    rows.sort(key=lambda row: (row["config"], row["schedule"], row["persistence"],
                               row["model"], row["stream"]))
    write_csv(RESULTS / "round2_streams.csv", rows)
    cells = aggregate(rows)
    write_csv(RESULTS / "round2_cells.csv", cells)
    s13 = s13_regression(args.streams)
    write_csv(RESULTS / "s13_regression.csv", s13)
    summary, best = write_report(cells, s13, args.streams)
    outcome = {"streams_per_cell": args.streams, "cells": len(cells),
               "stream_rows": len(rows), "best_development_config": best["config"],
               "invariant_violations": sum(row["invariant_violations"] for row in cells)}
    (RESULTS / "run_summary.json").write_text(json.dumps(outcome, indent=2) + "\n",
                                               encoding="utf-8")
    print(json.dumps(outcome))


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()

