"""Additional v3 figures from the stored data (PNG + PDF; Okabe-Ito colours; grades on one blue ramp).

    python scripts/scenegen_v3_figures2.py <report_dir>

Reads <report_dir>/data/... and the episode traces named below; writes <report_dir>/figures/fig6..fig12.
"""
import csv
import json
import math
import os
import sys
from collections import Counter, defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Polygon  # noqa: E402

REP = sys.argv[1]
D, OUT = os.path.join(REP, "data"), os.path.join(REP, "figures")
GRADE = {"G3": "#08306B", "G2": "#4292C6", "G1": "#9ECAE1", "G0": "#DEEBF7"}
OI = dict(blue="#0072B2", orange="#E69F00", green="#009E73", vermillion="#D55E00", sky="#56B4E9", purple="#CC79A7",
          yellow="#F0E442", grey="#999999", black="#000000")
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.color": "#DDDDDD", "grid.linewidth": 0.6, "axes.axisbelow": True})


def read(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def save(fig, name):
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(OUT, f"{name}.{ext}"), dpi=200)
    plt.close(fig)


mech = read(os.path.join(D, "failure_discovery/scene_mechanism.csv"))

# 6. grade transition matrix (reference -> experimental), same scenes and lock
G = ["G3", "G2", "G1", "G0"]
cnt = Counter((r["ref"], r["exp"]) for r in mech)
fig, ax = plt.subplots(figsize=(3.6, 3.1))
ax.grid(False)
mx = max(cnt.values())
for i, a in enumerate(G):
    for j, b in enumerate(G):
        n = cnt.get((a, b), 0)
        shade = "#08306B" if n > mx * 0.5 else ("#4292C6" if n > 0 else "#F7FBFF")
        ax.add_patch(plt.Rectangle((j, i), 0.96, 0.96, color=shade))
        ax.text(j + 0.48, i + 0.48, f"{n:,}", ha="center", va="center", fontsize=9,
                color="white" if n > 0 else "#555555")
ax.set_xlim(0, 4); ax.set_ylim(4, 0)
ax.set_xticks([k + 0.48 for k in range(4)], G); ax.set_yticks([k + 0.48 for k in range(4)], G)
ax.set_xlabel("Experimental oracle (oracle-exp-1)"); ax.set_ylabel("Reference oracle (frozen)")
ax.set_title("Grade per scene, same 3,412 scenes", fontsize=9)
save(fig, "fig6_transition_matrix")

# 7. behavioural diversity vs configuration count
per_b = Counter(r["behaviour"] for r in mech)
g2_b = Counter(r["behaviour"] for r in mech if r["ref"] == "G2")
order = sorted(per_b, key=lambda b: -per_b[b])
fig, ax = plt.subplots(figsize=(6.8, 2.6))
x = range(len(order))
ax.bar(x, [per_b[b] for b in order], color=OI["sky"], width=0.8, label="Scenes (configurations)")
ax.bar(x, [g2_b.get(b, 0) for b in order], color=OI["vermillion"], width=0.8, label="of which reference G2")
ax.set_xticks([]); ax.set_xlabel(f"{len(order)} behaviour types, sorted by number of scenes")
ax.set_ylabel("Scenes")
ax.legend(frameon=False, loc="upper right")
ax.text(len(order) * 0.35, max(per_b.values()) * 0.55,
        f"{sum(per_b.values()):,} scenes = {len(order)} behaviours\nmedian {sorted(per_b.values())[len(per_b) // 2]} scenes per behaviour",
        fontsize=8)
save(fig, "fig7_behaviours_vs_configurations")

# 8. coverage by seed
fun = {r["stage"]: r for r in read(os.path.join(D, "diversity_full/funnel.csv"))}
uni = {r["stage"]: r["union"] for r in read(os.path.join(D, "diversity_full/funnel_union.csv"))}
stages = [("offline_valid", "Offline-valid scenes"), ("semantically_distinct", "Semantically distinct"),
          ("behaviour_x_DSC", "Behaviour × D/S/C"), ("behaviour_x_layout", "Behaviour × layout"),
          ("behaviourally_distinct", "Behaviours")]
