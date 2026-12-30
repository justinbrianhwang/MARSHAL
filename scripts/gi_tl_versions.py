"""Lamp brightness at one Town01 junction: frame of the earlier simulator version against the current build.

  gi_tl_versions.py <tlprobe_town01 dir> <dist tag, e.g. d-20> <0.9.16 frame.png> <out.csv> [pad_px]

Window: the projected lamp box of the current-build capture at that position, widened by pad_px (default 20) on
every side; the two captures share the camera pose only approximately, hence the wide window. Per frame: the pixel with
the largest green excess G - max(R, B) and its RGB, the largest red excess, and the number of pixels with a green
excess above 40.
"""
import csv, sys
from pathlib import Path
import numpy as np
from PIL import Image

def stats(im, box):
    a0, b0, a1, b1 = box
    a = np.asarray(im.convert("RGB")).astype(np.int16)[b0:b1, a0:a1].reshape(-1, 3)
    g = a[:, 1] - np.maximum(a[:, 0], a[:, 2]); r = a[:, 0] - np.maximum(a[:, 1], a[:, 2])
    k = int(g.argmax()); kr = int(r.argmax())
    return dict(greenest_pixel_rgb="/".join(map(str, a[k])), max_green_excess=int(g.max()), reddest_pixel_rgb="/".join(map(str, a[kr])),
                max_red_excess=int(r.max()), pixels_green_excess_above_40=int((g > 40).sum()))

def main():
    d, tag, old, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    pad = int(sys.argv[5]) if len(sys.argv) > 5 else 20
    dist = float(tag[1:])
    b = next(r for r in csv.DictReader(open(d / "tl_boxes.csv")) if r["camera"] == "ego" and r["stage"] == "raw" and float(r["dist"]) == dist)
    u, v, w, h = (float(b[k]) for k in ("u0", "v0", "width_px", "height_px"))
    box = (int(u - w / 2 - pad), int(v - h / 2 - pad), int(u + w / 2 + pad), int(v + h / 2 + pad))
    rows = [dict(frame="earlier version 0.9.16, state Green", window=str(box), **stats(Image.open(old), box))]
    for s in ("Green", "Red", "Yellow", "Off"):
        f = next(d.glob(f"frames/*_{tag}_{s}_ego.png"))
        rows.append(dict(frame=f"current build, state {s}", window=str(box), **stats(Image.open(f), box)))
    w_ = csv.DictWriter(open(out, "w", newline="", encoding="utf-8"), fieldnames=list(rows[0])); w_.writeheader(); w_.writerows(rows)
    for r in rows: print(r)

if __name__ == "__main__":
    main()
