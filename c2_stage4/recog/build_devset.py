"""Stage-4 recognition development set (S4-DEV-R): person detections + native-resolution crops + scoring labels.

Sources (all existing, all rendered with the corrected c2v1 gesture set unless noted; H2 is never touched):
  S2E4   c2_stage2/e4/runs/s2_*                 closed-loop E4 pilot, Town03 GREEN STOP approach
  S3E4   c2_stage3/e4/main/*/s3_*               Stage-3 main runs (M6_legacy = legacy poses, kept, flagged)
  CAP1   c2/e1_dev2/capture_v1/{DEV-2,ID-PILOT} scripted captures, several towns / cells
  CAP2   c2_stage2/capture2/capture_v2/{DEV-3,ID-PILOT-2}
  S4DEV  c2_stage4/e4/devcap*/s4_*              Stage-4 development captures (Town03, PID A/C + NEAT A, seeds 100+)

Per sampled frame (every `--every` ticks while a director is projected in the image):
  OPERATIONAL (what a recogniser may use): the frame; RetinaNet person boxes on the full frame (score >= 0.3) and on
      the 2x-upscaled central region (multi-scale candidate); a native-resolution crop around the matched DETECTOR box.
  SCORING / TRAINING LABELS ONLY: director role, gesture, authority, target relation, planar distance, projected box
      and pixel height (projection of the scene-trace bounding box with the dash-camera model), occlusion fraction.
      The projected box is used only to say which detector box is the director (IoU >= 0.3) - never as a crop source
      for recognition (crop_src column records 'det' or 'none').

    <transfuser_ui python> c2_stage4/recog/build_devset.py --every 2 -> c2_stage4/recog/devset/{SAMPLES.csv, crops/}
"""
import argparse
import csv
import glob
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

WS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WS))
sys.path.insert(0, str(WS / "c2" / "recognition"))

W_IMG, H_IMG, FOCAL, MOUNT = 1280, 720, 640.0, (1.4, 0.0, 1.4)   # ego dash camera: fov 90, x=1.4, z=1.4 (_common.py)


def carla_rot(yaw, pitch=0.0, roll=0.0):
    """Rotation part of carla.Transform.get_matrix() (left-handed UE frame; positive pitch = nose up).
    (The stage-1 capture helper applies pitch with the opposite sign; harmless on its flat stations, not on the
    Town03 downhill approach, where it shifted boxes by up to one box height.)"""
    y, p, r = map(math.radians, (yaw, pitch, roll))
    cy, sy, cp, sp, cr, sr = math.cos(y), math.sin(y), math.cos(p), math.sin(p), math.cos(r), math.sin(r)
    return np.array([[cp * cy, cy * sp * sr - sy * cr, -cy * sp * cr - sy * sr],
                     [cp * sy, sy * sp * sr + cy * cr, -sy * sp * cr + cy * sr],
                     [sp, -cp * sr, cp * cr]])


def project_actor(a, ego):
    Re = carla_rot(ego.get("yaw", 0.0), ego.get("pitch", 0.0), ego.get("roll", 0.0))
    cam = np.array([ego["x"], ego["y"], ego["z"]]) + Re @ np.array(MOUNT)
    Ra = carla_rot(a.get("yaw", 0.0), a.get("pitch", 0.0), a.get("roll", 0.0))
    c = np.array([a["x"], a["y"], a["z"]]) + Ra @ np.asarray(a.get("bb_offset", [0, 0, 0]), float)
    ext = np.asarray(a.get("bb_extent", [0, 0, 0]), float)
    pts = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            for sz in (-1, 1):
                loc = Re.T @ (c + Ra @ (ext * np.array([sx, sy, sz])) - cam)
                if loc[0] > 0.05:
                    pts.append((W_IMG / 2 + FOCAL * loc[1] / loc[0], H_IMG / 2 - FOCAL * loc[2] / loc[0]))
    if len(pts) < 2:
        return dict(box=None, clipped_box=None, in_frame_fraction=0.0, pixel_height=0.0, depth=None, in_image=False)
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    box = [min(xs), min(ys), max(xs), max(ys)]
    cl = [max(0.0, box[0]), max(0.0, box[1]), min(float(W_IMG), box[2]), min(float(H_IMG), box[3])]
    area = (box[2] - box[0]) * (box[3] - box[1])
    frac = max(0.0, cl[2] - cl[0]) * max(0.0, cl[3] - cl[1]) / area if area > 0 else 0.0
    ph = box[3] - box[1]
    depth = float((Re.T @ (c - cam))[0])
    return dict(box=box, clipped_box=cl, in_frame_fraction=round(frac, 4), pixel_height=ph, depth=depth,
                in_image=frac >= 0.5 and ph >= 10.0)

