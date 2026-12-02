"""Visual characteristics of the rendered gestures in the dash-camera recordings (scoring-side figure script).

    <python with matplotlib> c2_stage2/recog/visual_characteristics.py

For one DEV-2 episode per gesture cell, picks 1-s windows where the director's projected height is about 45, 80 and
150 px (truth projections are used only to choose the windows) and writes:
  out/strip_<cell>_<h>px.png   ten consecutive 0.1-s crops of the director (detector box, same crop geometry)
  out/SHEET_gestures.png       all strips in one sheet (rows: cell, columns: distance)
  out/wrist_traces.png         wrist x/y of the tracked director (MediaPipe, torso units) vs time, per cell
  out/WINDOWS.csv              which frames were used
"""
import csv
import glob
import json
import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

WS = Path(__file__).resolve().parents[2]
CAP = WS / "c2/e1_dev2/capture_v1/DEV-2"
POSE = WS / "c2_stage2/recog/pose/DEV-2"
OUT = WS / "c2_stage2/recog/visual_characteristics"
OUT.mkdir(parents=True, exist_ok=True)
CELLS = [("D01_STOP_BARE", "STOP (bare hand)"), ("D02_STOP_PADDLE", "STOP (paddle)"),
         ("D03_AUTH_PROCEED", "PROCEED (officer)"), ("D04_CIV_PROCEED", "PROCEED (civilian)"),
         ("D05_OTHER_LANE", "RIGHT (other lane)")]
HEIGHTS = [45, 80, 150]


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0


def crop(img, box, h_out=160):
    x0, y0, x1, y1 = box
    cx, cy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0
    side = max(h * 1.3, w * 2.5)
    c = img.crop((int(cx - side / 2), int(cy - side / 2), int(cx + side / 2), int(cy + side / 2)))
    return c.resize((h_out, h_out), Image.BICUBIC)


rows, sheet_rows, traces = [], [], {}
for cell, label in CELLS:
    ep = sorted((CAP / cell).glob("*_00_*"))[0]
    proj = [json.loads(l) for l in open(ep / "projections.jsonl", encoding="utf-8")]
    pose = {json.loads(l)["frame_file"]: json.loads(l) for l in open(POSE / f"{ep.name}.jsonl", encoding="utf-8")}
    seq = []
    for p in proj:
        d = [o for o in p["objects"] if o["kind"] == "director" and o["role"] == "officer" and o["in_image"]]
        if not d or p["sim_time"] < 1.2:
            continue
        name = Path(p["frame_path"]).name
        pr = pose.get(name)
        trk = max(pr["tracks"], key=lambda t: iou(t["box"], d[0]["clipped_box"]), default=None) if pr else None
        if trk is not None and iou(trk["box"], d[0]["clipped_box"]) < 0.3:
            trk = None
        seq.append((p["sim_time"], name, d[0]["pixel_height"], trk))
    tr = []
    for st, name, h, trk in seq:
        if trk and trk["pose"]:
            P = trk["pose"]
            sx, sy = (P["l_sh"][0] + P["r_sh"][0]) / 2, (P["l_sh"][1] + P["r_sh"][1]) / 2
            T = max(((P["l_hip"][0] + P["r_hip"][0]) / 2 - sx) ** 2 + ((P["l_hip"][1] + P["r_hip"][1]) / 2 - sy) ** 2, 1) ** 0.5
            tr.append((st, h, [(P[k][0] - sx) / T for k in ("l_wr", "r_wr")], [(P[k][1] - sy) / T for k in ("l_wr", "r_wr")]))
    traces[label] = tr
    strips = []
    for H in HEIGHTS:
        idx = min(range(len(seq)), key=lambda i: abs(seq[i][2] - H))
        idx = min(max(idx, 0), len(seq) - 20)
        frames = [seq[i] for i in range(idx, idx + 20, 2)]
        tiles = []
        for st, name, h, trk in frames:
            img = Image.open(ep / "frames_ego" / name).convert("RGB")
            box = trk["box"] if trk else None
            if box is None:
                continue
            tiles.append(crop(img, box))
        strip = Image.new("RGB", (len(tiles) * 164, 160), (255, 255, 255))
        for k, t in enumerate(tiles):
            strip.paste(t, (k * 164, 0))
        fn = OUT / f"strip_{cell}_{H}px.png"
        strip.save(fn)
        strips.append(strip)
        rows.append(dict(cell=cell, episode=ep.name, target_height_px=H, frames=";".join(f[1] for f in frames),
                         sim_time_start=frames[0][0], actual_height_px=round(frames[0][2], 1)))
    sheet_rows.append((label, strips))

# sheet
W = max(s.size[0] for _, ss in sheet_rows for s in ss)
sheet = Image.new("RGB", (W + 190, len(sheet_rows) * len(HEIGHTS) * 168 + 30), (255, 255, 255))
dr = ImageDraw.Draw(sheet)
dr.text((10, 8), "Ten consecutive 0.1-s dash-camera crops (left to right) per row; rows grouped by gesture, then "
                 "director height ~45 / 80 / 150 px", fill=(0, 0, 0))
y = 30
for label, ss in sheet_rows:
    for H, s in zip(HEIGHTS, ss):
        dr.text((8, y + 70), f"{label}\n~{H} px", fill=(0, 0, 0))
        sheet.paste(s, (190, y))
        y += 168
sheet.save(OUT / "SHEET_gestures.png")

# wrist traces (Okabe-Ito colours)
cols = ["#0072B2", "#D55E00"]
fig, axes = plt.subplots(len(traces), 1, figsize=(9, 2.1 * len(traces)), sharex=True)
for ax, (label, tr) in zip(axes, traces.items()):
    t = [x[0] for x in tr]
    for a, (c, nm) in enumerate(zip(cols, ("left wrist x", "right wrist x"))):
        ax.plot(t, [x[2][a] for x in tr], color=c, lw=1.2, label=nm)
    ax.plot(t, [x[3][1] for x in tr], color="#009E73", lw=1.0, ls="--", label="right wrist y")
    ax2 = ax.twinx()
    ax2.plot(t, [x[1] for x in tr], color="#999999", lw=0.8)
    ax2.set_ylabel("height px", color="#777777", fontsize=7)
    ax.set_ylabel("torso units", fontsize=8)
    ax.set_title(label, fontsize=9, loc="left")
    ax.set_ylim(-2, 2)
axes[0].legend(fontsize=7, ncol=3, loc="upper right")
axes[-1].set_xlabel("simulation time (s); gesture onset 1.0 s, ego stops at ~10 s")
fig.tight_layout()
fig.savefig(OUT / "wrist_traces.png", dpi=130)
with open(OUT / "WINDOWS.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print("written", OUT)
