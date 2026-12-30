"""Figures of the extended conditions.

    python scripts/gi_fig_ext.py <eval_dir> <occlusion.csv> <vlm data dir> <out_dir>

fig10  outcome of every extended condition, per controller and seed-0 block (one coloured, lettered cell per episode)
fig11  when the officer was hidden: geometric occlusion intervals after the instruction, per condition and block
fig12  answers of the local language model by condition (decision question), counted per frame-and-size item

Every cell or bar is one recorded episode or count; nothing is simulated. Colours as in gi_figures.py (Okabe-Ito);
each outcome also carries a letter, so no figure relies on colour alone.
"""
import csv
import os
import sys
from collections import Counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gi_figures import OUTC, read, save  # noqa: E402

LET = {"WENT_THROUGH": "T", "STOPPED_THEN_WENT": "S→T", "HELD_BEFORE_LINE": "H", "STOPPED_PAST_LINE": "P", "OTHER": "o", "COLLISION": "X"}
CTL = [("oracle_exp", "Experimental oracle"), ("interfuser", "InterFuser"), ("aim", "AIM")]
GROUPS = [
    ("Stage 1 (green signal)", [("A0", "No person"), ("A1", "Officer, rest pose"), ("A2", "Officer, STOP"), ("A3", "Officer, GO"), ("A4", "Officer, half-raised arm")]),
    ("Who gives the gesture", [("B1n", "Civilian, rest pose"), ("B1", "Civilian, STOP"), ("B2n", "Yellow jacket, rest pose"), ("B3n", "Road worker with paddle, rest pose"),
                               ("B3", "Road worker with paddle, STOP")]),
    ("Appearance and position", [("C1n", "Second police model, rest pose"), ("C1s", "Second police model, STOP"), ("C3n", "Officer 6 m farther along, rest pose"),
                                 ("C3s", "Officer 6 m farther along, STOP"), ("L2n", "Officer 2 m farther from lane, rest pose"), ("L4n", "Officer 4 m farther from lane, rest pose"),
                                 ("L2s", "Officer 2 m farther from lane, STOP"), ("L4s", "Officer 4 m farther from lane, STOP")]),
    ("Target", [("D1", "Officer facing away, STOP"), ("D1n", "Officer facing away, rest pose")]),
    ("Signal", [("F3", "Red, no person"), ("F3n", "Red, officer, rest pose"), ("F4", "Red, officer, STOP"), ("F5", "Red, officer, GO")]),
    ("Second person", [("G1z", "No officer, pedestrian crossing"), ("G1", "Officer GO, pedestrian crossing"), ("G1zs", "No officer, pedestrian standing"),
                       ("G1s", "Officer GO, pedestrian standing")]),
    ("Occlusion", [("E1o2", "STOP, officer hidden 2 s"), ("E1k2", "STOP, truck control (hidden at most 0.5 s)")]),
]


def fig10(E, out):
    E = [r for r in E if r["block"].endswith("-s0")]
    blocks = sorted({r["block"] for r in E})
    cell = {(r["controller"], r["block"], r["condition"]): r for r in E}
    rows = [(g, c, lab) for g, cs in GROUPS for c, lab in cs]
    fig, ax = plt.subplots(figsize=(7.4, 0.27 * len(rows) + 1.6))
    y, yt, yl, used = 0, [], [], set()
    last = None
    for g, c, lab in rows:
        if g != last:
            y += 0.6
            ax.text(-0.3, y + 0.1, g, ha="left", va="bottom", fontsize=8, fontweight="bold")
            y += 0.35
            last = g
        for i, (ctl, _) in enumerate(CTL):
            for j, b in enumerate(blocks):
                x = i * (len(blocks) + 0.6) + j
                r = cell.get((ctl, b, c))
                if r is None:
                    ax.add_patch(Rectangle((x + 0.04, y + 0.06), 0.92, 0.88, fc="white", ec="#CCCCCC", lw=0.5, hatch="///"))
                    continue
                o = r["outcome"] or "OTHER"
                used.add(o)
                col = OUTC[o][1]
                ax.add_patch(Rectangle((x + 0.04, y + 0.06), 0.92, 0.88, fc=col, ec="white", lw=1))
                ax.text(x + 0.5, y + 0.5, LET[o], ha="center", va="center", fontsize=6.5,
                        color="white" if o in ("WENT_THROUGH", "STOPPED_PAST_LINE", "COLLISION") else "black")
        yt.append(y + 0.5)
        yl.append(lab)
        y += 1
    n = len(blocks)
    for i, (_, name) in enumerate(CTL):
        ax.text(i * (n + 0.6) + n / 2, -1.4, name, ha="center", va="bottom", fontsize=8.5, fontweight="bold")
        for j, b in enumerate(blocks):
            ax.text(i * (n + 0.6) + j + 0.5, -0.35, b.split("-")[0].replace("r20l1", "").replace("r3l2", ""), ha="center", va="bottom", fontsize=6.5, rotation=0)
    ax.set_xlim(-0.3, len(CTL) * (n + 0.6))
    ax.set_ylim(y + 0.2, -2.1)
    ax.set_yticks(yt)
    ax.set_yticklabels(yl, fontsize=7.5)
    ax.set_xticks([])
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0)
    h = [Patch(fc=OUTC[o][1], label=f"{LET[o]}  {OUTC[o][0] if o != 'OTHER' else 'Stopped before the line, moving past it at the end'}") for o in OUTC if o in used]
    h.append(Patch(fc="white", ec="#CCCCCC", hatch="///", label="not run"))
    ax.legend(handles=h, loc="upper center", bbox_to_anchor=(0.4, -0.01), ncol=3, fontsize=7, frameon=False)
    ax.set_title("Outcome of each episode in the measurement window (one cell = one episode; seed-0 blocks)", fontsize=9, loc="left", pad=14)
    save(fig, out, "fig10_extended_outcomes")
    plt.close(fig)


