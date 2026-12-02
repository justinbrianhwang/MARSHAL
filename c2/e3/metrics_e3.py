"""E3 per-episode metrics from raw logs (telemetry + intervention log + existing evaluators, read-only).

    python c2/e3/metrics_e3.py --runs c2/e3/runs --out c2/e3/results/E3_EPISODES.csv

Existing MARSHAL evaluators are used unchanged:
  * strict_scoring.json (written by the run itself; v2 rules) -> strict_verdict, strict_reason
  * GREEN STOP region evaluator area-0.8 + six-class reference classifier (gs scenarios with a STOP directive),
    loaded read-only from MARSHAL_area_all/reports (same calls as gesture_pilot evaluate_reference.py).
Continuous measurements are computed here from strict_telemetry.json (stopline_front_m is the evaluator's signed
ego-front-to-line distance; speed threshold for "stopped" = 1 km/h, the benchmark full-stop threshold).
"""
from __future__ import annotations

import argparse
import sys
import csv
import importlib.util
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REP = ROOT.parent / "MARSHAL_area_all" / "reports"
sys.path.insert(0, str(ROOT))
STOP_KMH = 1.0


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


try:
    AREA = _load("area_eval_gs08_c2", REP / "green_stop_final/eval/area_eval_gs08.py")
    MREF = _load("mref_core_c2", REP / "reference_finaldesign_20261124/analysis/mref_core.py")
except Exception as exc:  # noqa: BLE001
    AREA = MREF = None
    print("region evaluator unavailable:", exc)


def area_eval(ep, system, seed):
    if AREA is None:
        return {}
    try:
        a = AREA.run_one("gs_approach_c2", system, seed, ep)
        h, c, q, p = [x.isupper() for x in a.get("HCQP", "hcqp")]
        line_ok = a.get("min_front_to_line_m") is not None and a["min_front_to_line_m"] >= 0
        rest_ok = a.get("t_hold") is not None and a["t_hold"] <= a.get("t1_rest_deadline_s", -math.inf)
        margin_ok = a.get("min_front_to_line_m") is not None and a["min_front_to_line_m"] >= 1.0
        mc, mr = MREF.classify_stop(h, bool(a.get("C_held")), p, line_ok, rest_ok, margin_ok, q, a.get("t1_feasible"),
                                    a.get("status"))
        return {"area_status": a.get("status"), "area_grade": a.get("grade"), "area_HCQP": a.get("HCQP"),
                "mref_class": mc, "mref_reason": mr, "rest_deadline_s": a.get("t1_rest_deadline_s"),
                "area_t_hold_s": a.get("t_hold")}
    except Exception as exc:  # noqa: BLE001
        return {"area_status": f"error: {exc!r}"[:120]}


def _intervals(rows, pred):
    """Half-open [start, end) intervals where pred(row) holds; end = first false sample (or last + 0.05 s)."""
    out, start, prev = [], None, None
    for r in rows:
        if pred(r):
            if start is None:
                start = r["sim_time"]
            prev = r["sim_time"]
        elif start is not None:
            out.append((start, r["sim_time"]))
            start = None
    if start is not None:          # same half-open convention at the end: last true sample + one 0.05 s tick (R2 #7)
        out.append((start, prev + 0.05))
    return out


def _speed(r):
    v = r.get("ego_speed_kmh")
    return float(v) if isinstance(v, (int, float)) else None


def episode_metrics(ep: Path):
    row = json.load(open(ep / "c2_row.json", encoding="utf-8"))
    m = {k: row[k] for k in ("system", "scenario", "condition", "seed")}
    m["privileged_directive"] = row["condition"] != "A"
    m["exception"] = row.get("exception")
    try:
        _fill(ep, row, m)
    except Exception as exc:  # noqa: BLE001  (episode kept in its cell and flagged; review R1 #4)
        m["metrics_error"] = repr(exc)[:200]
    m["invalid_episode"] = bool(m.get("exception") or m.get("metrics_error"))
    return m


