"""Offline effect of the red/blue swap (erratum E2) on the frozen temporal gesture net.

The frozen evaluation (`c2_stage4/recog/gesture_net.py eval`, runtime-view crops) is run twice with the same model
(gesture_net_dev.pt): once as written (correct RGB, as trained), once with every crop's channel order reversed after
loading (what the live channel feeds the net). Only the network input changes. The live channel's detector, pose model
and hosted call also receive swapped images; this script measures the net only.

    $PY c2_stage4/p1/colour_swap_eval.py  -> c2_stage4/p1/COLOUR_SWAP_PRED_{rgb,bgr}.csv, COLOUR_SWAP_SUMMARY.csv
Summary per split (val, test, holdout) and pixel band: n with a window, gesture accuracy (argmax), STOP recall at
p_STOP >= 0.95 among true STOP, false STOP (p_STOP >= 0.95) among true non-STOP, role accuracy.
"""
import csv
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REC = HERE.parent / "recog"
sys.path.insert(0, str(REC))
os.environ["GNET_MODEL"] = "gesture_net_dev.pt"
import gesture_net as G  # noqa: E402

BANDS = ((0, 30, "<30"), (30, 50, "30-49"), (50, 80, "50-79"), (80, 100, "80-99"), (100, 1e9, ">=100"))


def run(tag, swap):
    orig = G.load_crop
    G._cache.clear()
    if swap:
        # reverse the channel order BEFORE per-channel normalisation, as the live channel does
        from PIL import Image

        def load_bgr(p):
            im = Image.open(G.DEV / p).convert("RGB").resize((G.SIDE, G.SIDE), Image.BILINEAR)
            a = np.asarray(im, np.float32)[:, :, ::-1] / 255.0
            return ((a - G.MEAN) / G.STD).transpose(2, 0, 1).astype(np.float32)
        G.load_crop = load_bgr
    os.environ["GNET_OUT"] = str(HERE / f"COLOUR_SWAP_PRED_{tag}.csv")
    try:
        G.eval_test()
    finally:
        G.load_crop = orig


def band(h):
    try:
        h = float(h)
    except (TypeError, ValueError):
        return None
    return next((n for lo, hi, n in BANDS if lo <= h < hi), None)


def summarise():
    out = []
    for tag in ("rgb", "bgr"):
        rows = [r for r in csv.DictReader(open(HERE / f"COLOUR_SWAP_PRED_{tag}.csv", encoding="utf-8"))
                if r.get("pred_g") not in ("", "NOT_DETECTED", None)]
        for split in ("val", "test", "holdout"):
            for b in [n for _, _, n in BANDS] + ["ALL"]:
                R = [r for r in rows if r["split"] == split and (b == "ALL" or band(r.get("proj_h_px")) == b)]
                if not R:
                    continue
                stop = [r for r in R if r["truth_g"] == "STOP"]
                non = [r for r in R if r["truth_g"] != "STOP"]
                out.append(dict(input=tag, split=split, band_px=b, n=len(R),
                                gesture_acc=round(np.mean([r["pred_g"] == r["truth_g"] for r in R]), 3),
                                stop_n=len(stop),
                                stop_recall_p95=round(np.mean([float(r["p_STOP"]) >= 0.95 for r in stop]), 3) if stop else None,
                                false_stop_p95=round(np.mean([float(r["p_STOP"]) >= 0.95 for r in non]), 3) if non else None,
                                role_acc=round(np.mean([r["pred_r"] == r["truth_r"] for r in R]), 3)))
    with open(HERE / "COLOUR_SWAP_SUMMARY.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    for r in out:
        if r["band_px"] == "ALL" or r["split"] == "val":
            print(r)


if __name__ == "__main__":
    if "--summary-only" not in sys.argv:
        run("rgb", False)
        run("bgr", True)
    summarise()
