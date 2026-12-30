"""Exploratory control: copies of the probe frames of block signaloff-s0 with the painted "STOP" lane marking replaced by
asphalt pixels of the same frame. The edit is an image edit, not a simulator condition; frames are labelled as edited.

    python scripts/gi_remove_marking.py <probe frames.csv> <out dir>
The four boxes (one per probe time; the probe car drives the same path in every condition) were read off the frames.
"""
import csv, os, sys
import numpy as np
from PIL import Image
BOX = {-1.0: (585, 383, 670, 402), 1.0: (580, 408, 700, 438), 2.0: (510, 458, 750, 525), 2.5: (425, 533, 870, 720)}
EXTRA = {2.5: [(345, 665, 430, 720)]}

def main(src, out):
    os.makedirs(out, exist_ok=True); rng = np.random.default_rng(0); rows = []
    for r in csv.DictReader(open(src, encoding="utf-8")):
        if r["block"] != "signaloff-s0":
            continue
        a = np.asarray(Image.open(r["image"]).convert("RGB")).copy(); n = 0
        for x0, y0, x1, y1 in [BOX[float(r["rel_t"])]] + EXTRA.get(float(r["rel_t"]), []):
            reg = a[y0:y1, x0:x1]; lum = reg.astype(int).mean(2)
            m = lum > np.percentile(lum, 25) + 8                    # paint is brighter than the asphalt of the box
            for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (0, 2), (0, -2), (2, 0), (-2, 0)):
                m = m | np.roll(m, (dy, dx), (0, 1))
            clean = reg[~m]
            reg[m] = clean[rng.integers(0, len(clean), int(m.sum()))]; n += int(m.sum())
        f = os.path.join(out, r["item_id"] + ".png").replace("\\", "/"); Image.fromarray(a).save(f)
        rows.append(dict(item_id=r["item_id"] + "-nomark", image=f, block=r["block"], condition=r["condition"], rel_t=r["rel_t"],
                         edited="painted STOP removed", pixels_replaced=n))
    w = csv.DictWriter(open(os.path.join(out, "..", "nomark_frames.csv"), "w", newline="", encoding="utf-8"), fieldnames=list(rows[0]))
    w.writeheader(); w.writerows(rows); print("wrote", len(rows))

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