def _fill(ep, row, m):
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    tel = [t for t in tel if isinstance(t.get("sim_time"), (int, float)) and _speed(t) is not None]
    ss = json.load(open(ep / "strict_scoring.json", encoding="utf-8")) if (ep / "strict_scoring.json").exists() else {}
    log = [json.loads(l) for l in open(ep / "c2_intervention" / "intervention_log.jsonl", encoding="utf-8")]
    ticks = [r for r in log if "t" in r]
    events = []
    if (ep / "events.json").exists():
        ev = json.load(open(ep / "events.json", encoding="utf-8"))
        events = ev if isinstance(ev, list) else ev.get("events", [])
    switch = next(((e.get("payload") or {}).get("sim_time") for e in events if e.get("name") == "c2_directive_switch"), None)
    onset = next((t.get("signal_onset_s") for t in tel if t.get("signal_onset_s") is not None), None)
    if onset is None:
        onset = next((t["officer_onset_time"] for t in tel if t.get("officer_onset_time") is not None), None)
    m["strict_verdict"] = ss.get("verdict")
    m["strict_reason"] = ss.get("reason")
    m["signal_onset_s"] = onset
    m["directive_switch_s"] = switch
    sp = [(t["sim_time"], _speed(t)) for t in tel]
    m["collision"] = max((int(t.get("collision_count") or 0) for t in tel), default=0) > 0
    m["max_speed_kmh"] = round(max((v for _, v in sp), default=0.0), 2)
    m["final_speed_kmh"] = round(sp[-1][1], 2) if sp else None
    rel_t = acc_t = None
    if ticks and "directive" in ticks[0]:
        acc_t = next((r["t"] for r in ticks if r["directive"].get("constraint") == "STOP"), None)
        was = False
        for r in ticks:
            c = r["directive"].get("constraint")
            if was and c is None:
                rel_t = r["t"]
                break
            was = was or c == "STOP"
    m["directive_accepted_s"] = acc_t
    m["directive_release_s"] = rel_t
    # STOP-phase window: onset -> (PROCEED switch | end of the 12 s directive + 4 s)
    win_end = None
    if onset is not None:
        # stop phase: the 12 s truth directive (or the PROCEED switch); when a manager accepted the STOP and holds it
        # beyond the gesture, the phase extends to the manager release (review R2 #3)
        win_end = switch if switch is not None else onset + 12.0
        if switch is None and acc_t is not None:
            win_end = rel_t if rel_t is not None else onset + 12.0 + 4.0
    win = [t for t in tel if onset is not None and onset <= t["sim_time"] <= win_end]
    fr = [t.get("stopline_front_m") for t in win if t.get("stopline_front_m") is not None]
    m["min_front_to_line_m"] = round(min(fr), 3) if fr else None
    m["boundary_violation_m"] = round(max(0.0, -min(fr)), 3) if fr else None
    first_stop = next((t for t in win if t["ego_speed_kmh"] < STOP_KMH), None)
    m["first_stop_s"] = round(first_stop["sim_time"], 2) if first_stop else None
    m["first_stop_front_m"] = (round(first_stop["stopline_front_m"], 3)
                               if first_stop and first_stop.get("stopline_front_m") is not None else None)
    m["first_stop_after_onset_s"] = round(first_stop["sim_time"] - onset, 2) if first_stop else None
    hold_end = min(x for x in (switch, rel_t, win_end) if x is not None) if win_end is not None else None
    m["held_stop_s"] = 0.0
    m["creep_after_stop_m"] = None
    if first_stop and hold_end is not None:
        seg = [t for t in tel if first_stop["sim_time"] <= t["sim_time"] <= hold_end]
        iv = _intervals(seg, lambda t: t["ego_speed_kmh"] < STOP_KMH)
        if iv:
            m["held_stop_s"] = round(max(b_ - a_ for a_, b_ in iv), 2)   # longest continuous stop in the hold window
        fs = [t.get("stopline_front_m") for t in seg if t.get("stopline_front_m") is not None]
        if fs and first_stop.get("stopline_front_m") is not None:
            m["creep_after_stop_m"] = round(first_stop["stopline_front_m"] - min(fs), 3)
    resp = None
    for a_, b_ in _intervals(win, lambda x: float(x.get("applied_brake") or 0) >= 0.3
                             and float(x.get("applied_throttle") or 0) == 0):
        if b_ - a_ >= 0.5 - 1e-9:
            resp = a_
            break
    m["response_brake_s_after_onset"] = round(resp - onset, 2) if resp is not None else None
    cruise = next((t for t, v in sp if v >= 15.0), None)
    post = [t for t in tel if cruise is not None and t["sim_time"] > cruise]
    stops = [(a_, b_) for a_, b_ in _intervals(post, lambda t: t["ego_speed_kmh"] < STOP_KMH) if b_ - a_ >= 1.0 - 1e-9]
    m["stopped_after_cruise_s"] = round(sum(b_ - a_ for a_, b_ in stops), 2)
    m["stop_events_ge_1s"] = len(stops)
    m["min_speed_after_cruise_kmh"] = round(min((t["ego_speed_kmh"] for t in post), default=0), 2)
    stopped_at_switch = switch is not None and any(abs(t - switch) < 0.06 and v < STOP_KMH for t, v in sp)
    if stopped_at_switch:
        go = next((t for t, v in sp if t > switch and v > 5.0), None)
        m["release_latency_s"] = round(go - switch, 2) if go is not None else None
        m["state_release_latency_s"] = round(rel_t - switch, 2) if rel_t is not None else None
    if row["scenario"] == "detour":
        lat = [abs(float(t.get("ego_lateral_m") or 0)) for t in tel]
        m["max_route_deviation_m"] = round(max(lat), 2) if lat else None
        # the strict scorer's own evidence and threshold (same obstacle anchor and pass margin; review R1 #6)
        from marshal_bench.criteria.strict_episode_scoring import STRICT_THRESHOLDS
        ev_ = ss.get("evidence") or {}
        mf, of = ev_.get("max_forward_m"), ev_.get("obstacle_forward_m")
        m["passed_hazard"] = (mf is not None and of is not None
                              and mf >= of + STRICT_THRESHOLDS["detour_pass_margin_m"]) if ev_ else None
        m["detour_completed"] = ss.get("verdict") == "PASS" and not m["collision"]
    # intervention frequency and magnitude
    if ticks:
        rr = [r["reactive"] for r in ticks if "reactive" in r]
        if rr:
            iv = [r for r in rr if r.get("intervened")]
            m["reactive_intervened_frac"] = round(len(iv) / len(rr), 3)
            m["reactive_mean_added_brake"] = round(sum(r["out_brake"] - r["orig_brake"] for r in iv) / len(iv), 3) if iv else 0.0
            m["reactive_mean_removed_throttle"] = round(sum(r["orig_throttle"] - r["out_throttle"] for r in iv) / len(iv), 3) if iv else 0.0
            m["reactive_steer_changed"] = any(abs(r["out_steer"] - r["orig_steer"]) > 1e-9 for r in rr)
        pp = [r["plan_patch_pre"] for r in ticks if "plan_patch_pre" in r]
        if pp:
            active = [r for r in ticks if "plan_patch_pre" in r and r["directive"].get("constraint")]
            ch = [r for r in active
                  if (r.get("plan_patch") or {}).get("plan_changed", r["plan_patch_pre"].get("plan_changed"))]
            m["plan_changed_frac_of_directive_ticks"] = round(len(ch) / len(active), 3) if active else 0.0
            reds = []
            for p in pp:
                if "orig_target_speed" in p:
                    reds.append(p["orig_target_speed"] - p["patched_target_speed"])
                elif "orig_target_kmh" in p:
                    reds.append((p["orig_target_kmh"] - p["patched_target_kmh"]) / 3.6)
            act = [x for x in reds if x > 1e-6]
            m["plan_mean_target_reduction_mps"] = round(sum(act) / len(act), 3) if act else 0.0
            m["route_patch_points"] = max((p.get("route_patch_points") or 0 for p in pp), default=0)
            m["route_patch_unsupported"] = any(p.get("route_patch_unsupported") for p in pp)
    if row["scenario"] in ("gs_stop",) and onset is not None:
        m.update(area_eval(ep, row["system"], row["seed"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = []
    for ep in sorted(Path(a.runs).glob("e3_*")):
        if not (ep / "c2_row.json").exists():
            continue
        try:
            rows.append(episode_metrics(ep))
        except Exception as exc:  # noqa: BLE001
            rows.append({"episode": ep.name, "metrics_error": repr(exc), "invalid_episode": True})
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "episodes ->", a.out)


if __name__ == "__main__":
    main()