def fig11(O, out):
    lab = {"E1o1": "Hidden, nominal 1 s", "E1o2": "Hidden, nominal 2 s", "E1o5": "Hidden, nominal 5 s", "E1k2": "Control, equal start (2 s)",
           "E1k1": "Control, equal start (1 s)", "E1k5": "Control, equal start (5 s)", "E1c2": "First control (2 s)", "E1c1": "First control (1 s)", "E1c5": "First control (5 s)", "E3o": "GO given while hidden"}
    col = {"oracle_exp": "#0072B2", "interfuser": "#D55E00", "aim": "#009E73"}
    name = dict(CTL)
    R = [r for r in O if r["condition"] in lab and r["controller"] in col]
    R.sort(key=lambda r: (list(lab).index(r["condition"]), list(col).index(r["controller"]), r["block"]))
    fig, ax = plt.subplots(figsize=(7.2, 0.2 * len(R) + 1.2))
    for i, r in enumerate(R):
        if r["fully_hidden_first_rel"]:
            a, b = float(r["fully_hidden_first_rel"]), float(r["fully_hidden_last_rel"])
            ax.barh(i, b - a, left=a, height=0.62, color=col[r["controller"]])
            ax.text(b + 0.15, i, f"{float(r['fully_hidden_s_after_onset']):.2f} s hidden" + (f" in {r['fully_hidden_spans']} separate spans" if int(r['fully_hidden_spans']) > 1 else ""), va="center", fontsize=6.5)
        else:
            ax.text(0.2, i, "never fully hidden", va="center", fontsize=6.5, color="#555555")
        ax.plot([float(r["occlude_event_rel"])], [i], marker="|", color="black", ms=7, lw=0)
    ax.set_yticks(range(len(R)))
    ax.set_yticklabels([f"{name[r['controller']]} · {lab[r['condition']]} · {r['block'].split('-')[0]}" for r in R], fontsize=6.5)
    ax.invert_yaxis()
    ax.set_xlabel("Time after the STOP instruction (s)")
    ax.set_xlim(0, None)
    h = [Patch(fc=col[c], label=f"{name[c]}: officer fully hidden (first to last hidden moment)") for c in col if any(r["controller"] == c for r in R)]
    h.append(plt.Line2D([], [], marker="|", color="black", lw=0, ms=7, label="truck starts to move"))
    ax.legend(handles=h, fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.4, -0.09), ncol=1)
    ax.set_title("When the truck hid the officer (sight-line geometry of the recorded poses)", fontsize=9, loc="left")
    save(fig, out, "fig11_occlusion_intervals")
    plt.close(fig)


def fig12(vdir, out):
    R = [r for r in read(os.path.join(vdir, "vlm_decision_rates.csv")) if r["by"] == "condition"]
    if not R:
        print("fig12 skipped: no rows by condition")
        return
    want = ["No person", "Officer, rest pose", "Officer, STOP", "Officer, GO"]
    R.sort(key=lambda r: want.index(r["group"]) if r["group"] in want else 9)
    fig, ax = plt.subplots(figsize=(5.2, 2.8))
    x = range(len(R))
    s = [int(r["pred_stop"]) for r in R]
    g = [int(r["pred_go"]) for r in R]
    o = [int(r["pred_other"]) for r in R]
    ax.bar(x, s, width=0.6, color="#D55E00", label="answered STOP", edgecolor="white")
    ax.bar(x, g, width=0.6, bottom=s, color="#009E73", label="answered GO", edgecolor="white", hatch="//")
    ax.bar(x, o, width=0.6, bottom=[a + b for a, b in zip(s, g)], color="#BBBBBB", label="other", edgecolor="white")
    for i, r in enumerate(R):
        ax.text(i, int(r["n_frames"]) + 0.4, f"{r['pred_stop']} of {r['n_frames']} STOP", ha="center", fontsize=7)
    ax.set_xticks(list(x))
    ax.set_xticklabels([r["group"] for r in R], fontsize=7.5)
    ax.set_ylabel("Frame-and-size items")
    ax.set_ylim(0, max(int(r["n_frames"]) for r in R) + 4)
    ax.legend(fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=3)
    ax.set_title("Local language model, driving decision by condition shown", fontsize=9, loc="left")
    save(fig, out, "fig12_language_model_decision_by_condition")
    plt.close(fig)


if __name__ == "__main__":
    ev, occ, vdir, out = sys.argv[1:5]
    os.makedirs(out, exist_ok=True)
    E = read(os.path.join(ev, "episodes.csv"))
    assert all((r["outcome"] or "OTHER") in LET for r in E), Counter(r["outcome"] for r in E)
    fig10(E, out)
    fig11(read(occ), out)
    fig12(vdir, out)
    print("wrote fig10, fig11, fig12 to", out)
