"""Re-grade generated-scene episodes whose ground_truth.officer_transform was recorded before the director's first
simulated frame (CARLA 1.0 reports (0, 0, 0)), with the director pose of the episode's own first scene_trace row.

    python scripts/scenegen_regrade_director_pose.py <runs_root> <shadow_root> <out_csv>

The original episodes are not modified: <shadow_root>/<controller>/<episode>/ holds hard links to every original file
except result.json, which is a copy with officer_transform replaced (and the original value kept under
ground_truth.officer_transform_recorded). The shadow root is then graded with scripts/scenegen_eval.py unchanged.
"""
import json
import os
import subprocess
import sys


def first_director_pose(trace: str):
    with open(trace, encoding="utf-8") as f:
        row = json.loads(f.readline() or "{}")
    o = next((d for d in row.get("directors") or [] if d.get("role") == "officer" and "x" in d), None)
    return None if o is None else dict(x=o["x"], y=o["y"], z=o["z"], yaw=o["yaw"])


def main():
    runs, shadow, out_csv = sys.argv[1:4]
    n = changed = 0
    for ctl in sorted(os.listdir(runs)):
        cd = os.path.join(runs, ctl)
        if not os.path.isdir(cd) or ctl.startswith("_"):
            continue
        for ep in sorted(os.listdir(cd)):
            src = os.path.join(cd, ep)
            if not os.path.exists(os.path.join(src, "result.json")):
                continue
            dst = os.path.join(shadow, ctl, ep)
            os.makedirs(dst, exist_ok=True)
            for f in os.listdir(src):
                if f == "result.json" or os.path.isdir(os.path.join(src, f)):
                    continue
                if not os.path.exists(os.path.join(dst, f)):
                    os.link(os.path.join(src, f), os.path.join(dst, f))
            d = json.load(open(os.path.join(src, "result.json"), encoding="utf-8"))
            gt = (d.get("result") or {}).get("ground_truth") or {}
            pose = first_director_pose(os.path.join(src, "scene_trace.jsonl")) if os.path.exists(os.path.join(src, "scene_trace.jsonl")) else None
            if gt and pose is not None:
                gt["officer_transform_recorded"] = gt.get("officer_transform")
                gt["officer_transform"] = pose
                changed += gt["officer_transform_recorded"] != pose
            json.dump(d, open(os.path.join(dst, "result.json"), "w", encoding="utf-8"), indent=1, default=str)
            n += 1
    print("episodes", n, "director pose replaced", changed, flush=True)
    here = os.path.dirname(os.path.abspath(__file__))
    sys.exit(subprocess.call([sys.executable, os.path.join(here, "scenegen_eval.py"), shadow, out_csv]))


if __name__ == "__main__":
    main()
