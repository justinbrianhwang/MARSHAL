"""Edit control for the road-marking intervention: the same pixel replacement as scripts/gi_remove_marking.py, applied
to boxes of the same height moved to the left of the painted STOP (the neighbouring lane), so the marking stays.

    python scripts/gi2_marking_control.py <probe frames.csv> <out dir>      -> <out dir>/../ctrl_frames.csv
"""
import csv, os, sys
import numpy as np
from PIL import Image
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gi_remove_marking import BOX, EXTRA


def main(src, out):
    os.makedirs(out, exist_ok=True); rng = np.random.default_rng(0); rows = []
    for r in csv.DictReader(open(src, encoding="utf-8")):
        if r["block"] != "signaloff-s0":
            continue
        a = np.asarray(Image.open(r["image"]).convert("RGB")).copy(); n = 0; W = a.shape[1]
        for x0, y0, x1, y1 in [BOX[float(r["rel_t"])]] + EXTRA.get(float(r["rel_t"]), []):
            x0, x1 = max(0, 2 * x0 - x1 - 40), x0 - 40      # same width where the frame allows, 40 px clear of the marking box
            reg = a[y0:y1, x0:x1]; lum = reg.astype(int).mean(2)
            m = lum > np.percentile(lum, 25) + 8
            for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (0, 2), (0, -2), (2, 0), (-2, 0)):
                m = m | np.roll(m, (dy, dx), (0, 1))
            clean = reg[~m]
            if len(clean):
                reg[m] = clean[rng.integers(0, len(clean), int(m.sum()))]; n += int(m.sum())
        f = os.path.join(out, r["item_id"] + ".png").replace("\\", "/"); Image.fromarray(a).save(f)
        rows.append(dict(item_id=r["item_id"] + "-ctrl", image=f, block=r["block"], condition=r["condition"], rel_t=r["rel_t"],
                         edited="box beside the marking edited; painted STOP kept", pixels_replaced=n))
    w = csv.DictWriter(open(os.path.join(out, "..", "ctrl_frames.csv"), "w", newline="", encoding="utf-8"), fieldnames=list(rows[0]))
    w.writeheader(); w.writerows(rows); print("wrote", len(rows))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
