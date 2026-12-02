"""Tracker-only rerun (images + dense detections; no pose) with a different lost-track lifetime, for the S3 identity
experiment. Output has the pose-file format without poses, so occlusion_continuity.py reads it unchanged.

    <python with PIL+numpy> c2_stage2/recog/tracker_only.py --cap <root> --set DEV-3 --cells R01_OCC_REID \
        --det <dense det dir> --t-lost 60 --out <dir>
"""
import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pose_tracks import _tracker  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--cap", required=True)
ap.add_argument("--set", required=True)
ap.add_argument("--cells", nargs="+", required=True)
ap.add_argument("--det", required=True)
ap.add_argument("--t-lost", type=int, required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
for cell in a.cells:
    for ep in sorted(p for p in (Path(a.cap) / a.set / cell).glob("*") if p.is_dir() and "attempt" not in p.name):
        dets = defaultdict(list)
        for r in csv.DictReader(open(Path(a.det) / f"{ep.name}.csv", encoding="utf-8")):
            if r["score"] and float(r["score"]) >= 0.5:
                dets[r["frame_file"]].append([float(r[k]) for k in ("x0", "y0", "x1", "y1")])
        trk = _tracker()(t_lost=a.t_lost)
        with open(out / f"{ep.name}.jsonl", "w", encoding="utf-8") as fh:
            for i, f in enumerate(sorted((ep / "frames_ego").glob("*.png"))):
                tracks, events = trk.update(dets.get(f.name, []), Image.open(f).convert("RGB"))
                fh.write(json.dumps({"frame_file": f.name, "i": i, "alias_events": events,
                                     "tracks": [{"track_id": t["track_id"], "box": t["box"]} for t in tracks]}) + "\n")
        print(ep.name, "done", flush=True)
