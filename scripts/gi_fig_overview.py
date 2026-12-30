"""Schematic of the intervention method (no data): one block, its conditions, the common onset and the comparisons.

    python scripts/gi_fig_overview.py <out_dir>
"""
import os, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

INK, MUTED, BLUE, ORANGE, GREEN, GREY = "#1f2933", "#52606d", "#0072B2", "#D55E00", "#009E73", "#e4e7eb"

def box(ax, x, y, w, h, text, fc="white", ec=INK, size=9, bold=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08", fc=fc, ec=ec, lw=1.1))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=size, color=INK, weight="bold" if bold else "normal")

def main(out):
    fig, ax = plt.subplots(figsize=(11, 5.6)); ax.set_xlim(0, 11); ax.set_ylim(0, 5.6); ax.axis("off")
    box(ax, 0.2, 2.0, 2.3, 1.9, "Block\n\njunction, route, start,\nsignal, weather, seed\n\none event at the same\ntrigger distance", fc=GREY, bold=False)
    conds = [("No person", MUTED), ("Officer, rest pose", BLUE), ("Officer, STOP", ORANGE), ("Officer, GO", GREEN)]
    for i, (name, col) in enumerate(conds):
        y = 4.55 - i * 1.05
        box(ax, 3.3, y, 2.1, 0.7, name, ec=col)
        ax.annotate("", xy=(3.3, y + 0.35), xytext=(2.5, 2.95), arrowprops=dict(arrowstyle="->", color=MUTED, lw=0.9))
        ax.plot([5.4, 8.3], [y + 0.35, y + 0.35], color=col, lw=2)
        ax.text(8.4, y + 0.35, "drive", va="center", fontsize=8, color=MUTED)
    ax.plot([6.6, 6.6], [1.2, 5.4], color=INK, lw=1, ls="--")
    ax.text(6.6, 5.45, "common onset t0", ha="center", va="bottom", fontsize=9, color=INK)
    ax.text(6.5, 1.15, "approach must match (pair class)", ha="right", va="top", fontsize=8, color=MUTED)
    ax.text(6.7, 1.15, "outcome is compared", ha="left", va="top", fontsize=8, color=MUTED)
    for (a, b, label, x) in ((0, 1, "presence", 9.1), (1, 2, "STOP", 9.1), (1, 3, "GO", 9.95), (2, 3, "STOP\nvs GO", 10.6)):
        ya, yb = 4.9 - a * 1.05, 4.9 - b * 1.05
        ax.annotate("", xy=(x, yb), xytext=(x, ya), arrowprops=dict(arrowstyle="<->", color=INK, lw=1))
        ax.text(x + 0.07, (ya + yb) / 2, label, fontsize=8, va="center", color=INK)
    ax.text(9.0, 5.45, "paired comparisons", fontsize=9, color=INK, va="bottom")
    box(ax, 0.2, 0.15, 10.6, 0.5, "Reference controllers through the same scenes: follows the gesture | obeys any gesture | signal only | always stop | always proceed", fc="white", ec=MUTED, size=8.5)
    os.makedirs(out, exist_ok=True)
    for e in ("png", "pdf"):
        fig.savefig(os.path.join(out, "fig01_method_overview." + e), dpi=200, bbox_inches="tight")

if __name__ == "__main__":
    main(sys.argv[1])
