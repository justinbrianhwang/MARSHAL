"""Reaction-time chain from gesture onset (Stage-4 section 7), per episode, simulation time and wall-clock separately.

Intervals (all from raw logs; onset / truth from the scoring telemetry, EVALUATION ONLY):
  onset_to_first_correct_capture_s   first delivered observation of the expected class (frame capture time tau) - onset
  capture_to_inference_done_s        that observation's delivery (rho) - its capture (tau)  (= observation age)
  recognition_to_acceptance_s        first acceptance of the expected constraint - rho of the first correct observation
  acceptance_to_first_effective_s    first tick at/after acceptance whose adapter output differs from the model's
                                     control (brake added or throttle cut) - acceptance
  onset_to_effective_braking_s       first tick after onset with applied brake >= 0.2, any source (column says whether
                                     the adapter added it or the model itself braked)
  onset_to_sustained_stop_s          first time after onset from which speed < 0.1 m/s is held >= 1.0 s
  stage-3 style decision latency     acceptance - capture of the first observation of the triggering run (Stage-3
                                     definition; reported for comparison - it starts at the triggering run, NOT onset)
Missing events are reported as censored (`<event>_reached` False), never dropped. Wall-clock versions use the
telemetry `wall_monotonic_s` at the same ticks; `wall_per_sim_*` and `max_wall_gap_s` check that the simulation was
not paused waiting for inference (the simulator never blocks on the recogniser; pacing only sleeps when ahead).

    python c2_stage4/latency/reaction_chain.py <run dir glob> [...] -> c2_stage4/latency/REACTION_CHAIN.csv
"""
import csv
import glob
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "c2_stage3" / "latency"))
from latency_profile import decision_latency  # noqa: E402  (Stage-3 definition, frozen)

EXPECT = {"gs_stop": "STOP", "gs_stop_proceed": "STOP", "gs_occlusion": "STOP", "gs_target_change": "STOP"}


def episode(ep):
    ep = Path(ep)
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    R = [json.loads(l) for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")] \
        if (ep / "c2_intervention/recognition_log.jsonl").exists() else []
    il = [json.loads(l) for l in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8")]
    il = [r for r in il if "t" in r]
    scen = next((s for s in EXPECT if f"_{s}_" in ep.name), None)
    cls = EXPECT.get(scen)
    onset = next((x["sim_time"] for x in tel if x.get("officer_active")), None)
    wall = {round(x["sim_time"], 2): x.get("wall_monotonic_s") for x in tel}
    row = dict(episode=ep.name, run=f"{ep.parent.parent.name}/{ep.parent.name}", scenario=scen, expected=cls, onset_s=onset)
    ts = [x["sim_time"] for x in tel]
    ws = [x.get("wall_monotonic_s") for x in tel]
    if len(ts) > 2 and all(w is not None for w in ws):
        gaps = [ws[i + 1] - ws[i] for i in range(len(ws) - 1)]
        row.update(wall_per_sim_total=round((ws[-1] - ws[0]) / max(ts[-1] - ts[0], 1e-6), 3),
                   max_wall_gap_s=round(max(gaps), 3), ticks_wall_gap_gt_0_5s=sum(g > 0.5 for g in gaps))
    if cls is None or onset is None:
        return row
    obs = [r for r in R if r.get("kind") == "obs"]
    states = [r for r in R if r.get("kind") == "state"]
    first_ok = next((o for o in obs if o["cls"] == cls and o["tau"] >= onset - 1e-6), None)
    acc = next((s for s in states if s.get("to") == cls and s["t"] >= onset - 1e-6), None)
    row.update(first_correct_reached=first_ok is not None, acceptance_reached=acc is not None)
    if first_ok:
        row.update(onset_to_first_correct_capture_s=round(first_ok["tau"] - onset, 3),
                   capture_to_inference_done_s=round(first_ok["rho"] - first_ok["tau"], 3),
                   first_correct_gesture_src=first_ok.get("gesture_src"), first_correct_h_px=first_ok.get("h"))
    if acc:
        row.update(acceptance_t=acc["t"], onset_to_acceptance_s=round(acc["t"] - onset, 3),
                   stage3_decision_latency_s=None if decision_latency(obs, acc["t"], cls) is None
                   else round(decision_latency(obs, acc["t"], cls), 3))
        if first_ok:
            row["recognition_to_acceptance_s"] = round(acc["t"] - first_ok["rho"], 3)
        eff = next((r for r in il if r["t"] >= acc["t"] - 1e-6 and isinstance(r.get("reactive"), dict)
                    and r["reactive"].get("intervened")), None)
        row["effective_intervention_reached"] = eff is not None
        if eff:
            row.update(acceptance_to_first_effective_s=round(eff["t"] - acc["t"], 3))
            w0, w1 = wall.get(round(acc["t"], 2)), wall.get(round(eff["t"], 2))
            if w0 is not None and w1 is not None:
                row["acceptance_to_first_effective_wall_s"] = round(w1 - w0, 3)
    brk = next((x for x in tel if x["sim_time"] >= onset and (x.get("applied_brake") or 0) >= 0.2), None)
    row["effective_braking_reached"] = brk is not None
    if brk:
        r = next((r for r in il if abs(r["t"] - brk["sim_time"]) < 0.026), {})
        mc, oc = r.get("model_control"), r.get("output_control")
        row.update(onset_to_effective_braking_s=round(brk["sim_time"] - onset, 3),
                   braking_source=("adapter" if mc and oc and oc[1] > mc[1] + 1e-6 else "model"))
        w0, w1 = wall.get(round(onset, 2)), brk.get("wall_monotonic_s")
        if w0 is not None and w1 is not None:
            row["onset_to_effective_braking_wall_s"] = round(w1 - w0, 3)
    stop_t = None
    for i, x in enumerate(tel):
        if x["sim_time"] < onset or x["ego_speed_kmh"] / 3.6 >= 0.1:
            continue
        j = i
        while j < len(tel) and tel[j]["ego_speed_kmh"] / 3.6 < 0.1:
            j += 1
        if tel[j - 1]["sim_time"] - x["sim_time"] >= 1.0:
            stop_t = x["sim_time"]
            break
    row["sustained_stop_reached"] = stop_t is not None
    if stop_t is not None:
        row["onset_to_sustained_stop_s"] = round(stop_t - onset, 3)
    if acc:
        w0, w1 = wall.get(round(onset, 2)), wall.get(round(acc["t"], 2))
        if w0 is not None and w1 is not None:
            row["onset_to_acceptance_wall_s"] = round(w1 - w0, 3)
    return row


def main():
    rows = []
    for pat in sys.argv[1:]:
        for ep in sorted(glob.glob(pat)):
            if (Path(ep) / "strict_telemetry.json").exists():
                rows.append(episode(ep))
    keys = list(dict.fromkeys(k for r in rows for k in r))
    out = HERE / "REACTION_CHAIN.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print("wrote", out, len(rows))


if __name__ == "__main__":
    main()
