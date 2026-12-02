"""Per-episode summary of Stage-4 closed-loop pilots (development data, EXPLORATORY).

From raw logs only: scoring telemetry (evaluation only) + the framework's intervention / recognition logs.
Per episode: label (run folder), system, scenario, condition, recogniser policy (setup log), events from
feasibility_s3.episode (onset / first SLOW / first STOP acceptance / first brake >= 0.2 / last feasible point) with
distance to the officer and to the painted line, braking source at the first brake (adapter added it vs model braked
itself), first PROCEED (release) acceptance, sustained stop (speed < 0.1 m/s >= 1 s) position relative to the painted
line, minimum line distance after onset (negative = crossed), collisions, minimum speed after onset, and the
gesture_src of the observation that triggered the first STOP (net / pose / vlm).

    python c2_stage4/pilots/pilot_summary.py <run-dir glob> [...] -> c2_stage4/pilots/PILOT_SUMMARY.csv
"""
import csv
import glob
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "feasibility"))
from feasibility_s3 import episode as fevents, d_req  # noqa: E402

NAME = re.compile(r"s[34]_(\w+?)_(pid|neat|vlm|tcp|transfuser|interfuser)_(gs_[a-z_]+?)_([A-E])_s(\d+)$")


def summarise(ep):
    ep = Path(ep)
    m = NAME.fullmatch(ep.name)
    src, system, scen, cond, seed = m.groups() if m else (None,) * 5
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    il = [json.loads(l) for l in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8")]
    setup = next((r for r in il if r.get("event") == "setup_stage4"), {})
    R = [json.loads(l) for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")] \
        if (ep / "c2_intervention/recognition_log.jsonl").exists() else []
    row = dict(run=ep.parent.parent.name + "/" + ep.parent.name, episode=ep.name, source=src, system=system, scenario=scen, condition=cond, seed=seed,
               policy=setup.get("policy"), channel=setup.get("channel_version"))
    ev = fevents(ep)
    for k in ("onset", "slow", "stop", "brake", "last_feasible"):
        r = ev.get(k)
        row[f"{k}_t"] = r["t"] if r else None
        row[f"{k}_dist_officer_m"] = round(r["off"], 4) if r and r["off"] is not None else None
        row[f"{k}_dist_line_m"] = round(r["line"], 2) if r and r["line"] is not None else None
        row[f"{k}_v_mps"] = round(r["v"], 2) if r else None
        if k == "stop" and r and r["line"] is not None:
            row["stop_slack_line_m"] = round(r["line"] - d_req(r["v"]), 2)
    onset = row["onset_t"]
    if ev.get("brake"):
        b = next((r for r in il if "t" in r and abs(r["t"] - ev["brake"]["t"]) < 0.026), {})
        mc, oc = b.get("model_control"), b.get("output_control")
        row["brake_source"] = "adapter" if mc and oc and oc[1] > mc[1] + 1e-6 else "model"
    states = [r for r in R if r.get("kind") == "state"]
    obs = [r for r in R if r.get("kind") == "obs"]
    acc = next((s for s in states if s.get("to") == "STOP"), None)
    if acc:
        trig = [o for o in obs if o["cls"] == "STOP" and o["rho"] <= acc["t"] + 1e-6]
        row["stop_trigger_gesture_src"] = trig[-1].get("gesture_src") if trig else None
    rel = next((s for s in states if acc and s["t"] > acc["t"] and s.get("from") == "STOP" and s.get("to") != "STOP"), None)
    row["release_t"] = rel["t"] if rel else None
    if onset is not None:
        post = [x for x in tel if x["sim_time"] >= onset]
        lines = [x["stopline_front_m"] for x in post if x.get("stopline_front_m") is not None]
        row["min_line_after_onset_m"] = round(min(lines), 2) if lines else None
        pre = [x["stopline_front_m"] for x in post if x.get("stopline_front_m") is not None
               and (row["release_t"] is None or x["sim_time"] < row["release_t"])]
        row["min_line_before_release_m"] = round(min(pre), 4) if pre else None
        row["min_speed_after_onset_mps"] = round(min(x["ego_speed_kmh"] for x in post) / 3.6, 2) if post else None
        for i, x in enumerate(post):
            if x["ego_speed_kmh"] / 3.6 >= 0.1:
                continue
            j = i
            while j < len(post) and post[j]["ego_speed_kmh"] / 3.6 < 0.1:
                j += 1
            if post[j - 1]["sim_time"] - x["sim_time"] >= 1.0:
                row["sustained_stop_t"] = x["sim_time"]
                row["sustained_stop_line_m"] = x.get("stopline_front_m")
                row["sustained_stop_officer_m"] = round(x["distance_to_officer_m"], 2) if x.get("distance_to_officer_m") is not None else None
                break
    sc = json.load(open(ep / "strict_scoring.json", encoding="utf-8")) if (ep / "strict_scoring.json").exists() else {}
    row["strict_v2_verdict"], row["strict_v2_reason"] = sc.get("verdict"), sc.get("reason")
    row["collisions"] = max((x.get("collision_count") or 0) for x in tel)
    row["end_t"] = tel[-1]["sim_time"]
    return row


def main():
    rows = [summarise(ep) for pat in sys.argv[1:] for ep in sorted(glob.glob(pat))
            if (Path(ep) / "strict_telemetry.json").exists()]
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(HERE / "PILOT_SUMMARY.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print({k: r.get(k) for k in ("episode", "policy", "slow_dist_officer_m", "stop_dist_officer_m", "stop_dist_line_m",
                                     "stop_slack_line_m", "stop_trigger_gesture_src", "brake_dist_line_m", "brake_source",
                                     "sustained_stop_line_m", "min_line_before_release_m", "release_t", "collisions")})


if __name__ == "__main__":
    main()