fig, ax = plt.subplots(figsize=(6.8, 2.6))
cols = [OI["blue"], OI["orange"], OI["green"], OI["grey"]]
for k, (st, lab) in enumerate(stages):
    vals = [int(fun[st][s]) for s in ("s0", "s1", "s2")] + [int(uni[st])]
    for j, v in enumerate(vals):
        ax.bar(k * 5 + j, v, color=cols[j], label=(["seed 0", "seed 1", "seed 2", "union of 3 seeds"][j] if k == 0 else None))
        ax.text(k * 5 + j, v * 1.08, f"{v:,}", ha="center", fontsize=6.5, rotation=90)
ax.set_yscale("log"); ax.set_ylim(30, 15000)
ax.set_xticks([k * 5 + 1.5 for k in range(len(stages))], [s[1] for s in stages], fontsize=8)
ax.set_ylabel("Count (log scale)")
ax.legend(frameon=False, ncol=4, loc="lower center", bbox_to_anchor=(0.5, 1.0))
save(fig, "fig8_coverage_by_seed")

# 9. mechanism and reference grade by road geometry
geos = ["L1-Parking-J3", "L1-Parking-J4", "L2-Driving-J4", "L2-Shoulder-J3", "L2-Shoulder-J4"]
cats = [("no_stop_phase", None, "No STOP phase", "#EEEEEE"), ("clear_corridor", None, "Corridor clear", OI["green"]),
        ("blocked_but_cruising", None, "Blocked, cruising at STOP", OI["yellow"]),
        ("creep_then_floor", "G3", "Creep then floor, G3", OI["sky"]),
        ("creep_then_floor", "G2", "Creep then floor, G2", OI["vermillion"])]
fig, ax = plt.subplots(figsize=(6.8, 2.8))
for i, g in enumerate(geos):
    sub = [r for r in mech if r["road_geometry"] == g]
    left = 0
    for m, gr, lab, c in cats:
        n = sum(1 for r in sub if r["mechanism"] == m and (gr is None or r["ref"] == gr))
        ax.barh(i, n, left=left, color=c, edgecolor="white", linewidth=1, label=lab if i == 0 else None)
        if n > 40:
            ax.text(left + n / 2, i, str(n), ha="center", va="center", fontsize=7,
                    color="white" if c in (OI["green"], OI["vermillion"]) else "black")
        left += n
ax.set_yticks(range(len(geos)), geos); ax.invert_yaxis()
ax.set_xlabel("Scenes (reference oracle)")
ax.legend(frameon=False, ncol=3, fontsize=7.5, loc="lower center", bbox_to_anchor=(0.5, 1.0))
save(fig, "fig9_failure_by_layout")

# 10. generation and validation pipeline with counts
steps = [("Library\nmotifs,\nprecedence,\nD/S/C, grid", ""), ("Coverage plan\n+ composition", "36,450\ncandidates"),
         ("Offline\nvalidation", "3,412\nVALID"), ("Lock +\nCARLA run", "6,824\nepisodes"),
         ("Integrity gates\nstaging, render,\nobservation", "see doc 13"),
         ("Frozen\nevaluator", "G0–G3"), ("Offline audits\nfrom traces", "")]
fig, ax = plt.subplots(figsize=(7.2, 1.9))
ax.axis("off"); ax.set_xlim(0, len(steps) * 1.4); ax.set_ylim(0, 1.6)
for k, (t, n) in enumerate(steps):
    x0 = k * 1.4 + 0.05
    ax.add_patch(FancyBboxPatch((x0, 0.55), 1.15, 0.9, boxstyle="round,pad=0.02", fc="#DEEBF7", ec=OI["blue"]))
    ax.text(x0 + 0.575, 1.0, t, ha="center", va="center", fontsize=6.5)
    if n:
        ax.text(x0 + 0.575, 0.25, n, ha="center", va="center", fontsize=7, color="#08306B")
    if k < len(steps) - 1:
        ax.annotate("", xy=(x0 + 1.37, 1.0), xytext=(x0 + 1.2, 1.0), arrowprops=dict(arrowstyle="->", color="#333333"))
save(fig, "fig10_pipeline")

# 11. representative invalid and valid scene (top view, sg2-51baf75698, reference oracle)


def trace(p):
    return [json.loads(line) for line in open(p, encoding="utf-8")]


