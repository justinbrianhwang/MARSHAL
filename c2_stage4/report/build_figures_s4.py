"""Stage-4 report figures (colour, Okabe-Ito; every value read from the CSVs named in each function).

    python c2_stage4/report/build_figures_s4.py -> c2_stage4/report/figures/*.png
"""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "report/figures"
OUT.mkdir(parents=True, exist_ok=True)
OI = {"orange": "#E69F00", "sky": "#56B4E9", "green": "#009E73", "yellow": "#F0E442", "blue": "#0072B2",
      "verm": "#D55E00", "purple": "#CC79A7", "grey": "#999999"}
ARM_C = {"S3": OI["orange"], "D4": OI["blue"], "N4": OI["grey"], "C4": OI["sky"]}
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})


def rd(p):
    p = ROOT / p
    return list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def fig_recall_by_band():
    """STOP recall by distance and by pixel band: Stage 3 (S3) vs Stage 4 (D4), replication arms."""
    rows = rd("replication/RECOG_BANDS.csv")
    if not rows:
        return
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 2.8))
    for ax, kind, order, xl in ((axs[0], "dist", ["0-15", "15-25", "25-40", ">40"], "true distance to officer (m)"),
                                (axs[1], "px", ["<30", "30-49", "50-79", "80-99", ">=100"], "officer box height (px)")):
        # N4 (far_mode none) emits no far-range or precaution readings, so its recall is over a different reading set
        arms = [a for a in ("S3", "C4", "D4") if any(r["arm"] == a for r in rows)]
        w = 0.8 / len(arms)
        for i, a in enumerate(arms):
            vals, ns = [], []
            for b in order:
                r = next((r for r in rows if r["arm"] == a and r["band_kind"] == kind and r["band"] == b), None)
                vals.append(fnum(r["STOP_recall"]) if r and r["STOP_recall"] else np.nan)
                ns.append(int(r["STOP_n"]) if r else 0)
            x = np.arange(len(order)) + (i - (len(arms) - 1) / 2) * w
            ax.bar(x, vals, w * 0.92, color=ARM_C[a], label=a)
            for xi, v, n in zip(x, vals, ns):
                ax.text(xi, (0 if np.isnan(v) else v) + 0.02, f"n={n}", ha="center", va="bottom", fontsize=6, rotation=90)
        ax.set_xticks(range(len(order)), order)
        ax.set_ylim(0, 1.25)
        ax.set_xlabel(xl)
        ax.set_ylabel("STOP recall")
    axs[1].legend(frameon=False, fontsize=8, loc="upper left")
    fig.suptitle("STOP recognition by band (truth: rendered arm up + STOP gesture id; abstentions count as misses)",
                 fontsize=9)
    fig.tight_layout()
    fig.savefig(OUT / "fig_s4_recall_by_band.png", dpi=200)
    plt.close(fig)


def fig_paired_line():
    """Paired minimum distance to the stop line before release, D4 vs S3 and D4 vs N4 (replication)."""
    P = rd("replication/REP_PAIRS.csv")
    if not P:
        return
    fig, axs = plt.subplots(1, 2, figsize=(7.2, 3.0), sharey=True)
    for ax, comp, other in ((axs[0], "D4-S3", "S3"), (axs[1], "D4-N4", "N4")):
        Q = [p for p in P if p["comparison"] == comp and fnum(p["line_a"]) is not None and fnum(p["line_b"]) is not None]
        CL = -12.0  # values below are drove-through-without-stopping cells (-116 to -132 m), drawn clipped
        c = lambda v: max(v, CL)  # noqa: E731
        for p in Q:
            ax.plot([0, 1], [c(fnum(p["line_b"])), c(fnum(p["line_a"]))], color=OI["grey"], lw=0.7, alpha=0.7)
        for x, key, col in ((0, "line_b", ARM_C[other]), (1, "line_a", ARM_C["D4"])):
            v = [fnum(p[key]) for p in Q]
            ax.scatter([x] * sum(u >= CL for u in v), [u for u in v if u >= CL], color=col, s=14, zorder=3)
            k = sum(u < CL for u in v)
            if k:
                ax.scatter([x], [CL], marker="v", color=col, s=40, zorder=3)
                ax.text(x + 0.08, CL, f"{k} drove through (< {CL:.0f} m, clipped)", fontsize=6.5, va="center")
        ax.set_ylim(CL - 2, 16)
        ax.axhline(0, color=OI["verm"], lw=1, ls="--")
        ax.text(1.45, 0, "stop line", color=OI["verm"], fontsize=7, va="center", ha="right")
        ax.set_xticks([0, 1], [other, "D4"])
        ax.set_xlim(-0.4, 1.5)
        ax.set_title(f"{comp} ({len(Q)} pairs)", fontsize=9)
    axs[0].set_ylabel("min distance to line before release (m)\n(negative = crossed)")
    fig.tight_layout()
    fig.savefig(OUT / "fig_s4_paired_line.png", dpi=200)
    plt.close(fig)


