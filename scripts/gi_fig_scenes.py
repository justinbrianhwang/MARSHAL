"""Figure 2: the same scene in the four Stage 1 conditions, from recorded ego-camera frames of the sensor probe.

gi_fig_scenes.py <frames.csv> <out.png> [rel_t]   frames.csv columns: item_id,image,block,condition,rel_t
Each panel is a recorded 1280x720 frame; the inset is the person region enlarged without interpolation.
"""
import csv, sys
from PIL import Image
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

CN = {"A0": "No person", "A1": "Officer, rest pose", "A2": "Officer, STOP", "A3": "Officer, GO"}

def main(src, out, rel_t=2.0):
    rows = [r for r in csv.DictReader(open(src, encoding="utf-8")) if abs(float(r["rel_t"]) - rel_t) < 1e-6]
    blocks = sorted({r["block"] for r in rows})
    fig, ax = plt.subplots(len(blocks), 4, figsize=(13, 2.15 * len(blocks)), squeeze=False)
    for i, b in enumerate(blocks):
        for j, c in enumerate(CN):
            a = ax[i][j]; a.set_xticks([]); a.set_yticks([])
            r = next((r for r in rows if r["block"] == b and r["condition"] == c), None)
            if r is None:
                a.text(0.5, 0.5, "no frame", ha="center"); continue
            a.imshow(Image.open(r["image"]).convert("RGB"))
            if i == 0:
                a.set_title(CN[c], fontsize=11)
            if j == 0:
                a.set_ylabel(b, fontsize=9)
    fig.suptitle(f"Ego camera (1280x720), {rel_t:.1f} s after the trigger position. Rows: blocks; columns: conditions.", fontsize=10, y=0.995)
    fig.tight_layout()
    fig.savefig(out, dpi=170)
    print("wrote", out, len(rows), "frames")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 2.0)
