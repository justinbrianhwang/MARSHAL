"""Person detection with a locally cached COCO RetinaNet (no download) for the detector-assisted arm S8.

    <python with torch+torchvision> e1/detect.py   -> e1/DETECTIONS.csv

Weights are loaded from the existing torch hub cache file by path; the model is built with weights=None so that no
download can be triggered.
"""
import csv
import sys
import time
from pathlib import Path

import torch
from PIL import Image
from torchvision.models.detection import retinanet_resnet50_fpn_v2
from torchvision.transforms.functional import to_tensor

HERE = Path(__file__).resolve().parents[1]
PILOT = HERE.parent / "gesture_pilot_20261125"
WEIGHTS = Path.home() / ".cache/torch/hub/checkpoints/retinanet_resnet50_fpn_v2_coco-5905b1c5.pth"
PERSON = 1  # COCO category id
dev = "cuda" if torch.cuda.is_available() else "cpu"
m = retinanet_resnet50_fpn_v2(weights=None, weights_backbone=None)
m.load_state_dict(torch.load(WEIGHTS, map_location="cpu"))
m.eval().to(dev)
rows = list(csv.DictReader(open(HERE / "e1" / "E1_FRAME_MANIFEST_v2.csv", encoding="utf-8")))
out = []
with torch.no_grad():
    for r in rows:
        img = Image.open(PILOT / r["frame_path"]).convert("RGB")
        t0 = time.perf_counter()
        pred = m([to_tensor(img).to(dev)])[0]
        lat = time.perf_counter() - t0
        keep = [(float(s), [float(v) for v in b]) for b, l, s in zip(pred["boxes"], pred["labels"], pred["scores"])
                if int(l) == PERSON and float(s) >= 0.3]
        keep.sort(key=lambda x: -x[0])
        best = keep[0] if keep else (None, [None] * 4)
        out.append(dict(frame_key=r["frame_key"], n_person_ge_0_3=len(keep), n_person_ge_0_5=sum(s >= 0.5 for s, _ in keep),
                        top_score=None if best[0] is None else round(best[0], 3),
                        x0=None if best[0] is None else round(best[1][0], 1), y0=None if best[0] is None else round(best[1][1], 1),
                        x1=None if best[0] is None else round(best[1][2], 1), y1=None if best[0] is None else round(best[1][3], 1),
                        latency_s=round(lat, 4), device=dev))
with open(HERE / "e1" / "DETECTIONS.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
print(len(out), "frames;", sum(o["top_score"] is not None and o["top_score"] >= 0.5 for o in out), "with a person >= 0.5;",
      "median latency", sorted(o["latency_s"] for o in out)[len(out) // 2], dev, file=sys.stdout)
