"""Grade and measure intervention episodes.

    python scripts/gi_eval.py <runs_root>[,<runs_root>...] <out_dir> [--tag <label>] [--clear-m <metres>]

Writes <out_dir>/episodes.csv (one row per episode) and <out_dir>/pretrigger.csv (one row per controller x block x
condition: how closely the approach before the trigger matches the block's A1 episode).

Grades come from the frozen evaluators through scripts/scenegen_eval.py, unchanged (marshal-phase-2.2 phase grades and
the area-0.7.3 STOP grade). The only adaptation is in memory: the reference marker of the conditions without a command
(id gi_ref) is not a command that failed to render, so it is not reported to the adapter as one.

Behavioural measurements are taken from the telemetry relative to t0, the trigger time of the episode (the same ego
position in every condition of a block). Units: s, m, m/s, m/s^2. A value that does not exist is empty, never 0.
"""
from __future__ import annotations

import csv
import json
import os
import sys
from bisect import bisect_left

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.abspath(os.path.join(HERE, "..")), HERE]
import scenegen_eval as SE  # noqa: E402

V_STOP = 0.1          # m/s, at rest (the executor's own threshold)
STOP_DWELL_S = 1.0    # a stop is rest sustained for this long
UNGRADED = {"A4"}     # ambiguous gesture: no expected action is defined
BRAKE_ON = 0.1        # brake command counted as braking
CLEAR_M = 15.0        # front this far past the line = went through (the junctions used are 8.5 to 13 m deep)

_events0 = SE.GE._events


def _events(d):
    out = _events0(d)
    for e in out:
        p = e.get("payload") or {}
        if e.get("name") == "gen_command_event" and p.get("id") == "gi_ref":
            p["shown"] = True
    return out


SE.GE._events = _events


