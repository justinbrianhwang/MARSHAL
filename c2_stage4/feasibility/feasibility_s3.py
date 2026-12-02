"""Reference stopping feasibility of the Stage-3 GREEN STOP runs (why PID did not stop).

D_required(v) = v * T_response + v^2 / (2 * a_ref) + m      (reference model, NOT a guarantee of physical capability)
Declared reference values (S4 plan): T_response = 1.0 s, a_ref = 3.4 m/s^2 (the AASHTO design deceleration the GREEN
STOP protocol derives from), m = 1.0 m; sensitivity grid T in {0.5, 1.0, 1.5}, a_ref in {3.0, 3.4, 5.0}.

Per episode and event (gesture onset, first precaution SLOW, first STOP acceptance, first effective brake >= 0.2):
  v, distance to the painted line (scoring telemetry `stopline_front_m`; EVALUATION ONLY), distance to the observed
  map boundary (`d_front` in the intervention log; what the framework actually had), distance to the officer,
  D_required, and slack = available - D_required (painted line and observed boundary separately).
Also the latest acceptance point that would still have been feasible (first tick where slack_line < 0).

    python c2_stage4/feasibility/feasibility_s3.py -> c2_stage4/feasibility/FEASIBILITY_S3.csv (+ _GRID.csv)
"""
import csv
import glob
import json
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
T_RESP, A_REF, M = 1.0, 3.4, 1.0


def d_req(v, T=T_RESP, a=A_REF, m=M):
    return v * T + v * v / (2 * a) + m


def episode(ep):
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    il = {}
    for line in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if "t" in r:
            il[round(r["t"], 2)] = r
    ev = {}
    for x in tel:
        t = round(x["sim_time"], 2)
        r = il.get(t, {})
        dv = r.get("directive") or {}
        row = dict(t=t, v=x["ego_speed_kmh"] / 3.6, line=x.get("stopline_front_m"), off=x.get("distance_to_officer_m"),
                   bnd=r.get("d_front"), brake=x.get("applied_brake") or 0.0)
        if "onset" not in ev and x.get("officer_active"):
            ev["onset"] = row
        if "slow" not in ev and dv.get("constraint") == "SLOW":
            ev["slow"] = row
        if "stop" not in ev and dv.get("constraint") == "STOP":
            ev["stop"] = row
        if "brake" not in ev and "onset" in ev and row["brake"] >= 0.2:
            ev["brake"] = row
        if "last_feasible" not in ev and "onset" in ev and row["line"] is not None and row["line"] - d_req(row["v"]) < 0:
            ev["last_feasible"] = row
    return ev


def main():
    rows, grid = [], []
    for ep in sorted(glob.glob(str(WS / "c2_stage3/e4/main/M[12]/s3_*_gs_stop_[AE]_s*"))):
        ep = Path(ep)
        parts = ep.name.split("_")
        system, cond, seed = parts[2], parts[-2], parts[-1]
        ev = episode(ep)
        for k in ("onset", "slow", "stop", "brake", "last_feasible"):
            r = ev.get(k)
            if r is None:
                rows.append(dict(episode=ep.name, system=system, condition=cond, seed=seed, event=k, present=False))
                continue
            dr = d_req(r["v"])
            rows.append(dict(episode=ep.name, system=system, condition=cond, seed=seed, event=k, present=True,
                             t=r["t"], v_mps=round(r["v"], 2), dist_line_m=None if r["line"] is None else round(r["line"], 2),
                             dist_obs_boundary_m=r["bnd"], dist_officer_m=None if r["off"] is None else round(r["off"], 2),
                             d_required_m=round(dr, 2),
                             slack_line_m=None if r["line"] is None else round(r["line"] - dr, 2),
                             slack_obs_boundary_m=None if r["bnd"] is None else round(r["bnd"] - dr, 2)))
            if k == "stop":
                for T in (0.5, 1.0, 1.5):
                    for a in (3.0, 3.4, 5.0):
                        grid.append(dict(episode=ep.name, system=system, condition=cond, seed=seed, T=T, a_ref=a,
                                         v_mps=round(r["v"], 2), d_required_m=round(d_req(r["v"], T, a), 2),
                                         feasible_line=r["line"] is not None and r["line"] >= d_req(r["v"], T, a)))
    for name, rr in (("FEASIBILITY_S3.csv", rows), ("FEASIBILITY_S3_GRID.csv", grid)):
        keys = list(dict.fromkeys(k for r in rr for k in r))
        with open(OUT / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(rr)
    for r in rows:
        if r["condition"] == "E":
            print({k: r.get(k) for k in ("episode", "event", "t", "v_mps", "dist_line_m", "dist_obs_boundary_m",
                                         "dist_officer_m", "d_required_m", "slack_line_m")})


if __name__ == "__main__":
    main()