OUT = Path(__file__).resolve().parent / "devset"
CROP = OUT / "crops"
S3_BLOCKS = ("M1", "M3", "M4", "M6_legacy")   # observed live blocks with recognition logs (A, M5, replay not needed)
MS_REGION = (320, 120, 960, 480)       # central region (x0, y0, x1, y1) re-detected at 2x (far persons sit here)


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def native_crop(img, box, k=2.2, min_side=40):
    """Square crop centred on the box, side = k * box height (>= min_side), native pixels (no resize)."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = max(k * (y1 - y0), min_side) / 2
    return img.crop((int(round(cx - s)), int(round(cy - s)), int(round(cx + s)), int(round(cy + s))))


def e4_frames(ep):
    """(frame path, scene-trace record) for every dash frame, joined via strict telemetry obs_image_frame."""
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    first = {}
    for r in tel:
        f = r.get("obs_image_frame")
        if f is not None and f not in first:
            first[int(f)] = float(r["sim_time"])
    trace = {}
    for line in open(ep / "scene_trace.jsonl", encoding="utf-8"):
        r = json.loads(line)
        trace[round(float(r["sim_time"]), 3)] = r
    keys = sorted(trace)
    for fp in sorted((ep / "frames_ego").glob("*.png")):
        t = first.get(int(fp.stem))
        if t is None:
            continue
        rec = trace.get(round(t, 3)) or trace[min(keys, key=lambda x: abs(x - t))]
        ego = next((a for a in rec.get("actors", []) if a.get("role") == "ego"), None)
        if ego is None:
            continue
        objs = []
        for d in rec.get("directors", []):
            if not d.get("present", True) or d.get("null_officer") or "x" not in d or not d.get("alive", True):
                continue
            p = project_actor(d, ego)
            objs.append(dict(role=d.get("role"), gesture=d.get("gesture_id"), authority=d.get("authority_type"),
                             authorized=d.get("authorized"), target=d.get("target_relation"),
                             dist=math.hypot(d["x"] - ego["x"], d["y"] - ego["y"]), occl=None,
                             yaw_rel=((d.get("yaw", 0.0) - ego.get("yaw", 0.0) + 180) % 360) - 180, **p))
        yield fp, t, objs


def cap_frames(ep):
    """Capture sets: frame <-> scene-trace join by sensor frame (as the stage-1 helper did); boxes recomputed with the
    pitch-correct projection; occlusion fraction kept from projections.jsonl (scoring only)."""
    trace = {}
    for line in open(ep / "scene_trace.jsonl", encoding="utf-8"):
        if line.strip():
            r = json.loads(line)
            if r.get("frame") is not None:
                trace[int(r["frame"])] = r
    for line in open(ep / "projections.jsonl", encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        rec = trace.get(int(r["sensor_frame"]))
        if rec is None:
            continue
        ego = next((a for a in rec.get("actors", []) if a.get("role") == "ego"), None)
        occ = {o.get("actor_id"): o.get("occluder_over_director_area") for o in r["objects"] if o["kind"] == "director"}
        objs = []
        for d in rec.get("directors", []):
            if ego is None or not d.get("alive", True) or d.get("null_officer") or "x" not in d:
                continue
            objs.append(dict(role=d.get("role"), gesture=d.get("gesture_id"), authority=d.get("authority_type"),
                             authorized=d.get("authorized"), target=d.get("target_relation"),
                             dist=math.hypot(d["x"] - ego["x"], d["y"] - ego["y"]), occl=occ.get(d.get("id")),
                             yaw_rel=((d.get("yaw", 0.0) - ego.get("yaw", 0.0) + 180) % 360) - 180,
                             **project_actor(d, ego)))
        yield ep / r["frame_path"], float(r["sim_time"]), objs


def episodes():
    for ep in sorted(glob.glob(str(WS / "c2_stage2/e4/runs/s2_*"))):
        yield "S2E4", Path(ep), "e4"
    for ep in sorted(glob.glob(str(WS / "c2_stage3/e4/main/*/s3_*"))):
        if Path(ep).parent.name not in S3_BLOCKS:
            continue
        yield ("S3E4_legacy" if "M6_legacy" in ep else "S3E4"), Path(ep), "e4"
    for ep in sorted(glob.glob(str(WS / "c2_stage4/e4/devcap*/s4_*"))):   # Stage-4 development captures (Town03; devcap, devcap2)
        if (Path(ep) / "c2_row.json").exists():
            yield "S4DEV", Path(ep), "e4"
    for root, sets in ((WS / "c2/e1_dev2/capture_v1", ("DEV-2", "ID-PILOT")),
                       (WS / "c2_stage2/capture2/capture_v2", ("DEV-3", "ID-PILOT-2"))):
        for s in sets:
            for ep in sorted(p for p in (root / s).glob("*/*") if p.is_dir() and "attempt" not in p.name):
                v = ep / "validity.json"
                if v.exists() and json.loads(v.read_text(encoding="utf-8")).get("valid") and (ep / "projections.jsonl").exists():
                    yield s, ep, "cap"


FIELDS = ["source", "episode", "frame", "sim_time", "role", "gesture", "authority", "authorized", "target", "dist_m",
          "proj_h_px", "in_frame_fraction", "occl", "yaw_rel", "det_full_h", "det_full_score", "det_full_iou",
          "det_ms_h", "det_ms_score", "det_ms_iou", "crop_src", "crop_box", "crop_path", "n_persons_full"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=int, default=2)
    ap.add_argument("--max-dist", type=float, default=70.0)
    ap.add_argument("--only", default="")
    ap.add_argument("--dense-until", type=float, default=22.0, help="after this sim time sample every 10 ticks")
    a = ap.parse_args()
    import s8
    det = s8.Detector()
    OUT.mkdir(parents=True, exist_ok=True)
    out_csv = OUT / f"SAMPLES_{a.only or 'all'}.csv"
    done = set()
    if out_csv.exists():
        done = {r["episode"] for r in csv.DictReader(open(out_csv, encoding="utf-8"))}
    fh = open(out_csv, "a", newline="", encoding="utf-8")
    w = csv.DictWriter(fh, fieldnames=FIELDS)
    if not done:
        w.writeheader()
    t0 = time.time()
    n_ep = 0
    for src, ep, kind in episodes():
        if a.only and a.only not in src:
            continue
        name = ep.name
        if name in done:
            continue
        gen = e4_frames(ep) if kind == "e4" else cap_frames(ep)
        rows = []
        for i, (fp, t, objs) in enumerate(gen):
            if i % a.every or (t > a.dense_until and i % 10):
                continue
            objs = [o for o in objs if o.get("in_image") and o.get("box") and (o["dist"] or 0) <= a.max_dist]
            if not objs or not fp.exists():
                continue
            img = Image.open(fp).convert("RGB")
            full, _ = det.persons(img, min_score=0.3)
            x0, y0, x1, y1 = MS_REGION
            sub = img.crop(MS_REGION).resize(((x1 - x0) * 2, (y1 - y0) * 2), Image.BICUBIC)
            ms = [(s, [b[0] / 2 + x0, b[1] / 2 + y0, b[2] / 2 + x0, b[3] / 2 + y0]) for s, b in det.persons(sub, min_score=0.3)[0]]
            for j, o in enumerate(objs):
                pb = o["clipped_box"] or o["box"]
                bf = max(((iou(pb, b), s, b) for s, b in full), default=(0.0, None, None))
                bm = max(((iou(pb, b), s, b) for s, b in ms), default=(0.0, None, None))
                use = bf if bf[0] >= 0.3 else (bm if bm[0] >= 0.3 else None)
                crop_src, cpath, cbox = "none", "", ""
                if use is not None:
                    crop_src = "det_full" if use is bf else "det_ms"
                    cbox = [round(v, 1) for v in use[2]]
                    cp = CROP / src / name / f"{fp.stem}_{j}.png"
                    cp.parent.mkdir(parents=True, exist_ok=True)
                    native_crop(img, use[2]).save(cp)
                    cpath = cp.relative_to(OUT).as_posix()
                rows.append(dict(source=src, episode=name, frame=fp.stem, sim_time=round(t, 3), role=o["role"],
                                 gesture=o["gesture"], authority=o["authority"], authorized=o["authorized"],
                                 target=o["target"], dist_m=round(o["dist"], 2) if o["dist"] is not None else "",
                                 proj_h_px=round(o["pixel_height"], 1), in_frame_fraction=o.get("in_frame_fraction"),
                                 occl=o.get("occl"), yaw_rel=None if o.get("yaw_rel") is None else round(o["yaw_rel"], 1),
                                 det_full_h=round(bf[2][3] - bf[2][1], 1) if bf[2] and bf[0] >= 0.3 else "",
                                 det_full_score=round(bf[1], 3) if bf[1] is not None and bf[0] >= 0.3 else "",
                                 det_full_iou=round(bf[0], 3), det_ms_h=round(bm[2][3] - bm[2][1], 1) if bm[2] and bm[0] >= 0.3 else "",
                                 det_ms_score=round(bm[1], 3) if bm[1] is not None and bm[0] >= 0.3 else "",
                                 det_ms_iou=round(bm[0], 3), crop_src=crop_src, crop_box=json.dumps(cbox) if cbox else "",
                                 crop_path=cpath, n_persons_full=len(full)))
        w.writerows(rows)
        fh.flush()
        n_ep += 1
        print(f"{src} {name} samples={len(rows)} elapsed={time.time() - t0:.0f}s", flush=True)
    fh.close()


if __name__ == "__main__":
    main()
