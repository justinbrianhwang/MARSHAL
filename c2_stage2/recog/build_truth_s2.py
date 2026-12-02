"""Stage-1-format frame manifests (scoring only) for the stage-2 capture sets, from every VALID episode.

    python c2_stage2/recog/build_truth_s2.py --cap c2_stage2/capture2/capture_v2 --set DEV-3 --out c2_stage2/recog/truth

Same rule as c2/e1_dev2/build_frame_manifest.py: samples at 1.0 + 0.5 k s over the horizon, primary = director with
role 'officer', secondary = the first other director. Writes frame_manifest_SET.csv (with truth, scoring only) and
recognition_frames_SET.csv (frame paths only, recogniser input list).
"""
import argparse
import csv
import json
from pathlib import Path

FIELDS = ["frame_path", "set", "cell_id", "episode_id", "sim_time",
          "truth_primary_gesture", "truth_primary_authority", "truth_primary_authorized", "truth_primary_target",
          "truth_primary_in_image", "truth_primary_pixel_height", "truth_secondary_gesture",
          "truth_secondary_authority", "truth_secondary_authorized", "truth_secondary_target",
          "truth_secondary_in_image", "truth_secondary_pixel_height"]


def _t(o):
    return ["", "", "", "", "", ""] if o is None else [o.get("gesture", ""), o.get("authority", ""),
                                                       o.get("authorized", ""), o.get("target", ""),
                                                       o.get("in_image", False), o.get("pixel_height", 0.0)]


ap = argparse.ArgumentParser()
ap.add_argument("--cap", required=True)
ap.add_argument("--set", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
cap, out = Path(a.cap), Path(a.out)
out.mkdir(parents=True, exist_ok=True)
rows = []
for ep in sorted(p for p in (cap / a.set).glob("*/*") if p.is_dir() and "attempt" not in p.name):
    v = ep / "validity.json"
    if not v.exists() or not json.loads(v.read_text(encoding="utf-8")).get("valid"):
        continue
    recs = [json.loads(l) for l in open(ep / "projections.jsonl", encoding="utf-8") if l.strip()]
    horizon = max(float(r["sim_time"]) for r in recs)
    used = set()
    k = 0
    while 1.0 + 0.5 * k <= horizon - 0.5 + 1e-9:
        tt = 1.0 + 0.5 * k
        k += 1
        i, r = min(((i, r) for i, r in enumerate(recs) if i not in used), key=lambda x: abs(float(x[1]["sim_time"]) - tt))
        used.add(i)
        ds = [o for o in r["objects"] if o["kind"] == "director"]
        p = next((o for o in ds if o["role"] == "officer"), None)
        s = next((o for o in ds if o is not p), None)
        rows.append(dict(zip(FIELDS, [(Path(a.set) / ep.parent.name / ep.name / r["frame_path"]).as_posix(), a.set,
                                      ep.parent.name, ep.name, r["sim_time"], *_t(p), *_t(s)])))
with open(out / f"frame_manifest_{a.set}.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=FIELDS)
    w.writeheader()
    w.writerows(rows)
with open(out / f"recognition_frames_{a.set}.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["frame_path"])
    w.writerows([[r["frame_path"]] for r in rows])
print(a.set, len(rows), "frames,", len({r["episode_id"] for r in rows}), "episodes")