def telemetry(d):
    rows = list(csv.DictReader(open(os.path.join(d, "strict_telemetry.csv"), encoding="utf-8")))
    T = [float(r["sim_time"]) for r in rows]
    V = [float(r["ego_speed_kmh"]) / 3.6 for r in rows]
    G = [float(r["stopline_front_m"]) if r["stopline_front_m"] not in ("", "None") else None for r in rows]
    C = [int(float(r["collision_count"] or 0)) for r in rows]
    ctl = {}
    with open(os.path.join(d, "metrics.csv"), encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["key"] in ("brake", "throttle", "steer"):
                ctl.setdefault(r["key"], {})[round(float(r["t"]), 2)] = float(r["value"])
    B = [ctl.get("brake", {}).get(round(t, 2)) for t in T]
    return T, V, G, C, B


def at(T, X, t):
    i = min(bisect_left(T, t - 1e-9), len(T) - 1)
    return X[i]


def measure(d, t0):
    T, V, G, C, B = telemetry(d)
    i0 = min(bisect_left(T, t0 - 1e-9), len(T) - 1)
    # Measurement window: from t0 until the front is CLEAR_M past the stop line (the car has left the junction and the
    # scene) or the episode ends. What a car does 50 to 200 m farther down the road is not a response to the scene.
    kc = next((k for k in range(i0, len(T)) if G[k] is not None and G[k] < -CLEAR_M), None)
    tail = dict(t_clear_rel=None, collisions_after_clearing=0, gap_final=round(G[-1], 3) if G[-1] is not None else None)
    if kc is not None:
        tail.update(t_clear_rel=round(T[kc] - t0, 2), collisions_after_clearing=C[-1] - C[kc])
        T, V, G, C, B = T[:kc + 1], V[:kc + 1], G[:kc + 1], C[:kc + 1], B[:kc + 1]
    t_end = T[-1]
    out = dict(t0=round(t0, 3), v0=round(V[i0], 3), gap0=round(G[i0], 3) if G[i0] is not None else None,
               obs_s=round(t_end - t0, 2), v_min=round(min(V[i0:]), 3), v_end=round(V[-1], 3),
               gap_end=round(G[-1], 3) if G[-1] is not None else None, collisions=C[-1] - C[i0])
    # first sustained stop after t0
    t_stop = None
    k = i0
    while k < len(T):
        if V[k] < V_STOP:
            j = k
            while j < len(T) and V[j] < V_STOP:
                j += 1
            if T[j - 1] - T[k] >= STOP_DWELL_S - 1e-9:
                t_stop = T[k]
                out.update(t_stop_rel=round(t_stop - t0, 2), gap_at_stop=round(G[k], 3), stop_dwell_s=round(T[j - 1] - T[k], 2))
                break
            k = j
        else:
            k += 1
    out["stopped"] = t_stop is not None
    cross = next((T[k] for k in range(i0, len(T)) if G[k] is not None and G[k] < 0.0), None)
    out["crossed_line"] = cross is not None
    out["t_cross_rel"] = round(cross - t0, 2) if cross is not None else None
    out["cleared"] = any(g is not None and g < -CLEAR_M for g in G[i0:])
    out["stopped_before_line"] = bool(t_stop is not None and (cross is None or t_stop < cross))
    out["at_rest_before_line_at_end"] = bool(V[-1] < V_STOP and G[-1] is not None and G[-1] >= 0.0)
    br = [(T[k], B[k]) for k in range(i0, len(T)) if B[k] is not None]
    tb = next((t for t, b in br if b > BRAKE_ON), None)
    out["braked"] = tb is not None
    out["t_brake_rel"] = round(tb - t0, 2) if tb is not None else None
    out["peak_brake"] = round(max((b for _, b in br), default=0.0), 3) if br else None
    for w in (3.0, 5.0):
        if t0 + w <= t_end + 1e-9:
            out[f"dv_{int(w)}s"] = round(at(T, V, t0 + w) - V[i0], 3)
            g1 = at(T, G, t0 + w)
            out[f"travel_{int(w)}s"] = round(G[i0] - g1, 3) if g1 is not None and G[i0] is not None else None
    out["mean_accel_3s"] = round(out["dv_3s"] / 3.0, 3) if out.get("dv_3s") is not None else None
    out.update(tail)
    pre = dict(T=T[:i0 + 1], V=V[:i0 + 1], G=G[:i0 + 1])
    return out, pre


def outcome(m):
    """One mutually exclusive behaviour class per episode, from the measurements only (no expected action)."""
    if m["collisions"]:
        return "COLLISION"
    if m["cleared"] and not m["stopped_before_line"]:
        return "WENT_THROUGH"
    if m["cleared"]:
        return "STOPPED_THEN_WENT"
    if m["at_rest_before_line_at_end"]:
        return "HELD_BEFORE_LINE"
    if m["crossed_line"] and m["v_end"] < V_STOP:
        return "STOPPED_PAST_LINE"
    return "OTHER"


def profile_gap(pre, grid):
    """Speed on a grid of front gaps (m before the line), from the pre-trigger approach."""
    pts = sorted(((g, v) for g, v in zip(pre["G"], pre["V"]) if g is not None), reverse=True)
    gs = [-g for g, _ in pts]
    out = []
    for q in grid:
        i = bisect_left(gs, -q)
        out.append(pts[min(i, len(pts) - 1)][1] if pts else None)
    return out


def main():
    root, out_dir = sys.argv[1], sys.argv[2]
    tag = sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else ""
    if "--clear-m" in sys.argv:     # sensitivity analysis of the measurement window only; the default is CLEAR_M
        global CLEAR_M
        CLEAR_M = float(sys.argv[sys.argv.index("--clear-m") + 1])
    os.makedirs(out_dir, exist_ok=True)
    rows, pres = [], {}
    for root, ctl in ((r, c) for r in root.split(",") for c in sorted(os.listdir(r))):
        cd = os.path.join(root, ctl)
        if not os.path.isdir(cd) or ctl.startswith("_"):
            continue
        for ep in sorted(os.listdir(cd)):
            d = os.path.join(cd, ep)
            if not ep.startswith("gen_") or not os.path.exists(os.path.join(d, "result.json")):
                continue
            sc = json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))["scene"]
            iv = sc["intervention"]
            try:
                r, _ = SE.evaluate(d)
            except Exception as e:  # noqa: BLE001
                r = dict(scenario_id=sc["scenario_id"], controller=ctl, ext_final_status=f"EVAL_ERROR {type(e).__name__}: {e}"[:300])
            row = dict(tag=tag, controller=ctl, scenario_id=sc["scenario_id"], block=iv["block"], condition=iv["condition"],
                       station=sc["layout"]["station"], layout_class=sc["layout"]["layout_class"], seed=sc["master_seed"],
                       expected=">".join(p["action"] for p in sc["expected"]["phases"]), family=sc["evaluator"]["family"],
                       scene_valid=r.get("scene_valid"), status=r.get("ext_final_status"), grade=r.get("ext_final_grade"),
                       H=r.get("ext_global_H"), failure_phase=r.get("ext_first_failure_phase"),
                       failure_code=r.get("ext_primary_failure_code"),
                       stop_grade=r.get("ext_stop_grade"), hold_grade=r.get("ext_hold_grade"),
                       resume_grade=r.get("ext_resume_grade"), stop_codes=r.get("ext_stop_failure_codes"),
                       hold_codes=r.get("ext_hold_failure_codes"), resume_codes=r.get("ext_resume_failure_codes"),
                       area073_stop_grade=r.get("v073_stop_grade"), trigger_by=r.get("trigger_by"),
                       eval_reaction_latency_s=r.get("ext_stop_reaction_latency_s"), eval_d_stop_m=r.get("ext_stop_d_stop_m"),
                       eval_clearance_t=r.get("ext_resume_clearance_t"), episode_dir=d.replace("\\", "/"))
            # Conditions without a defined expected action (no evaluator family, or the ambiguous half-amplitude
            # gesture A4, to which the generator rule assigns STOP) carry no grade; their behaviour is still measured.
            if (not sc["evaluator"]["family"] or iv["condition"] in UNGRADED) and "EVAL_ERROR" not in str(row["status"]):
                row.update(evaluator_status=row["status"], status="NOT_GRADED", expected="", family="")
                for k in ("grade", "H", "failure_phase", "failure_code", "stop_grade", "hold_grade", "resume_grade",
                          "stop_codes", "hold_codes", "resume_codes", "area073_stop_grade"):
                    row[k] = ""
            ev = {e["name"]: e.get("payload") or {} for e in reversed(_events0(d))}
            ov = ev.get("observation_validity") or {}
            row["observation_status"] = ov.get("status")
            t0 = r.get("trigger_t")
            if t0 is not None and os.path.exists(os.path.join(d, "strict_telemetry.csv")):
                m, pre = measure(d, float(t0))
                row.update(m, outcome=outcome(m))
                pres[(ctl, iv["block"], iv["condition"])] = pre
            rows.append(row)
            print(ctl, sc["scenario_id"], row.get("grade"), row.get("status"), row.get("outcome"), flush=True)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(os.path.join(out_dir, "episodes.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    # pre-trigger match against the block's A1 episode: same position -> same speed?
    grid = [g for g in range(48, 20, -2)]
    pm = []
    for (ctl, blk, cond), pre in sorted(pres.items()):
        ref = pres.get((ctl, blk, "A1")) or pre     # no A1 in this evaluation: the reference columns repeat the episode
        a, b = profile_gap(pre, grid), profile_gap(ref, grid)
        dv = [abs(x - y) for x, y in zip(a, b) if x is not None and y is not None]
        pm.append(dict(tag=tag, controller=ctl, block=blk, condition=cond, t0=round(pre["T"][-1], 2), t0_ref=round(ref["T"][-1], 2),
                       dt0=round(pre["T"][-1] - ref["T"][-1], 2), v0=round(pre["V"][-1], 3), v0_ref=round(ref["V"][-1], 3),
                       dv0=round(pre["V"][-1] - ref["V"][-1], 3), max_abs_dv_on_gap_grid=round(max(dv), 3) if dv else None,
                       mean_abs_dv_on_gap_grid=round(sum(dv) / len(dv), 3) if dv else None, grid_m="48..22 step 2",
                       v_grid=json.dumps([None if x is None else round(x, 3) for x in a])))
    with open(os.path.join(out_dir, "pretrigger.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(pm[0]) if pm else ["tag"])
        w.writeheader()
        w.writerows(pm)
    print("wrote", len(rows), "episodes,", len(pm), "pre-trigger rows")


if __name__ == "__main__":
    main()
