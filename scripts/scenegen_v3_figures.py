"""Figures of the v3 full run (PNG + PDF, colour-blind-safe Okabe-Ito colours, grades on one blue ramp).

    python scripts/scenegen_v3_figures.py <out_dir> <full_run_dir> <diversity_dir> <eval.csv> [<eval.csv> ...]

full_run_dir = reports/scenario_generation_v3/data/full_run (tables/by_dimension.csv, tables/overlap_split.csv)
diversity_dir = reports/scenario_generation_v3/data/diversity_full (funnel.csv)
"""
import csv
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

OUT, FR, DIV, EVALS = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
os.makedirs(OUT, exist_ok=True)
ORACLE = {"oracle": ("Reference oracle (frozen)", "#0072B2"), "oracle_exp": ("Experimental oracle (frozen version)", "#E69F00")}
GRADE = {"G3": "#08306B", "G2": "#4292C6", "G1": "#9ECAE1", "G0": "#DEEBF7"}
BAND_M = 16.59
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.color": "#DDDDDD", "grid.linewidth": 0.6, "axes.axisbelow": True})


def read(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def save(fig, name):
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(OUT, f"{name}.{ext}"), dpi=200)
    plt.close(fig)


rows = [r for p in EVALS for r in read(p)]
seeds = sorted({r["scenario_id"][:3] for r in rows})

# 1. grade distribution per oracle and seed
fig, ax = plt.subplots(figsize=(6.5, 2.6))
labels, y = [], 0
for ctl in ORACLE:
    for s in seeds + ["all"]:
        sub = [r for r in rows if r["controller"] == ctl and (s == "all" or r["scenario_id"].startswith(s))]
        left = 0
        for g in ("G3", "G2", "G1", "G0"):
            n = sum(r["ext_final_grade"] == g for r in sub)
            ax.barh(y, n / len(sub) * 100, left=left, color=GRADE[g], edgecolor="white", linewidth=1,
                    label=g if y == 0 else None)
            if n / len(sub) > 0.06:
                ax.text(left + n / len(sub) * 50, y, f"{n}", ha="center", va="center", fontsize=7,
                        color="white" if g in ("G3", "G2") else "black")
            left += n / len(sub) * 100
        labels.append(f"{'Reference' if ctl == 'oracle' else 'Experimental'}  {s.replace('sg', 'seed ')}")
        y += 1
ax.set_yticks(range(len(labels)), labels)
ax.invert_yaxis()
ax.set_xlabel("Share of scenes (%)")
ax.set_xlim(0, 100)
ax.legend(ncol=4, loc="lower center", bbox_to_anchor=(0.5, 1.0), frameon=False)
save(fig, "fig1_grades_by_seed")

# 2. stop distance before the line, both oracles
fig, ax = plt.subplots(figsize=(6.5, 2.6))
bins = [x * 0.25 for x in range(14, 77)]
for ctl, (name, col) in ORACLE.items():
    v = [float(r["ext_stop_d_stop_m"]) for r in rows if r["controller"] == ctl and r["ext_stop_d_stop_m"] not in ("", None)]
    ax.hist(v, bins=bins, color=col, alpha=0.75, label=f"{name} (n={len(v)})", edgecolor="white", linewidth=0.3)
ax.axvline(BAND_M, color="#333333", linestyle="--", linewidth=1)
ax.text(BAND_M + 0.1, ax.get_ylim()[1] * 0.92, "approach band ends (16.59 m)", fontsize=7)
ax.set_xlabel("Stop position: distance before the stop line (m)")
ax.set_ylabel("Episodes")
ax.legend(frameon=False, fontsize=7)
save(fig, "fig2_stop_distance")

# 3. reference-oracle G2 share by motif set and by authority
dim = read(os.path.join(FR, "tables", "by_dimension.csv"))
fig, axes = plt.subplots(1, 2, figsize=(6.5, 2.8))
for ax, d, title in ((axes[0], "motif_set", "Motif set"), (axes[1], "authority", "Authority")):
    sub = [r for r in dim if r["controller"] == "oracle" and r["dimension"] == d and int(r["scenes"]) >= 30]
    sub.sort(key=lambda r: r["value"])
    share = [int(r["G2"]) / int(r["scenes"]) * 100 for r in sub]
    ax.barh(range(len(sub)), share, color=ORACLE["oracle"][1], height=0.6)
    for i, (r, s) in enumerate(zip(sub, share)):
        ax.text(s + 1, i, f"{r['G2']}/{r['scenes']}", va="center", fontsize=7)
    ax.set_yticks(range(len(sub)), [r["value"] for r in sub], fontsize=7)
    ax.invert_yaxis()
    ax.set_xlim(0, 85)
    ax.set_xlabel("Reference-oracle G2 share (%)")
    ax.set_title(title, fontsize=9)
save(fig, "fig3_reference_g2_share")

# 4. funnel per seed (log scale)
fun = read(os.path.join(DIV, "funnel.csv"))
keep = ["total_candidates", "offline_valid", "semantically_distinct", "behaviour_x_DSC", "behaviour_x_layout",
        "behaviourally_distinct", "executed_oracle", "g3_oracle", "g3_oracle_exp"]
fun = [r for r in fun if r["stage"] in keep]
fun.sort(key=lambda r: keep.index(r["stage"]))
cols = [c for c in fun[0] if c != "stage"]
fig, ax = plt.subplots(figsize=(6.5, 3.0))
seedcol = ["#0072B2", "#E69F00", "#009E73"]
h = 0.26
for j, c in enumerate(cols):
    ax.barh([i + (j - 1) * h for i in range(len(fun))], [int(r[c]) for r in fun], height=h, color=seedcol[j],
            label=c.replace("s", "seed "))
ax.set_xscale("log")
ax.set_yticks(range(len(fun)), [r["stage"].replace("_", " ") for r in fun], fontsize=7)
ax.invert_yaxis()
ax.set_xlabel("Count (log scale)")
ax.legend(frameon=False, fontsize=7, loc="lower right")
save(fig, "fig4_funnel")

# 5. seen vs not seen in development
ov = read(os.path.join(FR, "tables", "overlap_split.csv"))
fig, ax = plt.subplots(figsize=(6.5, 2.4))
groups = [("development", "seen"), ("development", "not_seen"), ("overlap_class", "unseen_behaviour")]
x = range(len(groups))
for k, (ctl, (name, col)) in enumerate(ORACLE.items()):
    vals, ns = [], []
    for g, v in groups:
        r = next(r for r in ov if r["controller"] == ctl and r["grouping"] == g and r["value"] == v)
        vals.append(float(r["g3_share_of_evaluated"]) * 100)
        ns.append(f"{r['G3']}/{r['scenes']}")
    xs = [i + (k - 0.5) * 0.35 for i in x]
    ax.bar(xs, vals, width=0.35, color=col, label=name)
    for xx, vv, nn in zip(xs, vals, ns):
        ax.text(xx, vv + 1.5, nn, ha="center", fontsize=7)
ax.set_xticks(list(x), ["Seen in development", "Not seen in development", "Behaviour not seen"])
ax.set_ylabel("G3 share (%)")
ax.set_ylim(0, 115)
ax.legend(frameon=False, fontsize=7, ncol=2, loc="lower center", bbox_to_anchor=(0.5, 1.0))
save(fig, "fig5_seen_unseen")
print("figures written to", OUT)
