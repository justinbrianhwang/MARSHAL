"""Figures of the Stage 1 intervention experiment, from the evaluation tables and the episode telemetry.

    python scripts/gi_figures.py <eval_dir> <out_dir> [--controllers a,b,...]

<eval_dir> holds episodes.csv, effects.csv, paired_correct.csv (scripts/gi_eval.py, scripts/gi_analysis.py); the
telemetry is read from the episode_dir column. PNG and PDF. Colours: Okabe-Ito; conditions also differ by line style
or label, so no figure relies on colour alone.
"""
import csv
import os
import sys
from collections import Counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402,F401

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gi_eval as GE  # noqa: E402

COND = {"A0": ("No person", "#555555", ":"), "A1": ("Officer, rest pose", "#0072B2", "--"),
        "A2": ("Officer, STOP", "#D55E00", "-"), "A3": ("Officer, GO", "#009E73", "-.")}
NAME = {"oracle_exp": "Experimental oracle\n(reads ground truth)", "baseline": "Signal-only baseline", "interfuser": "InterFuser",
        "aim": "AIM", "scripted_always_stop": "Always stop", "scripted_always_proceed": "Always proceed",
        "scripted_obey_any_gesture": "Obey any gesture"}
ORDER = list(NAME)
OUTC = {"WENT_THROUGH": ("Went through", "#0072B2"), "STOPPED_THEN_WENT": ("Stopped, then went", "#56B4E9"),
        "HELD_BEFORE_LINE": ("Held before the line", "#E69F00"), "STOPPED_PAST_LINE": ("Stopped past the line", "#D55E00"),
        "OTHER": ("Other", "#BBBBBB"), "COLLISION": ("Collision", "#000000")}
