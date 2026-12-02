"""STANDOFF sensitivity of the feasibility policy (D4), offline on the logged pilot 2-4 streams.

Open-loop: logged v, observed map boundary d_front and monocular authority_range_m are held fixed and only STANDOFF
varies (closed-loop trajectories would differ). Painted line / true officer distance come from scoring telemetry
(EVALUATION ONLY). Outputs:
  STANDOFF_RANGE_ERR.csv  per tick with a range: estimated - true officer distance
  STANDOFF_SENS.csv       per (episode, STANDOFF): precaution ticks where the feasibility term binds / demands braking,

  STANDOFF_STOPS.csv      every transition into STOP accepted past the observed boundary x STANDOFF: the spatial target
                          (authority_range - STANDOFF - 1 m margin, only when the reference is positive) relative to the
                          painted line; nonpositive references (prompt term only) and already-crossed acceptances flagged
    python c2_stage4/feasibility/standoff_sensitivity.py
"""
import csv, glob, json, math, sys, statistics as st
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "framework"))
from caution_v2 import v_feasible, T_RESP, A_REF, M_REF  # noqa: E402
from caution import D_DECIDE, V_CREEP  # noqa: E402
from reactive import A_C, MARGIN_M  # noqa: E402
GRID = (3.0, 4.5, 6.0, 7.5, 9.0)
sens, rerr, stops = [], [], []
for ep in sorted(glob.glob(str(ROOT / "e4/pilot[234]/D4/s4_observed_*"))):
    ep = Path(ep); pl = ep.parts[-3]; scen = ep.name.split("_", 3)[3].rsplit("_C_", 1)[0]
    tel = {round(x["sim_time"], 2): x for x in json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]}
    log = [json.loads(l) for l in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8")]
    log = [r for r in log if "t" in r and isinstance(r.get("reactive"), dict)]
    for r in log:
        rng, x = r["reactive"].get("authority_range_m"), tel.get(round(r["t"], 2))
        if rng is not None and x and x.get("distance_to_officer_m") is not None:
            rerr.append(dict(pilot=pl, episode=ep.name, scenario=scen, t=r["t"], range_m=rng,
                             true_m=round(x["distance_to_officer_m"], 3), err_m=round(rng - x["distance_to_officer_m"], 3)))
    # every transition into STOP (the adapter decides past-boundary once, at the acceptance tick)
    acc, prev = [], None
    for r in log:
        con = r["reactive"].get("constraint")
        if con == "STOP" and prev != "STOP":
            acc.append(r)
        prev = con
    for S in GRID:
        bind = brake = brake_act = n = 0
        for r in log:
            a = r["reactive"]
            if not (a.get("constraint") == "SLOW" and a.get("caution") and a.get("authority_range_m") is not None):
                continue
            v, d = a["v"], a.get("d_front"); n += 1
            v3 = math.sqrt(2 * A_C * max(d - D_DECIDE, 0)) if d is not None else math.inf
            vf = v_feasible(a["authority_range_m"] - S, T_RESP, A_REF, M_REF)
            vref = max(V_CREEP, min(v3, vf))
            bind += vf < v3; brake += v > vref + 0.2; brake_act += a.get("phase") == "brake"
        row = dict(pilot=pl, episode=ep.name, scenario=scen, standoff_m=S, precaution_ticks=n,
                   feasibility_binds=bind, brake_demanded=brake, brake_logged_at_6m=brake_act)
        sens.append(row)
        for r in acc:
            a = r["reactive"]; x = tel.get(round(r["t"], 2)) or {}
            if not a.get("stop_past_boundary"):
                continue
            line, rng = x.get("stopline_front_m"), a.get("authority_range_m")
            d_ref = None if rng is None else rng - S
            stops.append(dict(pilot=pl, episode=ep.name, scenario=scen, standoff_m=S, t=r["t"], v=a.get("v"),
                              line_at_acceptance_m=None if line is None else round(line, 3), authority_range_m=rng,
                              d_reference_m=None if d_ref is None else round(d_ref, 3),
                              already_crossed=line is not None and line < 0,
                              spatial_target=d_ref is not None and d_ref > 0,
                              target_before_line_m=round(line - (d_ref - MARGIN_M), 3)
                              if (d_ref is not None and d_ref > 0 and line is not None) else ""))
for name, rows in (("STANDOFF_SENS.csv", sens), ("STANDOFF_RANGE_ERR.csv", rerr), ("STANDOFF_STOPS.csv", stops)):
    with open(HERE / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
e = [r["err_m"] for r in rerr]
print("range err (est-true) n=%d median %.2f p05 %.2f p95 %.2f" % (len(e), st.median(e), sorted(e)[len(e)//20], sorted(e)[-len(e)//20]))
for S in GRID:
    R = [r for r in sens if r["standoff_m"] == S]
    T = [r for r in stops if r["standoff_m"] == S]
    tg = [r["target_before_line_m"] for r in T if r["target_before_line_m"] != ""]
    print(f"S={S}: precaution ticks {sum(r['precaution_ticks'] for r in R)} binds {sum(r['feasibility_binds'] for r in R)} "
          f"brake {sum(r['brake_demanded'] for r in R)} (logged@6: {sum(r['brake_logged_at_6m'] for r in R)}) | "
          f"past-boundary STOP acceptances {len(T)} (episodes {len({r['episode']+r['pilot'] for r in T})}), already crossed {sum(r['already_crossed'] for r in T)}, "
          f"no spatial target {sum(not r['spatial_target'] for r in T)}, target n {len(tg)} med {st.median(tg) if tg else None} min {min(tg) if tg else None} beyond-line {sum(x < 0 for x in tg)}")
