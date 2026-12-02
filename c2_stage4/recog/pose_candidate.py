"""Candidate 6: pose-assisted recognition at every size (the frozen Stage-2/3 pose-window gesture model WITHOUT its
h_min = 80 px gate), evaluated on the same test samples as the other candidates.

    step 1 (mediapipe env):  <naruto python> c2_stage4/recog/pose_candidate.py poses  -> devset/POSES_S3E4.jsonl
    step 2 (sklearn env):    <transfuser_ui python> c2_stage4/recog/pose_candidate.py classify -> POSE_CAND_PRED.csv

Operational inputs: the frame and the detector box of the sample (devset `crop_box`, i.e. the detector box matched to
the director); the pose runner is the frozen one (c2_stage2/recog/pose_tracks.PoseRunner). Window features use the
poses of the same director over the last 1.0 s at the devset sampling (0.1-0.25 s), as the runtime does over its
processed frames. Truth columns are copied for scoring only.
"""
import csv
import glob
import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS = HERE.parents[1]
DEV = HERE / "devset"
sys.path.insert(0, str(WS / "c2_stage2" / "recog"))


def test_rows():
    rows = list(csv.DictReader(open(DEV / "SAMPLES_S3E4.csv", encoding="utf-8")))
    return [r for r in rows if r["crop_box"] and r["source"] == "S3E4"]


def poses():
    from PIL import Image
    import pose_tracks
    pr = pose_tracks.PoseRunner()
    epdir = {Path(p).name: Path(p) for p in glob.glob(str(WS / "c2_stage3/e4/main/*/s3_*")) if "M6_legacy" not in p}
    out = DEV / "POSES_S3E4.jsonl"
    done = set()
    if out.exists():
        done = {(d["episode"], d["frame"], d["role"]) for d in map(json.loads, open(out, encoding="utf-8"))}
    with open(out, "a", encoding="utf-8") as fh:
        for r in test_rows():
            k = (r["episode"], r["frame"], r["role"])
            if k in done:
                continue
            img = Image.open(epdir[r["episode"]] / "frames_ego" / f"{r['frame']}.png").convert("RGB")
            pose, world, lat = pr.run(img, json.loads(r["crop_box"]))
            fh.write(json.dumps({"episode": r["episode"], "frame": r["frame"], "role": r["role"], "t": float(r["sim_time"]),
                                 "box": json.loads(r["crop_box"]), "pose": pose, "world": world, "lat": lat}) + "\n")


def classify():
    import numpy as np
    import gesture_temporal as gt
    gm = pickle.load(open(WS / "c2_stage2/recog/frozen/gesture_model_runtime.pkl", "rb"))
    P = defaultdict(list)
    for d in map(json.loads, open(DEV / "POSES_S3E4.jsonl", encoding="utf-8")):
        P[(d["episode"], d["role"])].append(d)
    pred = {}
    for key, L in P.items():
        L.sort(key=lambda d: d["t"])
        for i, d in enumerate(L):
            hist = [(x["t"], x["pose"], x["box"]) for x in L[:i + 1] if d["t"] - x["t"] <= 1.0 + 1e-6]
            f = gt.window_features(hist)
            if "sdx" not in f:
                g = "NO_POSE"
            else:
                g = str(gm["model"].predict(np.array([[f.get(k, np.nan) for k in gm["keys"]]], float))[0])
            pred[(d["episode"], d["frame"], d["role"])] = (g, d["pose"] is not None)
    rows = [r for r in csv.DictReader(open(DEV / "SAMPLES_S3E4.csv", encoding="utf-8")) if r["source"] == "S3E4"]
    with open(HERE / "POSE_CAND_PRED.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["episode", "frame", "role", "sim_time", "gesture", "dist_m", "proj_h_px", "det_h", "pose_found",
                    "pred_pose_model", "h_min_gate_px"])
        for r in rows:
            g, found = pred.get((r["episode"], r["frame"], r["role"]), ("NOT_DETECTED", False))
            w.writerow([r["episode"], r["frame"], r["role"], r["sim_time"], r["gesture"], r["dist_m"], r["proj_h_px"],
                        r["det_full_h"] or r["det_ms_h"], found, g, gm["h_min"]])


if __name__ == "__main__":
    {"poses": poses, "classify": classify}[sys.argv[1]]()