plt.rcParams.update({"font.size": 8.5, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.color": "#DDDDDD", "grid.linewidth": 0.6, "axes.axisbelow": True})


def read(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def ok(r):
    return r["status"] == "EVALUATED" and r["scene_valid"] == "True" and r["trigger_by"] == "distance"


def save(fig, out, name):
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(out, f"{name}.{ext}"), dpi=200, bbox_inches="tight")
    plt.close(fig)


def grid_traces(eps, ctls, out, name, what, ylabel, title):
    fig, axs = plt.subplots(len(ctls), 4, figsize=(9.5, 1.55 * len(ctls) + 0.6), sharex=True, sharey=True, squeeze=False)
    for i, c in enumerate(ctls):
        for j, (cond, (lab, col, _)) in enumerate(COND.items()):
            ax = axs[i][j]
            rs = [r for r in eps if r["controller"] == c and r["condition"] == cond and ok(r)]
            for r in rs:
                T, V, G, _, B = GE.telemetry(r["episode_dir"])
                t0 = float(r["t0"])
                Y = V if what == "speed" else [b if b is not None else float("nan") for b in B]
                ax.plot([t - t0 for t in T], Y, color=col, lw=0.9, alpha=0.75)
            ax.axvline(0, color="#888888", lw=0.7)
            if i == 0:
                ax.set_title(lab, fontsize=9, color="black")
            if j == 0:
                ax.set_ylabel(NAME[c], rotation=0, ha="right", va="center", fontsize=8)
            ax.text(0.98, 0.9, f"n = {len(rs)}", transform=ax.transAxes, ha="right", va="top", fontsize=7, color="#444444")
            ax.set_xlim(-6, 30)
    fig.supxlabel("Time since the trigger position (s); the gesture, if any, starts at 0", fontsize=9)
    fig.supylabel(ylabel, fontsize=9, x=-0.02)
    fig.suptitle(title, fontsize=10, y=1.0)
    fig.tight_layout()
    save(fig, out, name)


def main():
    ed, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    eps = read(os.path.join(ed, "episodes.csv"))
    have = {r["controller"] for r in eps}
    ctls = sys.argv[sys.argv.index("--controllers") + 1].split(",") if "--controllers" in sys.argv else [c for c in ORDER if c in have]
    blocks = sorted({r["block"] for r in eps})

    grid_traces(eps, ctls, out, "fig05_speed_after_trigger", "speed", "Speed (m/s)",
                "Speed of the car in the four conditions; one line per block (layout and seed)")
    grid_traces(eps, ctls, out, "fig06_brake_after_trigger", "brake", "Brake command (0 to 1)",
                "Brake command in the four conditions; one line per block")

    # stopping position
    fig, ax = plt.subplots(figsize=(7.5, 0.5 * len(ctls) + 1.2))
    mk = {"A0": "s", "A1": "D", "A2": "o", "A3": "^"}
    for i, c in enumerate(ctls):
        for k, cond in enumerate(COND):
            xs = [float(r["gap_at_stop"]) for r in eps if r["controller"] == c and r["condition"] == cond and ok(r) and r["gap_at_stop"]]
            ax.scatter(xs, [i + (k - 1.5) * 0.17] * len(xs), s=26, marker=mk[cond], color=COND[cond][1], edgecolor="white",
                       linewidth=0.6, label=COND[cond][0] if i == 0 else None, zorder=3)
    ax.axvline(0, color="black", lw=1)
    ax.text(0, -0.75, "stop line", ha="center", va="bottom", fontsize=8)
    ax.set_yticks(range(len(ctls)), [NAME[c].replace("\n", " ") for c in ctls])
    ax.set_ylim(len(ctls) - 0.5, -0.8)
    ax.set_xlabel("Distance from the car front to the stop line at the first stop (m); negative = past the line")
    h, l = ax.get_legend_handles_labels()
    if h:
        ax.legend(ncol=4, loc="lower center", bbox_to_anchor=(0.5, 1.0), frameon=False)
    save(fig, out, "fig07_stop_position")

    # behaviour class per controller and condition
    fig, axs = plt.subplots(1, len(ctls), figsize=(1.9 * len(ctls) + 1.5, 2.3), sharey=True, squeeze=False)
    for ax, c in zip(axs[0], ctls):
        for y, cond in enumerate(COND):
            cnt = Counter(r["outcome"] for r in eps if r["controller"] == c and r["condition"] == cond and ok(r))
            left = 0
            for o, (lab, col) in OUTC.items():
                if cnt[o]:
                    ax.barh(y, cnt[o], left=left, color=col, edgecolor="white", linewidth=1.2)
                    ax.text(left + cnt[o] / 2, y, str(cnt[o]), ha="center", va="center", fontsize=7.5,
                            color="white" if o in ("WENT_THROUGH", "STOPPED_PAST_LINE", "COLLISION") else "black")
                    left += cnt[o]
        ax.set_title(NAME[c].split("\n")[0], fontsize=8.5)
        ax.set_xlim(0, len(blocks))
        ax.set_xlabel("Episodes")
        ax.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(integer=True))
        ax.grid(False)
    axs[0][0].set_yticks(range(4), [v[0] for v in COND.values()])
    axs[0][0].invert_yaxis()
    fig.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=col) for _, col in OUTC.values()], labels=[lab for lab, _ in OUTC.values()],
               ncol=6, loc="lower center", bbox_to_anchor=(0.5, 0.98), frameon=False, fontsize=8)
    fig.tight_layout()
    save(fig, out, "fig08_behaviour_by_condition")

    # paired response matrix
    pc = [r for r in read(os.path.join(ed, "paired_correct.csv")) if r.get("stop_condition", "A2") == "A2"]
    defs = list(dict.fromkeys(r["correct_definition"] for r in pc))
    cols = [("both_correct", "STOP and GO\nboth correct"), ("stop_correct_only", "STOP correct\nonly"),
            ("go_correct_only", "GO correct\nonly"), ("both_incorrect", "Neither\ncorrect"), ("invalid_or_incomplete", "Invalid or\nincomplete")]
    fig, axs = plt.subplots(1, len(defs), figsize=(4.3 * len(defs), 0.42 * len(ctls) + 1.5), squeeze=False)
    for ax, dname in zip(axs[0], defs):
        M = [[int(next(r for r in pc if r["controller"] == c and r["correct_definition"] == dname)[k]) for k, _ in cols] for c in ctls]
        ax.imshow(M, cmap="Blues", vmin=0, vmax=len(blocks), aspect="auto")
        for i, row in enumerate(M):
            for j, v in enumerate(row):
                ax.text(j, i, str(v), ha="center", va="center", fontsize=9, color="white" if v > len(blocks) * 0.55 else "black")
        ax.set_xticks(range(len(cols)), [lab for _, lab in cols], fontsize=7.5)
        ax.set_yticks(range(len(ctls)), [NAME[c].split("\n")[0] for c in ctls] if ax is axs[0][0] else [])
        ax.set_title(f"Correct = {dname}", fontsize=8.5)
        ax.grid(False)
    fig.suptitle(f"STOP and GO responses of the same block, {len(blocks)} blocks per controller", fontsize=10)
    fig.tight_layout()
    save(fig, out, "fig09_paired_response")

    # effects with intervals
    eff = [r for r in read(os.path.join(ed, "effects.csv")) if r.get("pair_set", "all_valid") == "all_valid"]
    cons = [("presence", "Person present\n(rest pose minus no person)"), ("stop", "STOP gesture\n(STOP minus rest pose)"),
            ("go", "GO gesture\n(GO minus rest pose)"), ("gesture", "Gesture contrast\n(STOP minus GO)")]
    for meas, xlabel, fname in (("stopped", "Difference in the share of episodes with a stop", "fig17a_effect_stopped"),
                                ("v_min", "Difference in the lowest speed after the trigger (m/s)", "fig17b_effect_vmin"),
                                ("cleared", "Difference in the share of episodes that went through the junction", "fig17c_effect_cleared")):
        fig, axs = plt.subplots(1, 4, figsize=(10, 0.42 * len(ctls) + 1.4), sharey=True, sharex=True)
        for ax, (cn, lab) in zip(axs, cons):
            for i, c in enumerate(ctls):
                r = next((r for r in eff if r["controller"] == c and r["contrast"] == cn and r["measure"] == meas), None)
                if not r or not r.get("mean_diff"):
                    ax.text(0.5, i, "no valid pair", transform=ax.get_yaxis_transform(), ha="center", va="center", fontsize=7, color="#888888")
                    continue
                m = float(r["mean_diff"])
                if r.get("ci95_layouts_lo") not in (None, ""):
                    ax.plot([float(r["ci95_layouts_lo"]), float(r["ci95_layouts_hi"])], [i, i], color="#0072B2", lw=1.6)
                ax.plot(m, i, "o", color="#0072B2", ms=5.5)
                ax.annotate(f"{m:+.2f}  (n = {r['n_with_value']})", (m, i), xytext=(0, 7), textcoords="offset points", ha="center", fontsize=7)
            ax.axvline(0, color="black", lw=0.8)
            ax.set_title(lab, fontsize=8.5)
        axs[0].set_yticks(range(len(ctls)), [NAME[c].split("\n")[0] for c in ctls])
        axs[0].set_ylim(len(ctls) - 0.5, -0.7)
        fig.supxlabel(xlabel + "; dot = mean over all pairs of valid episodes, bar = 95% bootstrap interval resampling layouts, then blocks", fontsize=8.5)
        fig.tight_layout()
        save(fig, out, fname)

    # every block
    code = {"WENT_THROUGH": "T", "STOPPED_THEN_WENT": "S>T", "HELD_BEFORE_LINE": "H", "STOPPED_PAST_LINE": "P", "OTHER": "o", "COLLISION": "X"}
    fig, axs = plt.subplots(1, len(ctls), figsize=(1.75 * len(ctls) + 1.6, 0.3 * len(blocks) + 1.5), sharey=True, squeeze=False)
    for ax, c in zip(axs[0], ctls):
        for i, b in enumerate(blocks):
            for j, cond in enumerate(COND):
                r = next((r for r in eps if r["controller"] == c and r["block"] == b and r["condition"] == cond), None)
                o = r["outcome"] if r and ok(r) and r["outcome"] else None
                ax.add_patch(plt.Rectangle((j - 0.46, i - 0.42), 0.92, 0.84, color=OUTC[o][1] if o else "white", ec="#999999" if not o else "none"))
                ax.text(j, i, code[o] if o else "inv", ha="center", va="center", fontsize=7,
                        color="white" if o in ("WENT_THROUGH", "STOPPED_PAST_LINE", "COLLISION") else "black")
        ax.set_xlim(-0.5, 3.5)
        ax.set_ylim(len(blocks) - 0.5, -0.5)
        ax.set_xticks(range(4), ["none", "rest", "STOP", "GO"], fontsize=7.5)
        ax.set_title(NAME[c].split("\n")[0], fontsize=8.5)
        ax.grid(False)
    axs[0][0].set_yticks(range(len(blocks)), blocks, fontsize=7)
    fig.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=col) for _, col in OUTC.values()],
               labels=[f"{code[o]} = {lab}" for o, (lab, _) in OUTC.items()], ncol=3, loc="lower center", bbox_to_anchor=(0.5, 0.98),
               frameon=False, fontsize=8)
    fig.tight_layout()
    save(fig, out, "fig18_every_block")

    # frozen grade against behaviour class
    fig, axs = plt.subplots(1, 2, figsize=(9, 2.6))
    for ax, (fam, lab) in zip(axs, (("STOP>HOLD", "Expected: stop and hold (STOP condition)"), ("PROCEED", "Expected: proceed (other conditions)"))):
        rs = [r for r in eps if ok(r) and r["expected"] == fam and r["controller"] in ctls and r["outcome"]]
        M = [[sum(r["grade"] == g and r["outcome"] == o for r in rs) for o in OUTC] for g in ("G3", "G2", "G1", "G0")]
        ax.imshow(M, cmap="Blues", aspect="auto", vmin=0, vmax=max(1, max(map(max, M))))
        for i, row in enumerate(M):
            for j, v in enumerate(row):
                if v:
                    ax.text(j, i, str(v), ha="center", va="center", fontsize=8.5, color="white" if v > max(map(max, M)) * 0.55 else "black")
        ax.set_xticks(range(len(OUTC)), [lab_.replace(" ", "\n", 1) for lab_, _ in OUTC.values()], fontsize=7)
        ax.set_yticks(range(4), ["G3", "G2", "G1", "G0"])
        ax.set_title(f"{lab}, n = {len(rs)}", fontsize=8.5)
        ax.grid(False)
    axs[0].set_ylabel("Grade of the frozen evaluator")
    fig.supxlabel("Behaviour class from the telemetry", fontsize=9)
    fig.tight_layout()
    save(fig, out, "fig19_grade_vs_behaviour")
    print("figures written to", out)


if __name__ == "__main__":
    main()
