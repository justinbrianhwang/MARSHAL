"""Build runtime-equivalent detector crops for the recognition development set.

The full frame and the 2x central region are detected at score 0.5.  Central-region
boxes are appended only when they do not overlap any already merged box above 0.5,
matching the runtime vision loop.  The merged box with the greatest projected-box
IoU is selected; ties keep the runtime list order.

    <project python> c2_stage4/recog/runtime_view.py
"""
import argparse
import csv
import glob
import hashlib
import json
import re
import sys
import time
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
WS = HERE.parents[1]
DEV = HERE / "devset"
CROPS = DEV / "crops_rt"
KEY = ("source", "episode", "frame", "role")
FIELDS = [*KEY, "rt_detected", "rt_box", "rt_src", "rt_crop_path", "same_as_devset_crop"]
MIN_SCORE = 0.5
MIN_MATCH_IOU = 0.3
MERGE_IOU = 0.5
MS_REGION = (320, 120, 960, 480)


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def merge_runtime_boxes(full, ms):
    """Return (score, box, source) in the exact runtime merge order."""
    merged = [(score, box, "full") for score, box in full]
    for score, box in ms:
        if all(iou(box, prior_box) <= MERGE_IOU for _, prior_box, _ in merged):
            merged.append((score, box, "ms"))
    return merged


def select_projected_box(projected, merged):
    """Select the highest-IoU runtime box, keeping list order on an IoU tie."""
    if not merged:
        return None
    selected = max(enumerate(merged), key=lambda item: iou(projected, item[1][1]))[1]
    return selected if iou(projected, selected[1]) >= MIN_MATCH_IOU else None


def native_crop(img, box, k=2.2, min_side=40):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    half = max(k * (y1 - y0), min_side) / 2
    return img.crop((int(round(cx - half)), int(round(cy - half)),
                     int(round(cx + half)), int(round(cy + half))))


def split_of(row):
    if row["source"] in {"S3E4", "S3E4_legacy"}:
        return "test"
    if row["source"] == "S4DEV" and row["episode"].endswith("_s103"):
        return "holdout"
    if row["source"] in {"S2E4", "DEV-2", "DEV-3", "ID-PILOT", "ID-PILOT-2", "S4DEV"}:
        value = int(hashlib.sha256(row["episode"].encode()).hexdigest(), 16) % 100
        return "val" if value < 15 else "train"
    return "unused"


def episode_index():
    from build_devset import episodes
    return {(source, path.name): (path, kind) for source, path, kind in episodes()}


def cap_frame_paths(ep):
    paths = {}
    for line in open(ep / "projections.jsonl", encoding="utf-8"):
        if line.strip():
            rel = json.loads(line).get("frame_path")
            if rel:
                paths[Path(rel).stem] = ep / rel
    return paths


def rounded_box(box):
    return [round(value, 1) for value in box]


