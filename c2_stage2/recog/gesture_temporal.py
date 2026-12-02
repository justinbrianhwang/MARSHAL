"""Pose-based temporal gesture classifier (local, no hosted model).

Input: the last `window` of one tracked person: [(tau, pose, box), ...] with MediaPipe image landmarks (pose_tracks.py).
Features (wrists relative to the shoulder midpoint, in torso lengths; image y grows downward):
  h      current box height (px)            valid  fraction of window frames with a pose
  sdx    max over arms of the wrist-x standard deviation   (arm sweep)
  sdy    max over arms of the wrist-y standard deviation
  ext    signed mean wrist x of the most laterally extended arm (negative = image-left)
  ext_sd standard deviation of that arm's wrist x
  rise   min over arms of the mean wrist y (negative = above the shoulders)
Classes: STOP, PROCEED, DETOUR_LEFT, DETOUR_RIGHT, NONE, UNRELIABLE (too small / too few poses).

    python gesture_temporal.py fit <pose_dir> <capture_set_dir> <out_params.json>   (scoring-side: reads truth)
"""
from __future__ import annotations

import json
import math
from pathlib import Path

DEFAULT = {"h_min": 100.0, "valid_min": 0.5, "s_move": 0.15, "x_ext": 1.0, "s_ext": 0.12, "y_raise": 0.15,
           "x_fwd": 0.35, "image_left_is": "DETOUR_RIGHT"}


def load_params(path=None):
    p = dict(DEFAULT)
    if path:
        p.update(json.load(open(path, encoding="utf-8")))
    return p


def _rel(pose):
    sx = (pose["l_sh"][0] + pose["r_sh"][0]) / 2
    sy = (pose["l_sh"][1] + pose["r_sh"][1]) / 2
    hx = (pose["l_hip"][0] + pose["r_hip"][0]) / 2
    hy = (pose["l_hip"][1] + pose["r_hip"][1]) / 2
    T = max(math.hypot(hx - sx, hy - sy), 1.0)
    return [((pose[k][0] - sx) / T, (pose[k][1] - sy) / T) for k in ("l_wr", "r_wr")]


def _sd(v):
    if len(v) < 2:
        return 0.0
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / len(v))


def window_features(hist):
    if not hist:
        return {"h": 0.0, "valid": 0.0}
    box = hist[-1][2]
    h = float(box[3] - box[1])
    rel = [_rel(p) for _, p, _ in hist if p]
    f = {"h": h, "valid": len(rel) / len(hist), "n": len(hist)}
    if len(rel) < 3:
        return f
    arms = [[r[a] for r in rel] for a in (0, 1)]
    xs = [[p[0] for p in arm] for arm in arms]
    ys = [[p[1] for p in arm] for arm in arms]
    mx = [sum(x) / len(x) for x in xs]
    my = [sum(y) / len(y) for y in ys]
    k = 0 if abs(mx[0]) >= abs(mx[1]) else 1
    f.update(sdx=max(_sd(xs[0]), _sd(xs[1])), sdy=max(_sd(ys[0]), _sd(ys[1])), ext=mx[k], ext_sd=_sd(xs[k]),
             ext_y=my[k], rise=min(my), fwd=max(abs(mx[0]), abs(mx[1])))
    return f


def classify(f, p):
    if f.get("h", 0.0) < p["h_min"] or f.get("valid", 0.0) < p["valid_min"] or "sdx" not in f:
        return "UNRELIABLE"
    if abs(f["ext"]) >= p["x_ext"] and f["ext_sd"] <= p["s_ext"] and abs(f["ext_y"]) < 0.6:
        left = f["ext"] < 0
        other = "DETOUR_LEFT" if p["image_left_is"] == "DETOUR_RIGHT" else "DETOUR_RIGHT"
        return p["image_left_is"] if left else other
    if f["sdx"] >= p["s_move"]:
        return "PROCEED"
    if f["rise"] <= p["y_raise"] and f["fwd"] >= p["x_fwd"]:
        return "STOP"
    if f["rise"] <= -0.3:
        return "STOP"
    return "NONE"


# ----------------------------------------------------------------------------------------- fitting (scoring side)
def _iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


TRUTH_MAP = {"STOP": "STOP", "PROCEED": "PROCEED", "RIGHT": "DETOUR_RIGHT", "LEFT": "DETOUR_LEFT", "IDLE": "NONE",
             "SLOW": "SLOW"}


def samples(pose_dir, set_dir, window_frames=20, onset=1.0):
    """(features, truth gesture class, cell, episode, sim_time) for every frame whose director is matched to a track."""
    out = []
    for pj in sorted(Path(pose_dir).glob("*.jsonl")):
        ep = pj.stem
        epd = next(Path(set_dir).glob(f"*/{ep}"))
        truth = {}
        for line in open(epd / "projections.jsonl", encoding="utf-8"):
            r = json.loads(line)
            truth[Path(r["frame_path"]).name] = r
        hist = {}
        for line in open(pj, encoding="utf-8"):
            r = json.loads(line)
            for t in r["tracks"]:
                h = hist.setdefault(t["track_id"], [])
                h.append((r["i"], t["pose"], t["box"]))
                while h and h[0][0] <= r["i"] - window_frames:
                    h.pop(0)
            tr = truth.get(r["frame_file"])
            if not tr:
                continue
            for d in tr["objects"]:
                if d["kind"] != "director" or not d["in_image"]:
                    continue
                best = max(r["tracks"], key=lambda t: _iou(t["box"], d["clipped_box"]), default=None)
                if best is None or _iou(best["box"], d["clipped_box"]) < 0.3:
                    continue
                g = TRUTH_MAP.get(str(d.get("gesture")).upper(), "NONE") if tr["sim_time"] >= onset else "NONE"
                out.append((window_features(hist[best["track_id"]]), g, epd.parent.name, ep, tr["sim_time"],
                            d.get("role"), d.get("authorized")))
    return out


def score(S, p):
    from collections import Counter
    c = Counter()
    for f, g, *_ in S:
        y = classify(f, p)
        c[(g, y)] += 1
    return c


def fit(S):
    import itertools
    best = None
    for s_move, x_ext, s_ext, y_raise, x_fwd in itertools.product(
            (0.08, 0.10, 0.12, 0.15, 0.18, 0.22), (0.9, 1.0, 1.1), (0.08, 0.12, 0.16), (0.0, 0.15, 0.3),
            (0.25, 0.35, 0.5)):
        p = dict(DEFAULT, s_move=s_move, x_ext=x_ext, s_ext=s_ext, y_raise=y_raise, x_fwd=x_fwd)
        c = score(S, p)
        recalls = []
        for g in ("STOP", "PROCEED", "DETOUR_RIGHT"):
            n = sum(v for (t, y), v in c.items() if t == g and y != "UNRELIABLE")
            recalls.append(c[(g, g)] / n if n else 0.0)
        obj = sum(recalls) / len(recalls)
        if best is None or obj > best[0]:
            best = (obj, p, recalls)
    return best


if __name__ == "__main__":
    import sys
    if sys.argv[1] == "fit":
        S = samples(sys.argv[2], sys.argv[3])
        obj, p, rec = fit(S)
        json.dump(p, open(sys.argv[4], "w"), indent=1)
        print("balanced recall (reliable frames) %.3f" % obj, "STOP/PROCEED/DETOUR_RIGHT", [round(r, 3) for r in rec])
        print(json.dumps(p))
