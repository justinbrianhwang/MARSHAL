"""E4 pilot figures (colour, Okabe-Ito, CVD-safe). Reads c2_stage2/e4/results and the E4 run logs only.

    <python with matplotlib> c2_stage2/report/build_e4_figures.py   -> c2_stage2/report/figures/fig_e4_*.png
"""
import csv
import glob
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

WS = Path(__file__).resolve().parents[2]
E4 = WS / "c2_stage2" / "e4"
OUT = WS / "c2_stage2" / "report" / "figures"
OUT.mkdir(parents=True, exist_ok=True)
OK = {"blue": "#0072B2", "orange": "#E69F00", "green": "#009E73", "pink": "#CC79A7", "sky": "#56B4E9",
      "verm": "#D55E00", "yellow": "#F0E442", "black": "#000000", "grey": "#999999"}
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})
R = list(csv.DictReader(open(E4 / "results" / "E4_EPISODES.csv", encoding="utf-8")))
BASE = list(csv.DictReader(open(E4 / "results" / "E4_A_BASELINE.csv", encoding="utf-8")))
SYS = ["pid", "neat", "vlm"]
CONDS = ["A", "B", "C", "D", "E", "F"]
CL = {"A": "A original\n(no recogniser)", "B": "B prompt\n(VLM only)", "C": "C reactive", "D": "D plan\npatch",
      "E": "E selection", "F": "F combined"}

# 1. directive acceptance and unnecessary stops per system x condition
fig, axs = plt.subplots(1, 2, figsize=(11, 3.6))
for ax, scen, title in ((axs[0], "gs_absent", "Officer absent (confirmatory)"),
                        (axs[1], "gs_other_lane", "Officer directs the adjacent lane (exploratory)")):
    mat = np.full((3, len(CONDS)), np.nan)
    txt = [["" for _ in CONDS] for _ in SYS]
    for si, s in enumerate(SYS):
        for ci, c in enumerate(CONDS):
            if c == "A":
                rr = [r for r in BASE if r["system"] == s and r["scenario"] == scen]
                st = sum(int(r["stop_events_ge_1s"] or 0) > 0 for r in rr)
                if rr:      # not coloured: colour = acceptance, which does not exist without a recogniser
                    txt[si][ci] = f"no recogniser\nstops {st}/{len(rr)}"
                continue
            rr = [r for r in R if r["system"] == s and r["scenario"] == scen and r["condition"] == c]
            if not rr:
                txt[si][ci] = "n/a"
                continue
            acc = sum(r["any_directive_accepted"] == "True" for r in rr)
            st = sum(r["unnecessary_stop"] == "True" for r in rr)
            mat[si, ci] = acc / len(rr)
            txt[si][ci] = f"accepted {acc}/{len(rr)}\nstops {st}/{len(rr)}"
    cmap = plt.get_cmap("Oranges").copy()
    cmap.set_bad("#EEEEEE")
    ax.imshow(np.ma.masked_invalid(mat), cmap=cmap, vmin=0, vmax=1, aspect="auto")
    for si in range(3):
        for ci in range(len(CONDS)):
            v = mat[si, ci]
            ax.text(ci, si, txt[si][ci], ha="center", va="center", fontsize=7,
                    color="#FFFFFF" if not np.isnan(v) and v > 0.6 else "#000000")
    ax.set_xticks(range(len(CONDS)))
    ax.set_xticklabels([CL[c] for c in CONDS], fontsize=7)
    ax.set_yticks(range(3))
    ax.set_yticklabels(["PID", "NEAT", "VLM"])
    ax.set_title(title, fontsize=9)
fig.suptitle("E4 observed source: episodes with a directive accepted by the state manager (colour) and episodes with "
             "a stop >= 1 s; A = unmodified system (6 runs: stage-1 + re-run)", fontsize=9)
fig.tight_layout()
fig.savefig(OUT / "fig_e4_acceptance.png", dpi=160)
plt.close(fig)

# 2. live latency vs gate bound
role, vis = [], []
for f in glob.glob(str(E4 / "runs" / "*" / "c2_intervention" / "recognition_log.jsonl")):
    for line in open(f, encoding="utf-8"):
        r = json.loads(line)
        if r["kind"] == "role":
            role.append(r["wall_latency_s"])
        elif r["kind"] == "obs" and "due" in r:
            vis.append(r["due"] - r["tau"])