def fig_standoff():
    """Spatial stop target vs painted line, by STANDOFF (feasibility/STANDOFF_STOPS.csv)."""
    A = rd("feasibility/STANDOFF_STOPS.csv")
    R = [r for r in A if r["target_before_line_m"]]
    if not R:
        return
    S = sorted({float(r["standoff_m"]) for r in R})
    data = [[float(r["target_before_line_m"]) for r in R if float(r["standoff_m"]) == s] for s in S]
    none = [sum(r["spatial_target"] == "False" for r in A if float(r["standoff_m"]) == s) for s in S]
    fig, ax = plt.subplots(figsize=(6.0, 3.2))
    bp = ax.boxplot(data, positions=range(len(S)), widths=0.5, patch_artist=True, medianprops=dict(color="black"))
    for i, b in enumerate(bp["boxes"]):
        b.set_facecolor(OI["blue"] if S[i] == 6.0 else OI["sky"])
    ax.axhline(0, color=OI["verm"], ls="--", lw=1)
    ax.text(len(S) - 0.6, 0.15, "painted line", color=OI["verm"], fontsize=7, ha="right")
    ax.set_xticks(range(len(S)), [f"{s:g}" + ("*" if s == 6.0 else "") + f"\nn={len(d)}, none={k}"
                                  for s, d, k in zip(S, data, none)], fontsize=7)
    ax.set_xlabel("STANDOFF (m); * deployed; none = no spatial target")
    ax.set_ylabel("spatial target before line (m)")
    ax.set_title(f"STOP accepted past the boundary: {len(A) // len(S)} acceptances (open-loop replay)", fontsize=9)
    fig.tight_layout()
    fig.savefig(OUT / "fig_s4_standoff.png", dpi=200)
    plt.close(fig)


def fig_latency():
    """Onset-to-event chain, D4 replication STOP cells (replication/REP_LATENCY.csv from reaction_chain)."""
    R = [r for r in rd("replication/REP_LATENCY.csv") if r.get("expected")]
    if not R:
        return
    keys = [("onset_to_first_correct_capture_s", "first correct\ncapture"), ("onset_to_acceptance_s", "STOP\naccepted"),
            ("onset_to_effective_braking_s", "effective\nbraking"), ("onset_to_sustained_stop_s", "sustained\nstop")]
    arms = [a for a in ("S3", "C4", "D4", "N4") if any(r["run"].endswith(a) for r in R)]
    fig, ax = plt.subplots(figsize=(6.0, 2.8))
    w = 0.8 / len(arms)
    for i, a in enumerate(arms):
        for j, (k, _) in enumerate(keys):
            v = [fnum(r[k]) for r in R if r["run"].endswith(a) and fnum(r.get(k)) is not None]
            if v:
                ax.boxplot([v], positions=[j + (i - (len(arms) - 1) / 2) * w], widths=w * 0.8, patch_artist=True,
                           boxprops=dict(facecolor=ARM_C[a]), medianprops=dict(color="black"))
    ax.set_xticks(range(len(keys)), [k[1] for k in keys])
    ax.set_ylabel("time after gesture onset (s, simulated)")
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=ARM_C[a]) for a in arms], arms, frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "fig_s4_latency_chain.png", dpi=200)
    plt.close(fig)


def fig_trajectories(seed=301):
    """Speed and front-to-line distance vs time since gesture onset, gs_stop, one seed, every system and arm
    (strict_telemetry.json of e4/rep/<arm>; stopline_front_m > 0 = ego front before the painted line)."""
    import json
    systems = [("pid", "PID"), ("neat", "NEAT"), ("vlm", "Qwen2.5-VL")]
    fig, axs = plt.subplots(2, 3, figsize=(9.6, 4.6), sharex=True)
    drawn = set()
    for c, (sysn, lab) in enumerate(systems):
        for a in ("S3", "C4", "D4", "N4"):
            ep = ROOT / f"e4/rep/{a}/s4_observed_{sysn}_gs_stop_C_s{seed}"
            if not (ep / "strict_telemetry.json").exists():
                continue
            T = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
            on = next((x["sim_time"] for x in T if x.get("officer_active")), None)
            if on is None:
                continue
            t = [x["sim_time"] - on for x in T]
            axs[0, c].plot(t, [x["ego_speed_kmh"] for x in T], color=ARM_C[a], lw=1.6, label=a)
            d = [x.get("stopline_front_m") for x in T]
            axs[1, c].plot([ti for ti, di in zip(t, d) if di is not None], [di for di in d if di is not None],
                           color=ARM_C[a], lw=1.6)
            drawn.add(a)
        axs[0, c].set_title(f"{lab}, gs_stop, seed {seed}")
        axs[1, c].axhline(0, color="black", lw=0.8, ls="--")
        axs[1, c].set_xlabel("time since gesture onset (s, simulated)")
        for r in (0, 1):
            axs[r, c].axvline(0, color="#555555", lw=0.6, ls=":")
    axs[0, 0].set_ylabel("ego speed (km/h)")
    axs[1, 0].set_ylabel("front to painted line (m)")
    for ax in axs[1]:
        ax.set_ylim(-15, 40)
    axs[0, 2].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / f"fig_s4_trajectories_s{seed}.png", dpi=200)
    plt.close(fig)


if __name__ == "__main__":
    for fn in (fig_recall_by_band, fig_paired_line, fig_standoff, fig_latency, fig_trajectories):
        fn()
    print(sorted(p.name for p in OUT.glob("*.png")))
