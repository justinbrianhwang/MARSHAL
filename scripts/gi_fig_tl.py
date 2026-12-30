"""Figure 25: the governing signal head in the four states, cropped from recorded frames (no drawing over the lamps).

    python scripts/gi_fig_tl.py <tlprobe dir> <tlprobe_town01 dir> <0.9.16 frame.png> <out.png>
"""
import csv, sys
from PIL import Image
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

def region(d, station, dist):
    b = [r for r in csv.DictReader(open(f"{d}/tl_boxes.csv")) if r["camera"] == "ego" and r["stage"] == "raw" and r["station"] == station and float(r["dist"]) == dist]
    u0 = min(float(r["u0"]) for r in b); u1 = max(float(r["u0"]) + float(r["width_px"]) for r in b)
    v0 = min(float(r["v0"]) for r in b); v1 = max(float(r["v0"]) + float(r["height_px"]) for r in b)
    cx, cy = (u0 + u1) / 2, (v0 + v1) / 2; w = max(96, (u1 - u0) + 40); h = w * 0.5
    return (int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)), float(b[0]["depth_m"]), float(b[0]["height_px"])

def main(d3, d1, old, out):
    rows = [(d3, "tl2031_r20_l-1", 3.0, "Town03, station tl2031, this build"), (d3, "tl2017_r3_l-2", 3.0, "Town03, station tl2017, this build"),
            (d3, "signal_off", 3.0, "Town03, station signal_off, this build"), (d1, "town01_greenstop", 0.0, "Town01, this build")]
    fig, ax = plt.subplots(len(rows) + 1, 4, figsize=(11, 2.0 * (len(rows) + 1)))
    for i, (d, st, dist, lab) in enumerate(rows):
        box, depth, hpx = region(d, st, dist)
        for j, s in enumerate(("Green", "Red", "Yellow", "Off")):
            tag = f"d{int(dist):02d}"
            ax[i][j].imshow(Image.open(f"{d}/frames/{st}_{tag}_{s}_ego.png").convert("RGB").crop(box), interpolation="nearest")
            ax[i][j].set_xticks([]); ax[i][j].set_yticks([])
            ax[i][j].set_xlabel(f"state set to {s}", fontsize=8)
        ax[i][0].text(0, 1.04, f"{lab}: lamp {depth:.0f} m away, {hpx:.0f} px tall", transform=ax[i][0].transAxes, fontsize=8.5, va="bottom")
    box, _, _ = region(d1, "town01_greenstop", 0.0)
    ax[-1][0].imshow(Image.open(old).convert("RGB").crop(box), interpolation="nearest"); ax[-1][0].set_xlabel("state Green", fontsize=8)
    ax[-1][0].text(0, 1.04, "Town01, earlier build (0.9.16), same camera position, recorded 27 November", transform=ax[-1][0].transAxes, fontsize=8.5, va="bottom")
    ax[-1][0].set_xticks([]); ax[-1][0].set_yticks([])
    for j in (1, 2, 3):
        ax[-1][j].axis("off"); ax[-1][j].text(0.5, 0.5, "no recorded frame\nin this state", ha="center", va="center", fontsize=8, color="#666666")
    fig.suptitle("Ego camera 1280x720, ClearNoon, crops around the governing signal head (each crop pixel is an image pixel)", fontsize=9.5)
    fig.tight_layout(rect=(0, 0, 1, 0.97)); fig.savefig(out, dpi=170); print("wrote", out)

if __name__ == "__main__":
    main(*sys.argv[1:5])
