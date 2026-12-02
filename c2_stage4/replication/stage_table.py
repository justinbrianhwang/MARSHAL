"""Section 12: Stage 1-4 comparison. Stage-3 reference values are quoted from the frozen Stage-3 report; every Stage-4
value is recomputed here from the replication logs (arms S3 = Stage-3 frozen system re-run on the fresh seeds, C4, D4,
N4), so the S3 column is the MATCHED comparison and the quoted Stage-3 reference is DESCRIPTIVE (other seeds, other
batch, condition E).

Definitions (identical to Stage 3 unless stated):
  recognition rows: c2_stage4/replication/recognition_s3def.py (copy of the frozen Stage-3 script), STOP_EGO / PROCEED_EGO
      truth from scene_trace gesture_id + target_relation; bands <15, 15-25, >=25 m (25-40 and >=40 pooled by count).
      Note: this truth keeps STOP after the officer lowers the arm; RECOG_BANDS.csv gives the rendered-arm truth.
  first accepted STOP distance: ego-officer distance at the first STOP acceptance, gs_stop (pilot_summary).
  recognition call p95: pooled hosted-call wall latency (enqueue -> reply), lower-order p95 (Stage-3 convention).
  STOP acceptance latency p95: frozen Stage-3 decision_latency over every STOP acceptance, lower-order p95.
  GREEN STOP spatial stopping success: frozen min_front_to_line_m >= 0 and stop_events_ge_1s >= 1 (Stage-3 rule).
  valid sequential release: frozen valid_release_success in gs_stop_proceed.
  occlusion-induced release: STOP -> non-STOP transitions whose manager rows include a LOST_OCCLUDED row.
    python c2_stage4/replication/stage_table.py -> STAGE_COMPARISON.csv
"""
import collections
import csv
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT.parent / "c2_stage3" / "latency"))
from latency_profile import decision_latency  # noqa: E402

ARMS = ("S3", "C4", "D4", "N4")
REF = {  # Stage-3 report values (c2_stage3/report/C2_STAGE3_REPORT.md), quoted
    "STOP recognition <15 m": "69.9%", "STOP recognition 15-25 m": "5.0%", "STOP recognition >=25 m": "0%",
    "near-range PROCEED recognition (<15 m)": "35.6%", "near-range false STOP during PROCEED (<15 m)": "20.8%",
    "first accepted STOP distance (gs_stop)": "7.0-10.4 m", "recognition call p95": "2.41 s",
    "STOP acceptance latency p95 (Stage-3 definition)": "1.40 s",
    "PID GREEN STOP spatial stopping": "0/3", "NEAT GREEN STOP spatial stopping": "3/3",
    "Qwen2.5-VL GREEN STOP spatial stopping": "2/3", "valid sequential release (gs_stop_proceed)": "7/9",
    "occlusion-induced release": "0/22"}


def p95(v):
    v = sorted(v)
    return v[math.floor(0.95 * (len(v) - 1))] if v else None


def rd(p):
    return list(csv.DictReader(open(p, encoding="utf-8"))) if Path(p).exists() else []


def main():
    rec = rd(HERE / "RECOG_S3DEF.csv")
    ev = rd(HERE / "EVAL_FROZEN.csv")
    ep = rd(HERE / "REP_EPISODES.csv")
    out = collections.OrderedDict((k, {"measure": k, "stage3_reference": v}) for k, v in REF.items())

    def rate(arm, truth, bands, key):
        R = [r for r in rec if r["arm"] == arm and r["scenario"] == "ALL" and r["truth"] == truth and r["band"] in bands]
        n = sum(int(r["n"]) for r in R)
        k = sum(int(r["n"]) * float(r.get(key) or 0) for r in R)
        return f"{100 * k / n:.1f}% (n={n})" if n else "n/a"

    for arm in ARMS:
        out["STOP recognition <15 m"][arm] = rate(arm, "STOP_EGO", ("<15m",), "stop_rate")
        out["STOP recognition 15-25 m"][arm] = rate(arm, "STOP_EGO", ("15-25m",), "stop_rate")
        out["STOP recognition >=25 m"][arm] = rate(arm, "STOP_EGO", ("25-40m", ">=40m"), "stop_rate")
        out["near-range PROCEED recognition (<15 m)"][arm] = rate(arm, "PROCEED_EGO", ("<15m",), "proceed_rate")
        out["near-range false STOP during PROCEED (<15 m)"][arm] = rate(arm, "PROCEED_EGO", ("<15m",), "stop_rate")
        E = [r for r in ep if r["arm"] == arm]
        d = sorted(float(r["stop_dist_officer_m"]) for r in E if r["scenario"] == "gs_stop" and r["stop_dist_officer_m"])
        out["first accepted STOP distance (gs_stop)"][arm] = (f"{d[0]:.1f}-{d[-1]:.1f} m (median {d[len(d) // 2]:.1f}, "
                                                             f"{len(d)}/{sum(r['scenario'] == 'gs_stop' for r in E)} accepted)"
                                                             if d else "no acceptance")
        calls, dl, occ_rel, occ_n = [], [], 0, 0
        for r in E:
            epd = ROOT / "e4/rep" / arm / r["episode"]
            R = [json.loads(x) for x in open(epd / "c2_intervention/recognition_log.jsonl", encoding="utf-8")]
            calls += [c["wall_latency_s"] for c in R if c.get("kind") == "call" and c.get("wall_latency_s") is not None]
            obs = [o for o in R if o.get("kind") == "obs"]
            occ_n += sum(o["cls"] == "LOST_OCCLUDED" for o in obs)
            prev = None
            for s in (x for x in R if x.get("kind") == "state"):
                if s.get("to") == "STOP":
                    v = decision_latency(obs, s["t"], "STOP")
                    if v is not None:
                        dl.append(v)
                if s.get("from") == "STOP" and s.get("to") != "STOP" and any("OCC" in str(x) for x in s.get("rows") or []):
                    occ_rel += 1
        out["recognition call p95"][arm] = f"{p95(calls):.2f} s (n={len(calls)})" if calls else "n/a"
        out["STOP acceptance latency p95 (Stage-3 definition)"][arm] = f"{p95(dl):.2f} s (n={len(dl)})" if dl else "n/a"
        out["occlusion-induced release"][arm] = f"{occ_rel}/{occ_n} LOST_OCCLUDED observations"
        V = [r for r in ev if r["arm"] == arm]
        for sysn, lab in (("pid", "PID"), ("neat", "NEAT"), ("vlm", "Qwen2.5-VL")):
            G = [r for r in V if r["system"] == sysn and r["scenario"] == "gs_stop"]
            ok = sum(r["min_front_to_line_m"] not in ("", None) and float(r["min_front_to_line_m"]) >= 0
                     and int(float(r["stop_events_ge_1s"] or 0)) >= 1 for r in G)
            out[f"{lab} GREEN STOP spatial stopping"][arm] = f"{ok}/{len(G)}"
        S = [r for r in V if r["scenario"] == "gs_stop_proceed"]
        out["valid sequential release (gs_stop_proceed)"][arm] = f"{sum(r['valid_release_success'] == 'True' for r in S)}/{len(S)}"
    keys = ["measure", "stage3_reference", *ARMS]
    with open(HERE / "STAGE_COMPARISON.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(out.values())
    for r in out.values():
        print(r)


if __name__ == "__main__":
    main()
