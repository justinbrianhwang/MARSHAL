"""Development-only exploration: which cheap image cues separate STOP from PROCEED below the 80 px pose limit?
Truth (projections.jsonl) is used to label frames for analysis only.
Features per tracked director over a 1-s window (20 frames): box aspect w/h mean and temporal sd, box-width sd/h,
upper-body patch temporal change (normalised), wrist-height proxy (upper box extent above the head line).
    python c2_stage3/recog_dev/explore_far_cues.py -> c2_stage3/recog_dev/FAR_CUES.csv + printed AUC by height band
"""
import csv, glob, json, os
import numpy as np
import cv2

WS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SETS = {"DEV-2": os.path.join(WS, "c2/e1_dev2/capture_v1/DEV-2"), "DEV-3": os.path.join(WS, "c2_stage2/capture2/capture_v2/DEV-3")}


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0


def patch(img, box):
    x0, y0, x1, y1 = box
    h = y1 - y0
    cx = (x0 + x1) / 2
    X0, X1 = int(max(0, cx - 0.55 * h)), int(min(img.shape[1], cx + 0.55 * h))
    Y0, Y1 = int(max(0, y0 - 0.15 * h)), int(min(img.shape[0], y0 + 0.55 * h))
    if X1 - X0 < 4 or Y1 - Y0 < 4:
        return None
    p = cv2.cvtColor(img[Y0:Y1, X0:X1], cv2.COLOR_BGR2GRAY).astype(np.float32)
    return cv2.resize(p, (48, 32), interpolation=cv2.INTER_AREA)


rows = []
for sname, root in SETS.items():
    for f in sorted(glob.glob(os.path.join(WS, "c2_stage2/recog/pose", sname, "*.jsonl"))):
        ep = os.path.basename(f)[:-6]
        dd = glob.glob(os.path.join(root, "*", ep))
        if not dd:
            continue
        d_ep = dd[0]
        truth = {}
        for l in open(os.path.join(d_ep, "projections.jsonl")):
            r = json.loads(l)
            truth[os.path.basename(r["frame_path"])] = r
        seq = []
        for l in open(f):
            r = json.loads(l)
            t = truth.get(r["frame_file"])
            if not t:
                continue
            ds = [o for o in t["objects"] if o["kind"] == "director" and o["in_image"]]
            if not ds:
                seq.append(None)
                continue
            d = max(ds, key=lambda o: o["pixel_height"])
            best = max(r["tracks"], key=lambda k: iou(k["box"], d["clipped_box"]), default=None)
            if best is None or iou(best["box"], d["clipped_box"]) < 0.3:
                seq.append(None)
                continue
            seq.append((r["frame_file"], best["box"], d["gesture"], d["pixel_height"], d.get("target"), t["sim_time"]))
        imgs = {}
        for i in range(19, len(seq)):
            w = [s for s in seq[i - 19:i + 1] if s is not None]
            if len(w) < 14 or seq[i] is None:
                continue
            g = seq[i][2]
            if any(s[2] != g for s in w):
                continue          # gesture change inside the window
            B = np.array([s[1] for s in w], float)
            bw, bh = B[:, 2] - B[:, 0], B[:, 3] - B[:, 1]
            P = []
            for s in w:
                if s[0] not in imgs:
                    imgs[s[0]] = cv2.imread(os.path.join(d_ep, "frames_ego", s[0]))
                    if len(imgs) > 40:
                        imgs.pop(next(iter(imgs)))
                im = imgs[s[0]]
                p = None if im is None else patch(im, s[1])
                if p is not None:
                    P.append(p)
            if len(P) < 10:
                continue
            W = np.stack(P)
            W = (W - W.mean(axis=(1, 2), keepdims=True)) / (W.std(axis=(1, 2), keepdims=True) + 1e-3)
            rows.append(dict(set=sname, episode=ep, cell=ep.split("_")[2] + "_" + ep.split("_")[3], t=seq[i][5],
                             gesture=g, target=seq[i][4], h_true=round(seq[i][3], 1), h_box=round(float(bh.mean()), 1),
                             aspect_mean=round(float((bw / bh).mean()), 4), aspect_sd=round(float((bw / bh).std()), 4),
                             width_sd_rel=round(float(bw.std() / bh.mean()), 4),
                             motion=round(float(np.abs(np.diff(W, axis=0)).mean()), 4),
                             tsd=round(float(W.std(axis=0).mean()), 4)))
out = os.path.join(WS, "c2_stage3/recog_dev/FAR_CUES.csv")
with open(out, "w", newline="") as fh:
    wr = csv.DictWriter(fh, fieldnames=list(rows[0]))
    wr.writeheader()
    wr.writerows(rows)


def auc(pos, neg):
    if not len(pos) or not len(neg):
        return float("nan")
    allv = np.concatenate([pos, neg])
    r = allv.argsort().argsort() + 1
    return (r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


for band in [(0, 50), (50, 65), (65, 80), (80, 120), (120, 1e9)]:
    sel = [r for r in rows if band[0] <= r["h_box"] < band[1]]
    st = [r for r in sel if r["gesture"] == "STOP"]
    pr = [r for r in sel if r["gesture"] == "PROCEED"]
    line = f"h {band} STOP n={len(st)} PROCEED n={len(pr)}"
    for k in ("aspect_mean", "aspect_sd", "width_sd_rel", "motion", "tsd"):
        line += f" | {k} AUC(PROCEED>STOP) {auc(np.array([r[k] for r in pr]), np.array([r[k] for r in st])):.2f}"
    print(line)
print("rows", len(rows), "->", out)
