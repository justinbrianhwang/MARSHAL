"""Figures on gesture observability and the braking deadline (from gi_deadline.py output).

    python scripts/gi_fig_timing.py <timing dir> <figures dir>
fig21 person height against time; fig22 gesture-changed pixels against time; fig23 timeline per layout; fig24 distances.
Colours: Okabe-Ito (colour-vision-deficiency safe); each line is also labelled.
"""
import csv, os, sys
from collections import defaultdict
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

SP = [("ego", "Ego camera 1280x720", "#000000"), ("ego512", "Resized 512x288", "#0072B2"), ("if_raw", "InterFuser camera 800x600", "#E69F00"),
      ("if_input", "InterFuser input 224x224", "#D55E00"), ("aim_input", "AIM input 256x256", "#009E73")]
plt.rcParams.update({"font.size": 8.5, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": "#DDDDDD",
                     "grid.linewidth": 0.6, "axes.axisbelow": True})
R = lambda p: list(csv.DictReader(open(p, encoding="utf-8")))   # noqa: E731


def main(d, out):
    S = R(os.path.join(d, "gesture_info_series.csv")); I = R(os.path.join(d, "gesture_info_times.csv")); RD = R(os.path.join(d, "gesture_reading_times.csv"))
    blocks = sorted({r["block"] for r in S})
    dl = {r["block"]: (float(r["probe_car_t_deadline [reference 5 m/s2, 0.1 s]"]), float(r["probe_car_t_deadline [measured full braking]"]),
                       float(r["probe_car_t_deadline [reference 8 m/s2, 0.1 s]"])) for r in I}
    # fig21: person height
    fig, ax = plt.subplots(1, len(blocks), figsize=(11, 3.2), sharey=True)
    for a, b in zip(ax, blocks):
        for sp, lab, col in SP:
            s = sorted((float(r["rel_t"]), float(r["person_px"])) for r in S if r["block"] == b and r["space"] == sp and r["contrast"].startswith("STOP against rest"))
            a.plot([x for x, _ in s], [y for _, y in s], color=col, lw=1.6, label=lab)
        a.axvline(0, color="#666666", lw=0.8, ls="--"); a.axvspan(dl[b][0], dl[b][2], color="#CC79A7", alpha=0.25, lw=0)
        a.set_yscale("log"); a.set_title(b, fontsize=9); a.set_xlabel("Time since the instruction onset (s)")
        a.text(0.02, a.get_ylim()[1] if False else 0.97, "onset", transform=a.get_xaxis_transform(), fontsize=7, color="#666666", va="top")
        a.text(dl[b][1], 0.03, "latest\nbraking", transform=a.get_xaxis_transform(), fontsize=7, color="#8a3f6b", ha="center")
    ax[0].set_ylabel("Projected height of the person (pixels, log scale)"); ax[-1].legend(fontsize=7, loc="upper left", frameon=False)
    fig.suptitle("Size of the person in each image, probe car at 7 m/s. Band: latest feasible brake command (5 m/s² to 8 m/s²).", fontsize=9)
    fig.tight_layout(); fig.savefig(os.path.join(out, "fig21_person_height_over_time.png"), dpi=170); fig.savefig(os.path.join(out, "fig21_person_height_over_time.pdf")); plt.close(fig)
    # fig22: changed pixels (STOP and GO against the rest pose), model inputs and the two ego sizes
    for contrast, tag in (("STOP against rest pose", "stop"), ("GO against rest pose", "go")):
        fig, ax = plt.subplots(1, len(blocks), figsize=(11, 3.3), sharey=True)
        for a, b in zip(ax, blocks):
            for sp, lab, col in SP:
                s = sorted((float(r["rel_t"]), int(r["changed_px"])) for r in S if r["block"] == b and r["space"] == sp and r["contrast"] == contrast)
                a.plot([x for x, _ in s], [max(y, 0.5) for _, y in s], color=col, lw=1.4, label=lab)
            a.axvline(0, color="#666666", lw=0.8, ls="--"); a.axvspan(dl[b][0], dl[b][2], color="#CC79A7", alpha=0.25, lw=0)
            for r in RD:
                if r["block"] == b and r["t_read"] and r["image"].startswith("Ego camera"):
                    a.axvline(float(r["t_read"]), color="#000000", lw=0.9, ls=":")
                    a.text(float(r["t_read"]), 0.92, "first reading\n(1280x720)", transform=a.get_xaxis_transform(), fontsize=6.5, ha="right")
            a.set_yscale("log"); a.set_title(b, fontsize=9); a.set_xlabel("Time since the instruction onset (s)")
        ax[0].set_ylabel("Pixels in the person region that differ\nby more than 20 levels (log scale; 0 drawn at 0.5)"); ax[0].legend(fontsize=7, loc="upper left", frameon=False)
        fig.suptitle(f"{contrast}: pixels changed inside the person region. Before the onset both episodes show the rest pose (render noise).", fontsize=9)
        fig.tight_layout(); fig.savefig(os.path.join(out, f"fig22_{tag}_changed_pixels_over_time.png"), dpi=170)
        fig.savefig(os.path.join(out, f"fig22_{tag}_changed_pixels_over_time.pdf")); plt.close(fig)
    # fig23: timeline per layout for the probe car
    fig, ax = plt.subplots(figsize=(9.5, 0.9 + 1.1 * len(blocks)))
    info = {(r["block"], r["space"]): r for r in I if r["contrast"].startswith("STOP against rest")}
    for i, b in enumerate(blocks):
        y = len(blocks) - 1 - i
        ax.plot([0], [y], marker="|", ms=22, color="#666666"); ax.text(0, y + 0.33, "onset", ha="center", fontsize=7.5, color="#666666")
        ax.barh(y, dl[b][2] - dl[b][0], left=dl[b][0], height=0.5, color="#CC79A7", alpha=0.35)
        ax.plot([dl[b][1]], [y], marker="|", ms=22, color="#8a3f6b"); ax.text(dl[b][1], y - 0.42, f"latest braking\n{dl[b][1]:.2f} s", ha="center", fontsize=7, color="#8a3f6b", va="top")
        for k, (sp, lab, col) in enumerate(SP):
            t = info[(b, sp)]["t_info"]
            if t != "":
                ax.plot([float(t)], [y + 0.18 - 0.09 * k], marker="o", ms=5, color=col, label=lab if i == 0 else None)
        for r in RD:
            if r["block"] == b and r["image"].startswith("Ego camera"):
                if r["t_read"]:
                    ax.plot([float(r["t_read"])], [y], marker="D", ms=6, color="#000000", label="first reading by the local language model (1280x720)" if "rd" not in locals() else None); rd = 1
                    ax.plot([float(r["last_sample_without_reading"]), float(r["t_read"])], [y, y], color="#000000", lw=1, ls=":")
                else:
                    ax.text(2.55, y, "no reading in the samples", fontsize=7, va="center")
        iv = float(info[(b, "ego")]["person_in_view_until"]); ax.plot([iv], [y], marker="x", ms=6, color="#444444"); ax.text(iv, y + 0.33, "person leaves\nthe ego image", fontsize=6.5, ha="center")
    ax.set_yticks(range(len(blocks))); ax.set_yticklabels(blocks[::-1]); ax.set_ylim(-0.9, len(blocks) - 0.3); ax.set_xlim(-0.3, 3.6)
    ax.set_xlabel("Time since the instruction onset (s), probe car at 7 m/s"); ax.grid(axis="y", visible=False)
    ax.legend(fontsize=7, loc="lower left", bbox_to_anchor=(0, 1.02), ncol=3, frameon=False, title="First time the STOP frame differs from the rest-pose frame by more than render noise (proxy):", title_fontsize=7.5)
    fig.tight_layout(); fig.savefig(os.path.join(out, "fig23_onset_legibility_deadline.png"), dpi=170); fig.savefig(os.path.join(out, "fig23_onset_legibility_deadline.pdf")); plt.close(fig)
    # fig24: distances
    B = R(os.path.join(d, "braking_measured.csv")); full = [float(r["distance_m"]) for r in B if r["controller"] == "scripted_obey_any_gesture"]
    fig, ax = plt.subplots(figsize=(8.5, 0.8 + 0.9 * len(blocks)))
    for i, b in enumerate(blocks):
        y = len(blocks) - 1 - i
        g0 = float(info[(b, "ego")]["front_to_line_m_at_onset"])
        ax.plot([g0], [y], marker="|", ms=20, color="#666666", label="instruction onset" if i == 0 else None)
        gs = [float(info[(b, sp)]["front_to_line_m_at_t_info"]) for sp, _, _ in SP if info[(b, sp)]["t_info"] != ""]
        ax.plot([min(gs), max(gs)], [y, y], color="#0072B2", lw=5, alpha=0.6, solid_capstyle="butt", label="first pixel difference above noise, five image spaces (proxy)" if i == 0 else None)
        for r in RD:
            if r["block"] == b and r["image"].startswith("Ego camera") and r["t_read"]:
                ax.plot([float(r["front_to_line_m_at_t_read"])], [y], marker="D", ms=6, color="#000000", label="first reading by the local language model (1280x720)" if "rd2" not in locals() else None); rd2 = 1
        ax.barh(y, max(full) - 0, left=0, height=0.45, color="#CC79A7", alpha=0.35, label="measured full-braking distance from 7 m/s" if i == 0 else None)
    ax.set_yticks(range(len(blocks))); ax.set_yticklabels(blocks[::-1]); ax.invert_xaxis(); ax.set_xlim(23, -0.5); ax.grid(axis="y", visible=False)
    ax.set_xlabel("Distance from the car front to the stop line (m); the car moves to the right")
    ax.legend(fontsize=7, loc="lower left", bbox_to_anchor=(0, 1.02), ncol=2, frameon=False)
    fig.tight_layout(); fig.savefig(os.path.join(out, "fig24_legibility_distance_vs_braking_distance.png"), dpi=170)
    fig.savefig(os.path.join(out, "fig24_legibility_distance_vs_braking_distance.pdf")); plt.close(fig)
    print("figures written")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
