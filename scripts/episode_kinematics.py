"""Per-episode driving measures from the recorded telemetry (no grading involved).

    python scripts/episode_kinematics.py <runs_root> <system> <out_csv>

speed: strict_telemetry.csv (0.05 s ticks). Acceleration = derivative of the speed after a centred 0.25 s moving average;
jerk = derivative of that acceleration after a second 0.25 s moving average (both reported as extremes over the record).
Controls (throttle, brake, steer): the controller's raw command (strict_telemetry.json), else metrics.csv. Reaction latency: directive onset -> first control response
(brake > 0.05 for STOP/HOLD/SLOW, |steer| > 0.05 for DETOUR, throttle > 0.1 for PROCEED); stop completion: onset ->
first speed < 1 km/h after onset.
"""
import csv
import glob
import json
import os
import sys

import numpy as np


def smooth(x, n=5):
    if len(x) < n:
        return x
    k = np.ones(n) / n
    return np.convolve(np.pad(x, (n // 2, n // 2), mode="edge"), k, mode="valid")


def controls(ep):
    """Controller outputs per tick: raw_* (the controller's own command) from strict_telemetry.json when recorded,
    otherwise the applied control read back from the vehicle (metrics.csv; the read-back can lag one tick)."""
    out = {}
    j = os.path.join(ep, "strict_telemetry.json")
    if os.path.exists(j):
        rows = json.load(open(j, encoding="utf-8"))
        rows = rows if isinstance(rows, list) else rows.get("rows", [])
        for r in rows:
            if r.get("raw_steer") is not None:
                out[float(r["sim_time"])] = dict(throttle=float(r.get("raw_throttle") or 0.0), brake=float(r.get("raw_brake") or 0.0),
                                                 steer=float(r.get("raw_steer") or 0.0))
        if out:
            return out
    f = os.path.join(ep, "metrics.csv")
    if not os.path.exists(f):
        return out
    for r in csv.DictReader(open(f, encoding="utf-8")):
        if r["key"] in ("throttle", "brake", "steer"):
            try:
                out.setdefault(float(r["t"]), {})[r["key"]] = float(r["value"])
            except ValueError:
                pass
    return out


def main(runs, system, out):
    rows = []
    for ep in sorted(glob.glob(os.path.join(runs, system, "s*", "*_*"))):
        if not os.path.isdir(ep) or not os.path.exists(os.path.join(ep, "strict_telemetry.csv")):
            continue
        seed = os.path.basename(os.path.dirname(ep))
        sc = os.path.basename(ep).split(f"{system}_", 1)[-1] if f"{system}_" in os.path.basename(ep) else os.path.basename(ep)
        T = list(csv.DictReader(open(os.path.join(ep, "strict_telemetry.csv"), encoding="utf-8")))
        t = np.array([float(r["sim_time"]) for r in T])
        v = np.array([float(r["ego_speed_kmh"]) for r in T]) / 3.6
        onset = next((float(r["officer_onset_time"]) for r in T if r.get("officer_onset_time") not in (None, "")), 1.0)
        dt = np.gradient(t)
        a = np.gradient(smooth(v), t)
        j = np.gradient(smooth(a), t)
        C = controls(ep)
        ct = sorted(C)
        steer = np.array([C[k].get("steer", 0.0) for k in ct]) if ct else np.zeros(1)
        res = json.load(open(os.path.join(ep, "result.json"), encoding="utf-8"))
        txt = json.dumps(res)
        action = next((x for x in ("DETOUR", "PROCEED", "STOP", "HOLD", "SLOW") if f'"Y_expected_action": "{x}' in txt), "STOP")

        def first(pred):
            return next((k for k in ct if k >= onset - 1e-9 and pred(C[k])), None)
        if action == "DETOUR":
            t_resp = first(lambda c: abs(c.get("steer", 0.0)) > 0.05)
        elif action == "PROCEED":
            t_resp = first(lambda c: c.get("throttle", 0.0) > 0.1)
        else:
            t_resp = first(lambda c: c.get("brake", 0.0) > 0.05)
        t_stop = next((float(tt) for tt, vv in zip(t, v) if tt >= onset and vv * 3.6 < 1.0), None)
        rows.append(dict(scenario=sc, seed=seed, expected_action=action, onset_s=onset,
                         reaction_latency_s=None if t_resp is None else round(t_resp - onset, 2),
                         stop_completion_s=None if (t_stop is None or action in ("DETOUR", "PROCEED")) else round(t_stop - onset, 2),
                         max_accel_mps2=round(float(a.max()), 2), max_decel_mps2=round(float(-a.min()), 2),
                         max_jerk_mps3=round(float(np.abs(j).max()), 1),
                         max_steer_rate_per_s=round(float(np.abs(np.diff(steer)).max() / 0.05), 2) if len(steer) > 1 else 0.0,
                         collision_count=int(max(float(r.get("collision_count") or 0) for r in T)),
                         max_speed_kmh=round(float(v.max() * 3.6), 1)))
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "episodes")


if __name__ == "__main__":
    main(*sys.argv[1:4])
