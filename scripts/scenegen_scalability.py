"""Stage-5 estimates for 1,000 generated scenes x {1 system, 3 seeds, 14 systems, 14 systems x 3 seeds}, from measured
per-episode wall time, disk and API cost (no extrapolation beyond linear scaling; every input is listed with its source).

    python scripts/scenegen_scalability.py <out_dir>
"""
import collections
import csv
import glob
import json
import os
import statistics as st
import subprocess
import sys

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
SYSTEMS = ["oracle", "baseline", "pid", "mpc", "cilrs", "aim", "neat", "tcp", "transfuser", "interfuser", "openemma",
           "qwen2.5-vl", "qwen3-vl", "glm-4.5v"]


def walls(paths):
    by = collections.defaultdict(list)
    for f in paths:
        for l in open(f, encoding="utf-8"):
            if '"episode"' in l:
                r = json.loads(l)
                if r.get("event") == "episode" and r.get("wall_s"):
                    by[r["model"]].append(r["wall_s"])
    return {m: st.median(v) for m, v in by.items()}, {m: len(v) for m, v in by.items()}


w25, n25 = walls(["tmp/_carla10_area/run_log.jsonl"])                       # 25 s horizon, protocol runner
w45, n45 = walls(glob.glob("tmp/_gs/*/run_log.jsonl"))                      # 45 s horizon (GS), protocol runner
both = [m for m in w45 if m in w25]
ratio = st.median(w45[m] / w25[m] for m in both)
gen = collections.defaultdict(list)                                         # generated scenes, scenegen runner
for f in glob.glob("tmp/_scenegen/runs_stage4/run_log.jsonl"):
    for l in open(f, encoding="utf-8"):
        r = json.loads(l)
        if r.get("runtime_s") and not r.get("exception"):
            gen[r["controller"]].append(r["runtime_s"])
g_oracle = st.median(gen["oracle"]) if gen.get("oracle") else None
# disk per episode (generated scenes)
sizes = []
for d in glob.glob("tmp/_scenegen/runs_stage4/oracle/gen_*")[:10]:
    sizes.append(sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs))
disk_gb = st.median(sizes) / 1e9 if sizes else None
cost45 = {"qwen2.5-vl": 0.2158 / 29, "glm-4.5v": 0.1823 / 30, "qwen3-vl": 0.0611 / 42 * ratio}   # batch-4 provider usage
cost_src = {"qwen2.5-vl": "measured, 45 s GS episodes", "glm-4.5v": "proxy: GLM-4.6V 45 s GS episodes (same provider route)",
            "qwen3-vl": "measured at 25 s, scaled by the 45/25 s wall ratio"}
rows = []
for m in SYSTEMS:
    if m in w45:
        t45, src = w45[m], f"measured, 45 s horizon, n={n45[m]}"
    else:
        t45, src = w25[m] * ratio, f"25 s median (n={n25[m]}) x {ratio:.2f}"
    if g_oracle and m in w45 and "oracle" in w45:
        tg = g_oracle * t45 / w45["oracle"]
    else:
        tg = (g_oracle or w45["oracle"]) * t45 / w45["oracle"]
    if m == "oracle" and g_oracle:
        tg, src = g_oracle, f"measured, generated scenes, n={len(gen['oracle'])}"
    rows.append(dict(system=m, wall_s_per_episode=round(tg, 1), wall_source=src, api_usd_per_episode=round(cost45.get(m, 0.0), 5),
                     api_source=cost_src.get(m, "none (local model)")))
with open(os.path.join(OUT, "per_system.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
t = {r["system"]: r["wall_s_per_episode"] for r in rows}
c = {r["system"]: r["api_usd_per_episode"] for r in rows}
plans = [("1k x 1 (oracle)", ["oracle"], 1), ("1k x 3 seeds (oracle)", ["oracle"], 3), ("1k x 14 systems", SYSTEMS, 1),
         ("1k x 14 systems x 3 seeds", SYSTEMS, 3)]
out = []
for name, sys_, seeds in plans:
    eps = 1000 * len(sys_) * seeds
    hours = 1000 * seeds * sum(t[s] for s in sys_) / 3600
    out.append(dict(plan=name, episodes=eps, wall_hours_one_server=round(hours, 1), wall_days_one_server=round(hours / 24, 2),
                    api_usd=round(1000 * seeds * sum(c[s] for s in sys_), 2),
                    disk_tb_png_frames=round(eps * disk_gb / 1000, 2) if disk_gb else "",
                    generation_s=round(1.5 * seeds, 1)))
with open(os.path.join(OUT, "scalability.csv"), "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
json.dump(dict(ratio_45_25=ratio, ratio_models=both, generated_oracle_median_s=g_oracle, generated_runs=len(gen.get("oracle", [])),
               generated_by_controller={k: st.median(v) for k, v in gen.items()}, disk_gb_per_episode=disk_gb, disk_sample=len(sizes)),
          open(os.path.join(OUT, "inputs.json"), "w"), indent=1)
for r in out:
    print(r)
