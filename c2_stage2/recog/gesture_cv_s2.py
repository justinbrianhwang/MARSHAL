"""Development-only CV of the learned pose-temporal gesture model on DEV-2 + DEV-3 (4 folds by episode index, both
sets pooled; labels from the scoring-only projections). Per-class, per-height-band recall -> gesture_cv/GESTURE_CV.csv.

    <python with sklearn> c2_stage2/recog/gesture_cv_s2.py
"""
import collections
import csv
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
WS = HERE.parents[1]
sys.path.insert(0, str(HERE))
import gesture_temporal as g  # noqa: E402
import hybrid  # noqa: E402

SETS = [("DEV-2", HERE / "pose/DEV-2", WS / "c2/e1_dev2/capture_v1/DEV-2"),
        ("DEV-3", HERE / "pose/DEV-3", WS / "c2_stage2/capture2/capture_v2/DEV-3")]
CLASSES = ("STOP", "PROCEED", "DETOUR_RIGHT", "DETOUR_LEFT", "NONE")
BANDS = [(0, 60), (60, 80), (80, 100), (100, 150), (150, 1e9)]

S = []
for name, pose, cap in SETS:
    S += [(name,) + s for s in g.samples(pose, cap) if s[1] in CLASSES]
X = np.array([hybrid.X_of(s[1]) for s in S], float)
y = np.array([s[2] for s in S])
fold = np.array([hybrid.fold_of(s[4]) for s in S])
pred = np.empty(len(y), object)
for k in range(4):
    pred[fold == k] = hybrid.train([s[1:] for s, f in zip(S, fold) if f != k]).predict(X[fold == k])
rows = []
for gt in CLASSES:
    for lo, hi in BANDS:
        idx = [i for i in range(len(y)) if y[i] == gt and lo <= (X[i, 0] if X[i, 0] == X[i, 0] else 0) < hi]
        if not idx:
            continue
        c = collections.Counter(pred[idx])
        rows.append(dict(truth=gt, height_px=f"{lo}-{hi if hi < 1e9 else 'inf'}", n=len(idx),
                         recall=round(c[gt] / len(idx), 3),
                         **{f"pred_{k}": round(c[k] / len(idx), 3) for k in CLASSES}))
out = HERE / "gesture_cv"
out.mkdir(exist_ok=True)
with open(out / "GESTURE_CV.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
for r in rows:
    print(r)
