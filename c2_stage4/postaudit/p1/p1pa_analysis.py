"""Analysis of the post-audit P1 closed-loop pilot (c2_stage4/e4/p1pa): arms A, SH (shadow-only), D4, D4R.

    $PY c2_stage4/postaudit/p1/p1pa_analysis.py   -> postaudit/p1/P1PA_EPISODES.csv, P1PA_SUMMARY.csv, P1PA_TRAJ.csv

Per episode (from intervention_log.jsonl, strict_telemetry.json, recognition_log.jsonl, frozen evaluators):
  directive_ticks / changed_ticks / shadow_would_ticks; first directive and its class; STOP accepted (any STOP tick)
  unnecessary_stop    no-directive scenario and the vehicle was at rest (< 0.1 m/s for >= 1 s) before passing the line
  passed_line         the vehicle front passed the painted stop line before the episode ended
  ctrl_step_ms        median / p95 wall time of the controller call (telemetry ctrl_step_wall_s)
  wall_per_sim        wall-clock seconds per simulated second over the episode (telemetry wall_monotonic_s)
  hosted_calls        number of hosted recognition calls
  grade / mref        frozen evaluators (STOP scenarios)
Trajectory check (P1PA_TRAJ.csv): SH vs A on the same scenario and seed; SH never changes control, so any position
difference comes from run-to-run variation of the driving system or the simulator, not from the module's control.
"""
import csv
import json
import statistics
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WS / "c2_stage3" / "analysis"))
from metrics_s3 import episode_metrics  # noqa: E402

ROOT = WS / "c2_stage4/e4/p1pa"
NODIR = {"gs_absent", "gs_civilian", "gs_proceed", "gs_adjacent_visible"}


def at_rest_before_line(tel):
    v = [x["ego_speed_kmh"] / 3.6 for x in tel]
    for i in range(len(tel)):
        if tel[i].get("stopline_front_m") is not None and tel[i]["stopline_front_m"] < 0:
            return False
        j = i
        while j < len(tel) and v[j] < 0.1:
            j += 1
        if j > i and tel[j - 1]["sim_time"] - tel[i]["sim_time"] >= 1.0 and tel[i]["sim_time"] > 1.0:
            return True
    return False


def episode(arm, ep):
    L = [json.loads(x) for x in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8") if '"t"' in x]
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    rp = ep / "c2_intervention/recognition_log.jsonl"
    R = [json.loads(x) for x in open(rp, encoding="utf-8")] if rp.exists() else []
    con = [(r.get("directive") or {}).get("constraint") for r in L]
    scen = "_".join(ep.name.split("_")[3:-2])
    first = next(((r["t"], c) for r, c in zip(L, con) if c is not None), (None, None))
    cs = [x["ctrl_step_wall_s"] for x in tel if x.get("ctrl_step_wall_s") is not None]
    m = episode_metrics(ep) if scen == "gs_stop" else {}
    return dict(arm=arm, episode=ep.name, scenario=scen, seed=int(ep.name.split("_s")[-1]),
                directive_ticks=sum(c is not None for c in con), stop_ticks=sum(c == "STOP" for c in con),
                changed_ticks=sum(r["output_control"] != r["model_control"] for r in L),
                shadow_would_ticks=sum(bool((r.get("reactive") or {}).get("shadow_intervened")) for r in L),
                first_directive_t=first[0], first_directive=first[1], stop_accepted=any(c == "STOP" for c in con),
                unnecessary_stop=scen in NODIR and at_rest_before_line(tel),
                passed_line=any(x.get("stopline_front_m") is not None and x["stopline_front_m"] < 0 for x in tel),
                ctrl_step_ms_median=round(1000 * statistics.median(cs), 2),
                ctrl_step_ms_p95=round(1000 * sorted(cs)[int(0.95 * (len(cs) - 1))], 2),
                wall_per_sim=round((tel[-1]["wall_monotonic_s"] - tel[0]["wall_monotonic_s"])
                                   / (tel[-1]["sim_time"] - tel[0]["sim_time"]), 3),
                hosted_calls=sum(r.get("kind") == "call" for r in R),
                area_grade=m.get("area_grade"), mref_class=m.get("mref_class"),
                min_front_to_line_m=m.get("min_front_to_line_m"))


def main():
    rows = [episode(arm.name, ep) for arm in sorted(ROOT.iterdir()) if arm.is_dir()
            for ep in sorted(arm.glob("s4_*"))]
    out = WS / "c2_stage4/postaudit/p1"
    keys = list(rows[0])
    with open(out / "P1PA_EPISODES.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    summ = []
    for arm in ("A", "SH", "D4", "D4R"):
        for scen in ("gs_absent", "gs_civilian", "gs_proceed", "gs_adjacent_visible", "gs_stop"):
            R = [r for r in rows if r["arm"] == arm and r["scenario"] == scen]
            summ.append(dict(arm=arm, scenario=scen, n=len(R),
                             episodes_with_directive=sum(r["directive_ticks"] > 0 for r in R),
                             episodes_with_STOP=sum(r["stop_accepted"] for r in R),
                             episodes_control_changed=sum(r["changed_ticks"] > 0 for r in R),
                             shadow_would_intervene=sum(r["shadow_would_ticks"] > 0 for r in R),
                             unnecessary_stop=sum(r["unnecessary_stop"] for r in R),
                             passed_line=sum(r["passed_line"] for r in R),
                             grades="/".join(str(r["area_grade"]) for r in R if r["area_grade"]),
                             ctrl_step_ms_median=statistics.median(r["ctrl_step_ms_median"] for r in R),
                             wall_per_sim=round(statistics.mean(r["wall_per_sim"] for r in R), 3),
                             hosted_calls=sum(r["hosted_calls"] for r in R)))
    with open(out / "P1PA_SUMMARY.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summ[0]))
        w.writeheader()
        w.writerows(summ)
    traj = []
    for r in rows:
        if r["arm"] != "SH":
            continue
        a = ROOT / "A" / r["episode"].replace("observed", "privileged").replace("_C_", "_A_")
        s = ROOT / "SH" / r["episode"]
        ta = json.load(open(a / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
        ts = json.load(open(s / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
        n = min(len(ta), len(ts))
        d = [((ta[i]["ego_x"] - ts[i]["ego_x"]) ** 2 + (ta[i]["ego_y"] - ts[i]["ego_y"]) ** 2) ** 0.5 for i in range(n)]
        ctrl = sum((round(ta[i]["raw_throttle"], 3), round(ta[i]["raw_brake"], 3)) !=
                   (round(ts[i]["raw_throttle"], 3), round(ts[i]["raw_brake"], 3)) for i in range(n))
        traj.append(dict(scenario=r["scenario"], seed=r["seed"], ticks=n, max_position_diff_m=round(max(d), 3),
                         final_position_diff_m=round(d[-1], 3), ticks_with_different_sent_control=ctrl))
    with open(out / "P1PA_TRAJ.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(traj[0]))
        w.writeheader()
        w.writerows(traj)
    for x in summ:
        print(x)
    for x in traj:
        print(x)


if __name__ == "__main__":
    sys.exit(main())