def same_box(row, box):
    if not row.get("crop_box"):
        return False
    try:
        return json.loads(row["crop_box"]) == rounded_box(box)
    except json.JSONDecodeError:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--eval-only", action="store_true",
                        help="process validation, holdout, and test rows only")
    args = parser.parse_args()

    sys.path.insert(0, str(WS / "c2" / "recognition"))
    import s8

    detector = s8.Detector()
    episodes = episode_index()
    cap_cache = {}
    detection_cache = {}
    totals = {"rows": 0, "detected": 0, "same": 0}
    start = time.time()

    for sample_name in sorted(glob.glob(str(DEV / "SAMPLES_*.csv"))):
        sample_path = Path(sample_name)
        rows = list(csv.DictReader(open(sample_path, encoding="utf-8")))
        if args.eval_only:
            rows = [row for row in rows if split_of(row) in {"val", "holdout", "test"}]
        output = DEV / sample_path.name.replace("SAMPLES_", "RT_", 1)
        seen = set()
        counts = {"rows": 0, "detected": 0, "same": 0}
        with open(output, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            for row in rows:
                key = tuple(row[name] for name in KEY)
                if key in seen:
                    raise ValueError(f"duplicate runtime-view key: {key}")
                seen.add(key)
                ep, kind = episodes[(row["source"], row["episode"])]
                if kind == "e4":
                    frame_path = ep / "frames_ego" / f"{row['frame']}.png"
                else:
                    paths = cap_cache.setdefault(ep, cap_frame_paths(ep))
                    frame_path = paths[row["frame"]]

                img = Image.open(frame_path).convert("RGB")
                cache_key = str(frame_path)
                merged = detection_cache.get(cache_key)
                if merged is None:
                    full, _ = detector.persons(img, min_score=MIN_SCORE)
                    x0, y0, x1, y1 = MS_REGION
                    sub = img.crop(MS_REGION).resize(((x1 - x0) * 2, (y1 - y0) * 2), Image.BICUBIC)
                    raw_ms, _ = detector.persons(sub, min_score=MIN_SCORE)
                    ms = [(score, [box[0] / 2 + x0, box[1] / 2 + y0,
                                   box[2] / 2 + x0, box[3] / 2 + y0]) for score, box in raw_ms]
                    merged = merge_runtime_boxes(full, ms)
                    detection_cache[cache_key] = merged

                projected = projected_box(row, ep, kind, frame_path)
                selected = select_projected_box(projected, merged)
                result = {name: row[name] for name in KEY}
                result.update(rt_detected=selected is not None, rt_box="", rt_src="",
                              rt_crop_path="", same_as_devset_crop=False)
                if selected is not None:
                    _, box, source = selected
                    identical = same_box(row, box)
                    if identical and row.get("crop_path"):
                        crop_path = row["crop_path"]
                    else:
                        safe_role = re.sub(r"[^A-Za-z0-9_.-]+", "_", row["role"])
                        crop = CROPS / row["source"] / row["episode"] / f"{row['frame']}_{safe_role}.png"
                        crop.parent.mkdir(parents=True, exist_ok=True)
                        native_crop(img, box).save(crop)
                        crop_path = crop.relative_to(DEV).as_posix()
                    result.update(rt_box=json.dumps(rounded_box(box)), rt_src=source,
                                  rt_crop_path=crop_path, same_as_devset_crop=identical)
                    counts["detected"] += 1
                    counts["same"] += int(identical)
                writer.writerow(result)
                counts["rows"] += 1
                if counts["rows"] % 500 == 0:
                    print(sample_path.name, counts, f"elapsed={time.time() - start:.0f}s", flush=True)
        for name in totals:
            totals[name] += counts[name]
        print("wrote", output, counts, flush=True)
    print("total", totals, "unique_frames", len(detection_cache), f"elapsed={time.time() - start:.0f}s")


def projected_box(row, ep, kind, frame_path):
    """Recover the scoring box used by build_devset without inspecting image directories."""
    from build_devset import project_actor
    cache_key = (row["source"], row["episode"])
    cache = projected_box.cache.get(cache_key)
    if cache is None:
        cache = {}
        trace = {}
        for line in open(ep / "scene_trace.jsonl", encoding="utf-8"):
            if line.strip():
                record = json.loads(line)
                trace[(int(record["frame"]) if kind == "cap" else round(float(record["sim_time"]), 3))] = record
        if kind == "e4":
            telemetry = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
            frame_records = []
            used = set()
            for record in telemetry:
                frame = record.get("obs_image_frame")
                if frame is not None and int(frame) not in used:
                    used.add(int(frame))
                    t = round(float(record["sim_time"]), 3)
                    scene = trace.get(t) or trace[min(trace, key=lambda value: abs(value - t))]
                    frame_records.append((str(int(frame)).zfill(8), scene))
        else:
            frame_records = []
            for line in open(ep / "projections.jsonl", encoding="utf-8"):
                if line.strip():
                    record = json.loads(line)
                    scene = trace.get(int(record["sensor_frame"]))
                    if scene is not None:
                        frame_records.append((Path(record["frame_path"]).stem, scene))
        for frame, scene in frame_records:
            ego = next((actor for actor in scene.get("actors", []) if actor.get("role") == "ego"), None)
            if ego is None:
                continue
            boxes = {}
            for director in scene.get("directors", []):
                if (not director.get("alive", True) or director.get("null_officer") or "x" not in director
                        or not director.get("present", True)):
                    continue
                geometry = project_actor(director, ego)
                boxes[str(director.get("role"))] = geometry.get("clipped_box") or geometry.get("box")
            cache[frame] = boxes
        projected_box.cache[cache_key] = cache
    return cache[frame_path.stem][row["role"]]


projected_box.cache = {}


if __name__ == "__main__":
    main()
