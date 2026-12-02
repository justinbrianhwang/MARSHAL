"""Score directive-decision rules on recorded streams against the scenario's ground truth (state level only).

    $PY c2_stage4/postaudit/p2/decision_eval.py --set dev  --tune-b1            # B1 parameter grid on development
    $PY c2_stage4/postaudit/p2/decision_eval.py --set test --b1 <k_on,k_off>    # all rules on the test streams

Streams:
  dev   pilot2-4 (C4 / D4 arms, v7 channel): 8 scenarios incl. civilian, adjacent-lane and other-approach officers.
        These pilots were also used to design F3 and F5, so they favour B3-B5; they are used here only to choose B1's
        parameters and to describe the wrong-addressee cases.
  test  frozen replication c2_stage4/e4/rep/{C4,D4,N4} (fresh seeds, v7 channel): gs_stop, gs_occlusion,
        gs_stop_proceed, gs_proceed; plus p1_absent/D4 (gs_absent, fresh seeds 911-913).
  new   any folder given with --runs (e.g. post-audit closed-loop runs).

Ground truth per tick (strict_telemetry.json, aligned 1:1 with the decision ticks): the officer's displayed gesture
(officer_gesture_id, officer_active) and whether the vehicle front has passed the painted stop line
(stopline_front_m < 0). Scenario expectation (runner SCENARIOS): STOP for gs_stop, gs_occlusion, gs_stop_proceed;
no directive for the ego for gs_proceed, gs_absent, gs_civilian (a civilian gestures), gs_other_approach and
gs_adjacent_visible (the officer addresses another lane).

Episode measures:
  STOP scenarios   accepted (STOP state reached before the vehicle passed the line, within the STOP window),
                   accept_latency_s (from the gesture onset), false_release (after acceptance, any tick inside the
                   STOP window, before the line, without STOP), and for gs_stop_proceed release_latency_s (first tick
                   without any constraint after the PROCEED onset) and missed_release (none before the episode end).
  no-directive     false_stop (any STOP tick), false_constraint (any STOP / SLOW / DETOUR tick), constrained_ticks.
Error count used for B1 selection: not accepted + false release + missed release + false STOP (episodes), tie-break by
constrained ticks in no-directive episodes, then mean acceptance latency.
"""
from __future__ import annotations

import argparse
import csv
import glob
import itertools
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS = HERE.parents[2]
sys.path.insert(0, str(HERE))
import decision_replay as dr  # noqa: E402

STOP_SCEN = {"gs_stop", "gs_occlusion", "gs_stop_proceed"}
NODIR_SCEN = {"gs_proceed", "gs_absent", "gs_civilian", "gs_other_approach", "gs_adjacent_visible"}
SETS = {
    "dev": ["c2_stage4/e4/pilot2/C4", "c2_stage4/e4/pilot2/D4", "c2_stage4/e4/pilot3/C4", "c2_stage4/e4/pilot3/D4",
            "c2_stage4/e4/pilot4/C4", "c2_stage4/e4/pilot4/D4"],
    "test": ["c2_stage4/e4/rep/C4", "c2_stage4/e4/rep/D4", "c2_stage4/e4/rep/N4", "c2_stage4/e4/p1_absent/D4"],
}
RULES = ["B0", "B1", "B2", "B3", "B4", "B5"]
ABLATIONS = ["ABL_persistence", "ABL_identity", "ABL_exit_release", "ABL_retarget_release", "ABL_threshold",
             "ABL_f3", "ABL_f5"]


def scenario(ep):
    m = dr.EP_RE.match(ep.name) if hasattr(dr, "EP_RE") else None
    parts = ep.name.split("_")
    return "_".join(parts[3:-2])


def truth(ep, n):
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    assert len(tel) == n, (ep, len(tel), n)
    g = [(x.get("officer_gesture_id"), bool(x.get("officer_active"))) for x in tel]
    crossed = [x.get("stopline_front_m") is not None and x["stopline_front_m"] < 0 for x in tel]
    t = [x["sim_time"] for x in tel]
    return t, g, crossed


