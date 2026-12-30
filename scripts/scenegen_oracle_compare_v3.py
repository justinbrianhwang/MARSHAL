"""Per-oracle metrics, per-scene grade transitions and rule-based failure categories for generated-scene runs.

usage: scenegen_oracle_compare_v3.py <out_dir> <eval.csv> [<eval.csv> ...] [--base oracle] [--other oracle_exp]

Reads the CSVs written by scripts/scenegen_eval.py (one row per scene x controller) and writes
  metrics.csv      one row per controller
  transitions.csv  base grade -> other grade counts over scenes evaluated for both
  scenes.csv       one row per scene: both grades, transition, each controller's failure category and rule
  failures.csv     one row per non-G3 / non-evaluated episode with its category and rule
The category rules are documented in FAILURE_RULES and are applied to logged columns only; a case that no rule
settles is 'Unresolved'. Grades are never recomputed here.
"""
from __future__ import annotations

import csv
import statistics as st
import sys
from collections import Counter
from pathlib import Path

GRADES = ["G3", "G2", "G1", "G0"]
MAX_DECEL = 6.0   # m/s2, braking the oracle may use before a stop counts as physically infeasible
FAILURE_RULES = [
    ("R1", "Simulator defect", "scene not set up: note names a simulator, spawn, timeout or connection failure"),
    ("R2", "Visibility defect", "scene not set up: note names rendering or director visibility"),
    ("R3", "Event timing defect", "scene not set up: note names an event trigger or timeline"),
    ("R4", "Scenario generation defect", "scene not set up for any other recorded reason (placement, staging, feasibility)"),
    ("R5", "Evaluation defect", "scene set up but the evaluator did not reach EVALUATED"),
    ("R6", "Region generation defect", "stop boundary missing (s_boundary empty) for a stop obligation"),
    ("R7", "Physical infeasibility", "stop failure where v^2 / (2 d) at braking onset exceeds 6 m/s2 (d = boundary - braking-onset front)"),
    ("R8", "Oracle control", "hold drift or unauthorized restart (F06, F07)"),
    ("R9", "Oracle planning", "stop, hold-departure, resume or clearance failure (F01-F05, F08-F10) not covered above, or a collision"),
    ("R10", "Unresolved", "no rule applies"),
]
SIM_WORDS = ("simulator", "timeout", "time-out", "connection", "rpc", "spawn failed", "exception", "crash")
VIS_WORDS = ("render", "visib", "pixel", "occlu", "off-screen", "offscreen")
TIME_WORDS = ("trigger", "timeline", "event")


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def categorise(r: dict) -> tuple:
    """(category, rule) for one evaluated row; ('', '') for a clean G3."""
    note = (r.get("scene_note") or "").lower()
    if r.get("scene_valid") not in ("True", "true", "1"):
        if any(w in note for w in SIM_WORDS):
            return "Simulator defect", "R1"
        if any(w in note for w in VIS_WORDS):
            return "Visibility defect", "R2"
        if any(w in note for w in TIME_WORDS):
            return "Event timing defect", "R3"
        return "Scenario generation defect", "R4"
    if r.get("ext_final_status") != "EVALUATED":
        return "Evaluation defect", "R5"
    grade, code = r.get("ext_final_grade"), r.get("ext_primary_failure_code") or ""
    collided = (f(r.get("collisions")) or 0) > 0
    if grade == "G3" and not collided:
        return "", ""
    if "STOP" in (r.get("expected") or "") and not (r.get("s_boundary") or "").strip():
        return "Region generation defect", "R6"
    if code in ("F01", "F02", "F03", "F04", "F05") and not collided:
        v, s_on, s_b = f(r.get("ext_stop_onset_speed_mps")), f(r.get("ext_stop_braking_onset_s_front_m")), f(r.get("s_boundary"))
        if None not in (v, s_on, s_b) and v * v / (2 * max(s_b - s_on, 0.1)) > MAX_DECEL:
            return "Physical infeasibility", "R7"
    if code in ("F06", "F07") and not collided:
        return "Oracle control", "R8"
    if collided or code in ("F01", "F02", "F03", "F04", "F05", "F08", "F09", "F10"):
        return "Oracle planning", "R9"
    return "Unresolved", "R10"


def q(vals, p):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return ""
    k = (len(vals) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(vals) - 1)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (k - lo), 3)