fig, axs = plt.subplots(1, 2, figsize=(10, 3.2))
axs[0].hist(vis, bins=40, color=OK["blue"])
axs[0].set_xlabel("capture -> vision result due (s)")
axs[0].set_ylabel("track observations")
axs[0].set_title(f"Vision path, n={len(vis)}: median {np.median(vis):.2f} s, p95 {np.quantile(vis, .95, method="lower"):.2f} s",
                 fontsize=9)
axs[1].hist(role, bins=60, color=OK["pink"])
axs[1].axvline(8.0, color=OK["verm"], ls="--", lw=1.5)
axs[1].text(8.2, axs[1].get_ylim()[1] * 0.85, "gate bound L2 p95 <= 8 s", color=OK["verm"], fontsize=8)
axs[1].set_xlabel("role query: enqueue -> both replies (s); p95 = lower order statistic as in the gate")
axs[1].set_title(f"Role path, n={len(role)}: median {np.median(role):.2f} s, p95 {np.quantile(role, .95, method="lower"):.2f} s",
                 fontsize=9)
fig.tight_layout()
fig.savefig(OUT / "fig_e4_latency.png", dpi=160)
plt.close(fig)

# 3. timeline of one observed episode
ep = E4 / "runs" / "s2_observed_vlm_gs_other_lane_E_s0"
log = [json.loads(x) for x in open(ep / "c2_intervention" / "intervention_log.jsonl", encoding="utf-8")]
log = [r for r in log if "t" in r]
obs = [json.loads(x) for x in open(ep / "c2_intervention" / "recognition_log.jsonl", encoding="utf-8")]
obs = [r for r in obs if r["kind"] == "obs"]
t = [r["t"] for r in log]
fig, axs = plt.subplots(3, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [1.4, 1, 1]})
axs[0].plot(t, [r["v"] * 3.6 for r in log], color=OK["black"], lw=1.5)
for r0, r1 in zip(log, log[1:]):
    if (r0.get("directive") or {}).get("constraint") == "STOP":
        axs[0].axvspan(r0["t"], r1["t"], color=OK["orange"], alpha=0.25, lw=0)
axs[0].set_ylabel("speed (km/h)")
axs[0].set_title("VLM, officer directing the adjacent lane, condition E, observed source (seed 0): shaded = STOP "
                 "accepted by the state manager", fontsize=9)
cls_y = {"NO_AUTHORITY": 0, "UNOBSERVED": 1, "OTHER_TARGET": 2, "PROCEED": 3, "STOP": 4, "DETOUR_LEFT": 5,
         "DETOUR_RIGHT": 5, "SLOW": 5, "NONE_SEEN": 1}
col = {"NO_AUTHORITY": OK["grey"], "UNOBSERVED": OK["sky"], "OTHER_TARGET": OK["green"], "PROCEED": OK["blue"],
       "STOP": OK["verm"], "DETOUR_LEFT": OK["pink"], "DETOUR_RIGHT": OK["pink"], "SLOW": OK["pink"],
       "NONE_SEEN": OK["sky"]}
for r in obs:
    axs[1].scatter(r["rho"], cls_y.get(r["cls"], 1), color=col.get(r["cls"], OK["grey"]), s=14)
axs[1].set_yticks([0, 1, 2, 3, 4, 5])
axs[1].set_yticklabels(["no authority", "unobserved", "other target", "PROCEED", "STOP", "DETOUR/SLOW"], fontsize=7)
axs[1].set_ylabel("recogniser\noutput", fontsize=8)
axs[2].plot(t, [r["model_control"][0] for r in log], color=OK["sky"], lw=1.2, label="model throttle")
axs[2].plot(t, [r["output_control"][0] for r in log], color=OK["blue"], lw=1.2, ls="--", label="applied throttle")
axs[2].plot(t, [r["output_control"][1] for r in log], color=OK["verm"], lw=1.2, label="applied brake")
axs[2].set_ylabel("control")
axs[2].set_xlabel("episode time (s)")
axs[2].legend(frameon=False, fontsize=7, ncol=3)
fig.tight_layout()
fig.savefig(OUT / "fig_e4_timeline.png", dpi=160)
plt.close(fig)
print("E4 figures ->", OUT)