def score(ep, states):
    sc = scenario(ep)
    t, g, crossed = truth(ep, len(states))
    r = dict(scenario=sc)
    on = next((t[i] for i in range(len(t)) if g[i][1] and g[i][0] not in (None, "IDLE")), None)
    if sc in STOP_SCEN:
        stop_win = [i for i in range(len(t)) if g[i] == ("STOP", True) and not crossed[i]]
        acc = next((i for i in stop_win if states[i] == "STOP"), None)
        r["accepted"] = acc is not None
        r["accept_latency_s"] = round(t[acc] - on, 2) if acc is not None and on is not None else None
        r["false_release"] = acc is not None and any(states[i] != "STOP" for i in stop_win if i > acc)
        r["false_release_ticks"] = sum(states[i] != "STOP" for i in stop_win if acc is not None and i > acc)
        r["pre_onset_stop"] = any(s == "STOP" for s, ti in zip(states, t) if on is None or ti < on)
        if sc == "gs_stop_proceed":
            p_on = next((t[i] for i in range(len(t)) if g[i] == ("PROCEED", True)), None)
            rel = next((i for i in range(len(t)) if p_on is not None and t[i] >= p_on and states[i] is None), None)
            r["release_latency_s"] = round(t[rel] - p_on, 2) if rel is not None else None
            r["missed_release"] = bool(r["accepted"]) and rel is None
        errs = (not r["accepted"]) + r["false_release"] + bool(r.get("missed_release"))
    else:
        r["false_stop"] = any(s == "STOP" for s in states)
        r["false_constraint"] = any(s is not None for s in states)
        r["constrained_ticks"] = sum(s is not None for s in states)
        errs = int(r["false_stop"])
    r["errors"] = errs
    return r


def episodes(dirs):
    out = []
    for d in dirs:
        out += [Path(p) for p in sorted(glob.glob(str(WS / d / "s4_*")))]
    return out


def evaluate(eps, rules, streams=None):
    rows = []
    for ep in eps:
        s = streams[ep] if streams else dr.load_stream(ep)
        for rule in rules:
            st = dr.run_variant(rule, s)
            rows.append(dict(episode=ep.name, arm=ep.parent.name, run=ep.parent.parent.name, rule=rule,
                             **score(ep, st)))
    return rows


def summary(rows, rule):
    R = [r for r in rows if r["rule"] == rule]
    S = [r for r in R if r["scenario"] in STOP_SCEN]
    N = [r for r in R if r["scenario"] in NODIR_SCEN]
    SP = [r for r in S if r["scenario"] == "gs_stop_proceed" and r["accepted"]]
    lat = [r["accept_latency_s"] for r in S if r["accept_latency_s"] is not None]
    rel = [r["release_latency_s"] for r in SP if r.get("release_latency_s") is not None]
    return dict(rule=rule, n_stop_eps=len(S), accepted=sum(r["accepted"] for r in S),
                false_release=sum(r["false_release"] for r in S), pre_onset_stop=sum(r["pre_onset_stop"] for r in S),
                n_stop_proceed_accepted=len(SP), missed_release=sum(bool(r.get("missed_release")) for r in SP),
                median_release_latency_s=statistics.median(rel) if rel else None,
                median_accept_latency_s=statistics.median(lat) if lat else None,
                n_nodir_eps=len(N), false_stop=sum(r["false_stop"] for r in N),
                false_constraint=sum(r["false_constraint"] for r in N),
                constrained_ticks=sum(r["constrained_ticks"] for r in N), errors=sum(r["errors"] for r in R))


def write(path, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=list(SETS), default=None)
    ap.add_argument("--runs", nargs="*", default=[])
    ap.add_argument("--tune-b1", action="store_true")
    ap.add_argument("--b1", default="2,2")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--extra", nargs="*", default=[], help="additional rule names, e.g. B1:2,2 B5T:4")
    ap.add_argument("--out", required=True, help="output prefix")
    a = ap.parse_args()
    dirs = (SETS[a.set] if a.set else []) + a.runs
    eps = episodes(dirs)
    streams = {ep: dr.load_stream(ep) for ep in eps}
    if a.tune_b1:
        grid = [f"B1:{k1},{k2}" for k1, k2 in itertools.product(range(1, 11), range(1, 7))]
        rows = evaluate(eps, grid, streams)
        summ = sorted((summary(rows, g) for g in grid),
                      key=lambda s: (s["errors"], s["constrained_ticks"], s["median_accept_latency_s"] or 99))
        write(a.out + "_B1_GRID.csv", summ)
        for s in summ[:6]:
            print(s)
        print("selected:", summ[0]["rule"])
        return 0
    rules = [r if r != "B1" else f"B1:{a.b1}" for r in RULES] + (ABLATIONS if a.ablation else []) + a.extra
    rows = evaluate(eps, rules, streams)
    write(a.out + "_EPISODES.csv", rows)
    summ = [summary(rows, r) for r in rules]
    write(a.out + "_SUMMARY.csv", summ)
    for s in summ:
        print(s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
