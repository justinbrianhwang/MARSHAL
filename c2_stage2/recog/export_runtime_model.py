"""Derive a runtime copy of the frozen gesture model that loads under the simulator interpreter (numpy 1.26).

    <clef python> c2_stage2/recog/export_runtime_model.py            (write the copy)
    <transfuser_ui python> c2_stage2/recog/export_runtime_model.py --check   (re-predict, compare)

The frozen pickle stores a numpy-2 random Generator used only while FITTING (feature subsampling); prediction never
touches it. The copy sets that attribute to None and nothing else. Both interpreters predict every DEV-2 + DEV-3
feature row and the class probabilities are compared (must be identical to 1e-12).
"""
import json
import pickle
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
FROZEN = HERE / "frozen" / "gesture_model.pkl"
RUNTIME = HERE / "frozen" / "gesture_model_runtime.pkl"
ROWS = HERE / "frozen" / "runtime_check_rows.npy"
REF = HERE / "frozen" / "runtime_check_proba_ref.npy"

if "--check" not in sys.argv:
    sys.path.insert(0, str(HERE))
    import gesture_temporal as g
    import hybrid
    WS = HERE.parents[1]
    d = pickle.load(open(FROZEN, "rb"))
    X = []
    for pose, cap in ((HERE / "pose/DEV-2", WS / "c2/e1_dev2/capture_v1/DEV-2"),
                      (HERE / "pose/DEV-3", WS / "c2_stage2/capture2/capture_v2/DEV-3")):
        X += [hybrid.X_of(s[0]) for s in g.samples(pose, cap)]
    X = np.array(X, float)
    np.save(ROWS, X)
    np.save(REF, d["model"].predict_proba(X))
    d["model"]._feature_subsample_rng = None
    pickle.dump(d, open(RUNTIME, "wb"))
    print("rows", len(X), "->", RUNTIME)
else:
    d = pickle.load(open(RUNTIME, "rb"))
    X, ref = np.load(ROWS), np.load(REF)
    p = d["model"].predict_proba(X)
    diff = float(np.abs(p - ref).max())
    same = bool((d["model"].classes_[p.argmax(1)] == d["model"].classes_[ref.argmax(1)]).all())
    print(json.dumps({"rows": len(X), "max_abs_proba_diff": diff, "identical_labels": same, "numpy": np.__version__}))
    assert diff < 1e-12 and same