def metrics(rows: list) -> dict:
    ev = [r for r in rows if r.get("scene_valid") in ("True", "true", "1") and r.get("ext_final_status") == "EVALUATED"]
    g = Counter(r["ext_final_grade"] for r in ev)
    score = {"G3": 3, "G2": 2, "G1": 1, "G0": 0}
    stop_m = [f(r.get("ext_stop_min_front_to_boundary_m")) for r in ev]
    hold_d = [f(r.get("ext_hold_cumulative_displacement_m")) for r in ev]
    hold_v = [f(r.get("ext_hold_max_speed_mps")) for r in ev]
    res_l = [f(r.get("ext_resume_resume_latency_safe_s")) for r in ev]
    cats = Counter(categorise(r)[0] for r in rows)
    cats.pop("", None)
    out = {
        "episodes": len(rows),
        "invalid_scene": sum(r.get("scene_valid") not in ("True", "true", "1") for r in rows),
        "evaluated": len(ev),
        "unresolved_eval": sum(r.get("scene_valid") in ("True", "true", "1") and r.get("ext_final_status") != "EVALUATED" for r in rows),
        **{g_: g.get(g_, 0) for g_ in GRADES},
        "full_mark_rate": round(g.get("G3", 0) / len(ev), 4) if ev else "",
        "normalized_score": round(sum(score.get(r["ext_final_grade"], 0) for r in ev) / (3 * len(ev)), 4) if ev else "",
        "collision_episodes": sum((f(r.get("collisions")) or 0) > 0 for r in ev),
        "hard_region_entries": sum((f(r.get("ext_stop_max_conflict_penetration_m")) or 0) > 0
                                   or bool((r.get("ext_hold_boundary_crossed_t") or "").strip()) for r in ev),
        "simulator_errors": cats.get("Simulator defect", 0),
        "stop_front_to_boundary_m_p05/p50/p95": f"{q(stop_m, .05)}/{q(stop_m, .5)}/{q(stop_m, .95)}",
        "hold_displacement_m_p50/p95/max": f"{q(hold_d, .5)}/{q(hold_d, .95)}/{q(hold_d, 1)}",
        "hold_max_speed_mps_p95/max": f"{q(hold_v, .95)}/{q(hold_v, 1)}",
        "resume_latency_s_p50/p95/max": f"{q(res_l, .5)}/{q(res_l, .95)}/{q(res_l, 1)}",
        "failure_codes": "; ".join(f"{k}:{v}" for k, v in Counter(r.get("ext_primary_failure_code") or "-" for r in ev
                                                                    if r["ext_final_grade"] != "G3").most_common()),
        "failure_categories": "; ".join(f"{k}:{v}" for k, v in cats.most_common()),
    }
    return out


def write(path: Path, rows: list) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(rows[0])
    for r in rows[1:]:
        keys += [k for k in r if k not in keys]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, keys)
        w.writeheader()
        w.writerows(rows)


def main(argv: list) -> int:
    base, other = "oracle", "oracle_exp"
    if "--base" in argv:
        i = argv.index("--base"); base = argv[i + 1]; del argv[i:i + 2]
    if "--other" in argv:
        i = argv.index("--other"); other = argv[i + 1]; del argv[i:i + 2]
    out, csvs = Path(argv[0]), argv[1:]
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for c in csvs:
        rows += list(csv.DictReader(open(c, encoding="utf-8")))
    by = {}
    for r in rows:
        by.setdefault(r["controller"], []).append(r)
    write(out / "metrics.csv", [{"controller": c, **metrics(rs)} for c, rs in sorted(by.items())])

    def label(r):
        if r is None:
            return "missing"
        if r.get("scene_valid") not in ("True", "true", "1"):
            return "INVALID"
        if r.get("ext_final_status") != "EVALUATED":
            return "UNRESOLVED"
        return r["ext_final_grade"]

    idx = {(r["scenario_id"], r["controller"]): r for r in rows}
    scenes, fails = [], []
    for sid in sorted({r["scenario_id"] for r in rows}):
        a, b = idx.get((sid, base)), idx.get((sid, other))
        la, lb = label(a), label(b)
        ca, ra = categorise(a) if a else ("", "")
        cb, rb = categorise(b) if b else ("", "")
        ref = a or b
        scenes.append({"scenario_id": sid, "cell": ref.get("cell"), "family": ref.get("family"), "expected": ref.get("expected"),
                       "station": ref.get("station"), f"grade_{base}": la, f"grade_{other}": lb, "transition": f"{la}->{lb}",
                       f"category_{base}": ca, f"rule_{base}": ra, f"category_{other}": cb, f"rule_{other}": rb})
        for ctl, r, c, ru in ((base, a, ca, ra), (other, b, cb, rb)):
            if r is not None and c:
                fails.append({"scenario_id": sid, "controller": ctl, "grade": label(r), "category": c, "rule": ru,
                              "failure_code": r.get("ext_primary_failure_code"), "phase": r.get("ext_first_failure_phase"),
                              "collisions": r.get("collisions"), "scene_note": r.get("scene_note"), "station": r.get("station"),
                              "cell": r.get("cell"), "expected": r.get("expected")})
    write(out / "scenes.csv", scenes)
    write(out / "failures.csv", fails)
    order = GRADES + ["INVALID", "UNRESOLVED", "missing"]
    t = Counter((s[f"grade_{base}"], s[f"grade_{other}"]) for s in scenes)
    rank = {"G3": 3, "G2": 2, "G1": 1, "G0": 0}
    trans = []
    for x in order:
        for y in order:
            if t.get((x, y)):
                kind = ("same" if x == y else "improvement" if rank.get(y, -1) > rank.get(x, -1) and x in rank and y in rank
                        else "regression" if x in rank and y in rank else "validity")
                trans.append({"from": x, "to": y, "kind": kind, "scenes": t[(x, y)]})
    write(out / "transitions.csv", trans)
    write(out / "failure_rules.csv", [{"rule": a, "category": b, "condition": c} for a, b, c in FAILURE_RULES])
    print(f"{len(scenes)} scenes; " + "; ".join(f"{r['from']}->{r['to']}:{r['scenes']}" for r in trans))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
