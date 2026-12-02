"""Per-track body pose on every dash-camera frame (images + dense detections only; no scoring files are opened).

    <python with mediapipe> c2_stage2/recog/pose_tracks.py <capture_root> <set> <det_dir> <out_dir> [--workers N]

For each episode: person boxes (score >= 0.5) -> the stage-1 image-only tracker -> MediaPipe Pose (bundled model, no
download) on an upscaled crop of each tracked box -> <out_dir>/<episode>.jsonl, one line per frame:
  {"frame_file", "i", "tracks": [{"track_id", "box", "score", "pose": {name: [x_px, y_px, visibility]} | null,
                                   "world": {name: [x, y, z]} | null, "pose_latency_s"}], "alias_events": [...]}
"""
import argparse
import csv
import importlib.util
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
NAMES = {0: "nose", 11: "l_sh", 12: "r_sh", 13: "l_el", 14: "r_el", 15: "l_wr", 16: "r_wr", 23: "l_hip", 24: "r_hip",
         19: "l_idx", 20: "r_idx"}


def _tracker():
    spec = importlib.util.spec_from_file_location("trk", WS / "c2/e1_dev2/tracker.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["trk"] = m          # dataclasses need the module registered
    spec.loader.exec_module(m)
    return m.MultiPersonTracker


def crop_for_pose(img, box, target_h=384):
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    side = max(w * 2.2, h * 1.35)              # room for raised / extended arms
    X0, Y0 = max(0, int(cx - side / 2)), max(0, int(cy - side / 2))
    X1, Y1 = min(img.size[0], int(cx + side / 2)), min(img.size[1], int(cy + side / 2))
    c = img.crop((X0, Y0, X1, Y1))
    s = target_h / max(1, c.size[1])
    c = c.resize((max(1, int(c.size[0] * s)), target_h))
    return c, (X0, Y0, s)


class PoseRunner:
    def __init__(self):
        import mediapipe as mp
        self.pose = mp.solutions.pose.Pose(static_image_mode=True, model_complexity=1, min_detection_confidence=0.3)

    def run(self, img, box):
        import numpy as np
        c, (X0, Y0, s) = crop_for_pose(img, box)
        t0 = time.perf_counter()
        r = self.pose.process(np.asarray(c.convert("RGB")))
        lat = time.perf_counter() - t0
        if r.pose_landmarks is None:
            return None, None, lat
        W, H = c.size
        lm, wl = r.pose_landmarks.landmark, r.pose_world_landmarks.landmark
        pose = {n: [round(X0 + lm[k].x * W / s, 1), round(Y0 + lm[k].y * H / s, 1), round(lm[k].visibility, 3)]
                for k, n in NAMES.items()}
        world = {n: [round(wl[k].x, 4), round(wl[k].y, 4), round(wl[k].z, 4)] for k, n in NAMES.items()}
        return pose, world, lat


def episode(args):
    ep_dir, det_csv, out = args
    from PIL import Image
    if out.exists():
        return out.name, "skip"
    dets = defaultdict(list)
    for r in csv.DictReader(open(det_csv, encoding="utf-8")):
        if r["score"] and float(r["score"]) >= 0.5:
            dets[r["frame_file"]].append((float(r["score"]), [float(r[k]) for k in ("x0", "y0", "x1", "y1")]))
    trk = _tracker()()
    pr = PoseRunner()
    tmp = out.with_suffix(".part")
    with open(tmp, "w", encoding="utf-8") as fh:
        for i, f in enumerate(sorted((ep_dir / "frames_ego").glob("*.png"))):
            try:
                img = Image.open(f).convert("RGB")
            except OSError:
                continue
            ds = dets.get(f.name, [])
            tracks, events = trk.update([b for _, b in ds], img)
            rows = []
            for t in tracks:
                score = ds[t["box_index"]][0]
                pose, world, lat = pr.run(img, t["box"])
                rows.append({"track_id": t["track_id"], "box": [round(v, 1) for v in t["box"]], "score": round(score, 4),
                             "pose": pose, "world": world, "pose_latency_s": round(lat, 4)})
            fh.write(json.dumps({"frame_file": f.name, "i": i, "tracks": rows, "alias_events": events}) + "\n")
    tmp.replace(out)
    return out.name, "done"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("capture_root")
    ap.add_argument("set")
    ap.add_argument("det_dir")
    ap.add_argument("out_dir")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    jobs = []
    for fe in sorted((Path(a.capture_root) / a.set).glob("*/*/frames_ego")):
        ep = fe.parent
        det = Path(a.det_dir) / f"{ep.name}.csv"
        if det.exists():
            jobs.append((ep, det, out / f"{ep.name}.jsonl"))
    with ProcessPoolExecutor(a.workers) as ex:
        for name, st in ex.map(episode, jobs):
            print(name, st, flush=True)


if __name__ == "__main__":
    sys.exit(main())
