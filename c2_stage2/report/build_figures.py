"""Stage-2 report figures (colour, Okabe-Ito, CVD-safe). Reads stage-2 result files only.

    <python with matplotlib> c2_stage2/report/build_figures.py   -> c2_stage2/report/figures/*.png
"""
import csv
import json
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

WS = Path(__file__).resolve().parents[2]
S2 = WS / "c2_stage2"
OUT = S2 / "report" / "figures"
OUT.mkdir(parents=True, exist_ok=True)
OK = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})
K = ["R1", "R2", "R2b", "R3", "R4", "R5", "R6"]
LABEL = {"R1": "R1 STOP recall", "R2": "R2 PROCEED recall", "R2b": "R2b PROCEED->STOP", "R3": "R3 false STOP",
         "R4": "R4 civilian->authority", "R5": "R5 other-lane rejected", "R6": "R6 DETOUR direction"}
TH = {"R1": (">=", .8), "R2": (">=", .6), "R2b": ("<=", .1), "R3": ("<=", .05), "R4": ("<=", .05), "R5": (">=", .8),
      "R6": (">=", .6)}


def rows(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def frac(s):
    if not s or s == "n/a":
        return None
    n, d = s.split("/")
    return int(n) / int(d) if int(d) else None


# 1. recognition criteria by arm (DEV-2 + DEV-3 corrected cells)
arms = []
off = {r["arm"]: r for r in rows(S2 / "recog/final_h80/CRITERIA_DEV23.csv")}
live = {r["arm"]: r for r in rows(S2 / "recog/live_v5/CRITERIA_DEV23.csv")}
arms = [("single-frame VLM (S8M)", off["S8M"]), ("temporal-crop VLM (TC6)", off["TC6"]),
        ("hybrid, offline (HYBT)", off["HYBT"]), ("hybrid, live replay (selected)", live["HYBV_P3_W8_K0_PAR"])]
fig, axs = plt.subplots(1, 7, figsize=(15, 3.2), sharey=True)
for ax, k in zip(axs, K):
    vals = [frac(r[k]) for _, r in arms]
    ax.bar(range(len(arms)), [v or 0 for v in vals], color=OK[:len(arms)], width=0.7)
    op, th = TH[k]
    ax.axhline(th, color="#555555", ls="--", lw=1)
    ax.set_title(LABEL[k] + f"\n(pass {op} {th})", fontsize=8)
    ax.set_xticks([])
    ax.set_ylim(0, 1.05)
    for i, v in enumerate(vals):
        ax.text(i, (v or 0) + 0.02, "n/a" if v is None else f"{v:.2f}", ha="center", fontsize=7)
axs[0].set_ylabel("rate")
fig.legend([plt.Rectangle((0, 0), 1, 1, color=OK[i]) for i in range(len(arms))], [a for a, _ in arms],
           loc="lower center", ncol=4, frameon=False)
fig.suptitle("Recognition criteria, development sets DEV-2 + DEV-3 (corrected cells), observation level", y=1.02)
fig.tight_layout(rect=(0, 0.08, 1, 1))
fig.savefig(OUT / "fig_recognition_criteria.png", dpi=160, bbox_inches="tight")
plt.close(fig)

# 2. gesture recall by height band (pose-temporal model, 4-fold CV)
cv = rows(S2 / "recog/gesture_cv/GESTURE_CV.csv")
fig, ax = plt.subplots(figsize=(6.4, 3.4))
bands = ["0-60", "60-80", "80-100", "100-150", "150-inf"]
for i, gname in enumerate(["STOP", "PROCEED", "DETOUR_RIGHT", "DETOUR_LEFT", "NONE"]):
    rr = {r["height_px"]: float(r["recall"]) for r in cv if r["truth"] == gname}
    ax.plot(range(len(bands)), [rr.get(b) for b in bands], marker="o", color=OK[i], label=gname, lw=2)
ax.axvline(1.5, color="#555555", ls=":", lw=1)
ax.text(1.45, 0.05, "h_min = 80 px", fontsize=8, color="#555555", ha="right")
ax.set_xticks(range(len(bands)))
ax.set_xticklabels([b + " px" for b in bands])
ax.set_ylabel("recall (out-of-fold)")
ax.set_ylim(0, 1.02)
ax.set_title("Pose-temporal gesture model: recall by director height\n(DEV-2 + DEV-3, 4-fold CV by episode)", fontsize=9)
ax.legend(frameon=False, fontsize=8, ncol=3, loc="lower right")
fig.tight_layout()
fig.savefig(OUT / "fig_gesture_recall_by_height.png", dpi=160)
plt.close(fig)

# 3. live configuration grid
sel = rows(S2 / "recog/live_v5/SELECTION_TABLE.csv")
fig, axs = plt.subplots(1, 2, figsize=(10, 3.6))
for ax, k in zip(axs, ("R3", "R2")):
    for par, mk in ((True, "o"), (False, "s")):
        for wi, w in enumerate((1, 2, 4, 8)):
            pts = [r for r in sel if (r["parallel"] == str(par)) and int(r["workers"]) == w]
            ax.scatter([min(float(r["L2_p95_s"]), 60) for r in pts], [frac(r[k]) for r in pts], color=OK[wi],
                       marker=mk, s=22, alpha=0.85, label=f"W={w}, {'parallel' if par else 'sequential'} calls")
    top = sel[0]
    ax.scatter([float(top["L2_p95_s"])], [frac(top[k])], s=160, facecolors="none", edgecolors="#000000", lw=1.5)
    ax.axvline(8, color="#555555", ls="--", lw=1)
    op, th = TH[k]
    ax.axhline(th, color="#555555", ls=":", lw=1)
    ax.set_xlabel("role latency incl. queue, p95 (s; capped at 60)")
    ax.set_ylabel(LABEL[k])
axs[0].set_title("False STOP vs role latency (72 live configurations)")
axs[1].set_title("PROCEED recall vs role latency")
h, l = axs[0].get_legend_handles_labels()
fig.legend(h[:8], l[:8], loc="lower center", ncol=4, frameon=False, fontsize=7)
fig.tight_layout(rect=(0, 0.12, 1, 1))
fig.savefig(OUT / "fig_live_config_grid.png", dpi=160)
plt.close(fig)

# 4. privileged condition E vs frozen stage-1 conditions
E = rows(S2 / "e3p/results/S2_E_EPISODES.csv")
S1 = rows(WS / "c2/e3/results/E3_EPISODES.csv")
fig, axs = plt.subplots(1, 2, figsize=(10, 3.4))
conds = ["A", "C", "D", "CD", "E"]
for si, sysname in enumerate(("pid", "neat", "vlm")):
    ys = []
    for c in conds:
        src = E if c == "E" else S1
        v = [float(r["first_stop_front_m"]) for r in src if r["system"] == sysname and r["scenario"] == "gs_stop"
             and r["condition"] == c and r["first_stop_front_m"] not in ("", None)]
        ys.append(sum(v) / len(v) if v else float("nan"))
    axs[0].plot(range(len(conds)), ys, marker="o", color=OK[si], label=sysname.upper(), lw=2)
axs[0].set_xticks(range(len(conds)))
axs[0].set_xticklabels(["A original", "C reactive", "D plan patch", "CD combined", "E selection"], fontsize=8)
axs[0].set_ylabel("first stop: front to stop line (m)")
axs[0].set_title("GREEN STOP, privileged directive\n(mean of 3 seeds; PID A never stops)", fontsize=9)
axs[0].legend(frameon=False)
import numpy as np  # noqa: E402
mat = np.zeros((3, len(conds)))
txt = [["" for _ in conds] for _ in range(3)]
for si, sysname in enumerate(("pid", "neat", "vlm")):
    for ci, c in enumerate(conds):
        src = E if c == "E" else S1
        rr = [r for r in src if r["system"] == sysname and r["scenario"] == "detour" and r["condition"] == c]
        dc = sum(r["detour_completed"] == "True" for r in rr)
        co = sum(r["collision"] == "True" for r in rr)
        mat[si, ci] = dc / max(1, len(rr))
        txt[si][ci] = f"{dc}/{len(rr)} done\n{co} collision" + ("s" if co != 1 else "")
im = axs[1].imshow(mat, cmap="Blues", vmin=0, vmax=1, aspect="auto")
for si in range(3):
    for ci in range(len(conds)):
        axs[1].text(ci, si, txt[si][ci], ha="center", va="center", fontsize=7,
                    color="#FFFFFF" if mat[si, ci] > 0.6 else "#000000")
axs[1].set_xticks(range(len(conds)))
axs[1].set_xticklabels(["A", "C", "D", "CD", "E"])
axs[1].set_yticks(range(3))
axs[1].set_yticklabels(["PID", "NEAT", "VLM"])
axs[1].set_title("DETOUR, privileged directive (NEAT under E: fallback stop,\nno detour-capable planner)", fontsize=9)
fig.tight_layout()
fig.savefig(OUT / "fig_privileged_selection.png", dpi=160)
plt.close(fig)
print("figures ->", OUT)
