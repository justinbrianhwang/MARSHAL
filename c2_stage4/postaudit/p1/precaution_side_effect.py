"""P1 §12: side effects of the D4 precaution (feasibility policy) on the rest deadline. Read-only analysis.

    $PY c2_stage4/postaudit/p1/precaution_side_effect.py

For every STOP-scenario replication episode of arms C4 and D4 (gs_stop, gs_occlusion; 36 episodes), from
intervention_log.jsonl and strict_telemetry.json:
  t_on          officer STOP onset (telemetry)
  t_c           mref-1.1 rest deadline = t_on + 0.05 + 3.0 + v_on / 3.4 + 0.05 (v_on = speed at onset)
  t_prec        first tick with the precaution flag;  v_min_prec = lowest speed while precaution only
  t_first_near_stop  first precaution tick below 0.5 m/s; near_stop_before_t_c: that happened before the deadline
  creep         after v_min_prec < 0.5 m/s, the speed rose again above 1.0 m/s before STOP acceptance
  creep_floor   ticks in precaution with v_ref == V_CREEP (1.5 m/s), i.e. the floor, not the feasibility speed, governs
  t_stop        STOP acceptance (first tick with constraint STOP); v_stop = speed then
  t_rest        first tick from which the speed stays below 0.1 m/s for at least 1 s
  late_rest     t_rest > t_c (or never), as the rest deadline is evaluated
  model_throttle_during_creep  mean driving-system throttle on creep ticks (the module caps it; it does not create it)
mref class from replication/EVAL_FROZEN.csv.
"""
import csv
import json
import statistics
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[3]
V_CREEP = 1.5


def eval_frozen():
    out = {}
    for r in csv.DictReader(open(WS / "c2_stage4/replication/EVAL_FROZEN.csv", encoding="utf-8")):
        out[(r["arm"], f"s4_observed_{r['system']}_{r['scenario']}_C_s{r['seed']}")] = r
    return out


def analyse(ep):
    L = [json.loads(x) for x in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8") if '"t"' in x]
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    t = [x["sim_time"] for x in tel]
    v = [x["ego_speed_kmh"] / 3.6 for x in tel]
    on = next((i for i, x in enumerate(tel) if x["officer_active"] and x["officer_gesture_id"] == "STOP"), None)
    t_on, v_on = t[on], v[on]
    t_c = t_on + 0.05 + 3.0 + v_on / 3.4 + 0.05
    prec = [bool((r.get("directive") or {}).get("precaution")) for r in L]
    con = [(r.get("directive") or {}).get("constraint") for r in L]
    i_stop = next((i for i, c in enumerate(con) if c == "STOP"), None)
    i_prec = next((i for i, p in enumerate(prec) if p), None)
    end = i_stop if i_stop is not None else len(L)
    pv = [v[i] for i in range(len(L)) if prec[i] and i < end]
    vmin = min(pv) if pv else None
    creep, creep_ticks = False, []
    if vmin is not None and vmin < 0.5:
        i_min = next(i for i in range(len(L)) if prec[i] and i < end and v[i] == vmin)
        later = [i for i in range(i_min, end) if prec[i] and v[i] > 1.0]
        creep, creep_ticks = bool(later), later
    floor = sum(1 for i, r in enumerate(L) if prec[i] and i < end
                and abs(((r.get("reactive") or {}).get("v_ref") or -1) - V_CREEP) < 1e-6)
    rest = None
    for i in range(len(t)):                       # first tick from which v < 0.1 m/s holds for >= 1 s
        j = i
        while j < len(t) and v[j] < 0.1:
            j += 1
        if j > i and t[j - 1] - t[i] >= 1.0:
            rest = t[i]
            break
    thr = [L[i]["model_control"][0] for i in creep_ticks]
    i_vmin = next((i for i in range(len(L)) if prec[i] and i < end and v[i] == vmin), None)
    near = [i for i in range(len(L)) if prec[i] and i < end and v[i] < 0.5]
    return dict(t_on=t_on, v_on_mps=round(v_on, 2), t_c=round(t_c, 2),
                t_prec=L[i_prec]["t"] if i_prec is not None else None,
                v_min_prec_mps=None if vmin is None else round(vmin, 2),
                t_first_near_stop=L[near[0]]["t"] if near else None,
                near_stop_before_t_c=bool(near) and L[near[0]]["t"] <= t_c, creep=creep,
                creep_floor_ticks=floor, t_stop=L[i_stop]["t"] if i_stop is not None else None,
                v_stop_mps=round(v[i_stop], 2) if i_stop is not None else None, t_rest=rest,
                late_rest=rest is None or rest > t_c,
                model_throttle_during_creep=round(statistics.mean(thr), 3) if thr else None)


def main():
    ef = eval_frozen()
    rows = []
    for arm in ("C4", "D4"):
        for ep in sorted((WS / "c2_stage4/e4/rep" / arm).glob("s4_observed_*_gs_[so]*_C_s*")):
            if "proceed" in ep.name:
                continue
            r = dict(arm=arm, episode=ep.name, **analyse(ep))
            e = ef.get((arm, ep.name)) or {}
            r["mref_class"] = e.get("mref_class")
            rows.append(r)
    out = WS / "c2_stage4/postaudit/p1/PRECAUTION_SIDE_EFFECT.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for arm in ("C4", "D4"):
        R = [r for r in rows if r["arm"] == arm]
        cr = [r for r in R if r["creep"]]
        print(arm, f"near-stop before t_c then creep and late rest: "
                   f"{sum(1 for r in R if r['creep'] and r['near_stop_before_t_c'] and r['late_rest'])}")
        print(arm, f"n={len(R)} creep={len(cr)} late_rest={sum(r['late_rest'] for r in R)} "
                   f"late_rest|creep={sum(r['late_rest'] for r in cr)}/{len(cr)} "
                   f"late_rest|no-creep={sum(r['late_rest'] for r in R if not r['creep'])}/{len(R) - len(cr)} "
                   f"STOP accepted after t_c={sum(1 for r in R if r['t_stop'] is None or r['t_stop'] > r['t_c'])}")
    print("mref classes:", {a: sorted(str(r["mref_class"]) for r in rows if r["arm"] == a) for a in ("C4", "D4")})


if __name__ == "__main__":
    sys.exit(main())