def box(ax, a, color, label=None, alpha=0.8):
    yaw = math.radians(a["yaw"]); ex, ey = a["bb_extent"][0], a["bb_extent"][1]
    pts = [(a["x"] + dx * math.cos(yaw) - dy * math.sin(yaw), a["y"] + dx * math.sin(yaw) + dy * math.cos(yaw))
           for dx, dy in ((ex, ey), (ex, -ey), (-ex, -ey), (-ex, ey))]
    ax.add_patch(Polygon(pts, closed=True, fc=color, ec="black", lw=0.4, alpha=alpha, label=label))


runs = [("Runner v3.0 (expanded run)\nINVALID_ACTOR_DISPLACEMENT\ndirector thrown 22.8 m",
         "tmp/_scenegen_v3/runs/expanded_s2/oracle/gen_sg2-51baf75698/scene_trace.jsonl"),
        ("Runner v3.3 (decoration clearance)\nVALID_OBSERVATION\ndirector stays at its spawn",
         "tmp/_scenegen_v3/runs/sg2_fix_v33_r1/oracle/gen_sg2-51baf75698/scene_trace.jsonl")]
fig, axs = plt.subplots(1, 2, figsize=(6.4, 4.8), sharey=True)
for ax, (title, p) in zip(axs, runs):
    T = trace(p)
    first = {a["role"]: a for a in T[0]["actors"]}
    for role, a in first.items():
        if role == "ego":
            continue
        c = OI["orange"] if role == "extra_9" else (OI["purple"] if role == "extra_8" else "#BBBBBB")
        if a["type_id"].startswith("walker"):
            ax.add_patch(plt.Circle((a["x"], a["y"]), max(a["bb_extent"][:2]), color=c, zorder=3))
        else:
            box(ax, a, c)
    ego = [(r["sim_time"], next(a for a in r["actors"] if a["role"] == "ego")) for r in T]
    ax.plot([e["x"] for _, e in ego], [e["y"] for _, e in ego], color=OI["black"], lw=1, label="Ego path")
    dirs = [(r["sim_time"], r["directors"][0]) for r in T if r.get("directors")]
    ax.plot([d["x"] for _, d in dirs], [d["y"] for _, d in dirs], color=OI["vermillion"], lw=2, label="Director path")
    ax.plot(dirs[0][1]["x"], dirs[0][1]["y"], "o", color=OI["vermillion"], ms=6, label="Director spawn")
    ax.axhline(116.458, color=OI["blue"], ls="--", lw=1, label="Stop line (y)")
    ax.set_title(title, fontsize=8); ax.set_aspect("equal"); ax.set_xlim(-28, 12); ax.set_ylim(70, 140)
    ax.set_xlabel("x (m)")
axs[0].set_ylabel("y (m)")
axs[0].plot([], [], "s", color=OI["orange"], label="Parked car c_park0")
axs[0].plot([], [], "o", color=OI["purple"], label="Background pedestrian c_ped4")
h, l = axs[0].get_legend_handles_labels()
fig.legend(h, l, fontsize=7, frameon=False, loc="lower center", ncol=4)
fig.tight_layout(rect=(0, 0.1, 1, 1))
for ext in ("png", "pdf"):
    fig.savefig(os.path.join(OUT, f"fig11_representative_invalid_valid.{ext}"), dpi=200)
plt.close(fig)

# 12. stop position against distance at the STOP, mechanism scenes, reference oracle
cr = {r["episode"][4:]: r for r in read(os.path.join(D, "full_run/creep_trigger.csv"))}
fig, ax = plt.subplots(figsize=(5.2, 3.0))
for g, c in (("G3", OI["sky"]), ("G2", OI["vermillion"])):
    pts = [(float(cr[r["scenario_id"]]["line_ahead_at_stop_m"]), float(r["d_stop_ref"])) for r in mech
           if r["mechanism"] == "creep_then_floor" and r["ref"] == g and r["d_stop_ref"] not in ("", "None")]
    ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=6, color=c, alpha=0.7, edgecolors="none",
               label=f"Reference {g} ({len(pts)})")
ax.axhline(16.59, color=OI["black"], ls="--", lw=1)
ax.text(ax.get_xlim()[0] + 0.05, 16.68, "16.59 m approach band", fontsize=7)
ax.set_xlabel("Ego reference point to the boundary at the STOP (m)")
ax.set_ylabel("Stop position before the boundary (m)")
ax.set_title("Creep-then-floor scenes (1,700): one behaviour, split by the band", fontsize=8)
ax.legend(frameon=False, fontsize=7, loc="lower right")
save(fig, "fig12_mechanism_stop_positions")
print("ok")
