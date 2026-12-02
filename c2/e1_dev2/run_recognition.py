"""E1 development recognition on DEV-2 / ID-PILOT frames: S8-multi (primary) and B0 (original baseline).

    <python with torch> c2/e1_dev2/run_recognition.py --set DEV-2 --models qwen25 qwen3 --arms S8M B0

S8M  frozen S8 method applied to EVERY detected person (score >= 0.5, up to 3 largest boxes per frame): detector
     crop + structured schema; one record per (frame, box). Inputs: the image only.
B0   the original benchmark controller prompt on the full frame (512 px). PRIVILEGED as in E1: its prompt carries the
     traffic-light state and ego speed, read here from the scoring trace for this arm only.
Records every raw reply with wall-clock request start/end, latency and the detector box/score/latency. Resumable:
records are appended to raw/<set>_<arm>_<model>.jsonl and finished keys are skipped.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "recognition"))
import s8  # noqa: E402

CAP = HERE / "capture_v1"
OUT = HERE / "recognition"
LOCK = threading.Lock()


def b0_context(frame_path):
    """Speed (km/h) and traffic-light state at the frame, from the scoring trace (B0 only, privileged)."""
    ep = (CAP / frame_path).parents[1]
    frame = int(Path(frame_path).stem)
    best = None
    with open(ep / "scene_trace.jsonl", encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r.get("frame") == frame:
                best = r
                break
    if best is None:
        return 0.0, "unknown"
    ego = next((a for a in best.get("actors", []) if a.get("role") == "ego"), {})
    tl = (best.get("traffic_light") or {}).get("state") or "unknown"
    return float(ego.get("speed_mps") or 0.0) * 3.6, str(tl)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    ap.add_argument("--models", nargs="+", default=["qwen25", "qwen3"])
    ap.add_argument("--arms", nargs="+", default=["S8M", "B0"])
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    frames = [r["frame_path"] for r in csv.DictReader(open(CAP / f"recognition_frames_{a.set}.csv", encoding="utf-8"))]
    det = s8.Detector()
    boxes = {}
    det_lat = {}
    for fp in frames:                                   # detector pass (local, timed)
        img = Image.open(CAP / fp).convert("RGB")
        persons, lat = det.persons(img, min_score=0.5)
        persons = sorted(persons, key=lambda p: -(p[1][3] - p[1][1]))[:3]
        boxes[fp], det_lat[fp] = persons, lat
    jobs = []
    for arm in a.arms:
        for m in a.models:
            path = OUT / f"{a.set}_{arm}_{m}.jsonl"
            done = set()
            if path.exists():
                for line in open(path, encoding="utf-8"):
                    r = json.loads(line)
                    if r.get("status") == "ok":
                        done.add((r["frame_path"], r.get("box_index", 0)))
            for fp in frames:
                if arm == "B0":
                    if (fp, 0) not in done:
                        jobs.append((arm, m, fp, 0, path))
                else:
                    for i in range(max(1, len(boxes[fp]))):
                        if (fp, i) not in done:
                            jobs.append((arm, m, fp, i, path))
    print(len(jobs), "calls", flush=True)

    def work(j):
        arm, m, fp, i, path = j
        img = Image.open(CAP / fp).convert("RGB")
        if arm == "B0":
            spd, tl = b0_context(fp)
            text = s8.client._PROMPT.format(speed=spd, tl=tl, assist="")
            r = s8.client.call(m, text, [s8.client.jpeg_data_url(img, 512)], seed=a.seed)
            dec = s8.client._parse_decision(r.get("content", "")) if r["status"] == "ok" else {}
            rec = dict(arm=arm, model=m, seed=a.seed, frame_path=fp, box_index=0, privileged_prompt=True,
                       prompt_speed_kmh=round(spd, 2), prompt_tl=tl, status=r["status"], http_status=r.get("http_status"),
                       error=r.get("error", ""), content=r.get("content", ""), latency_s=r["latency_s"],
                       wall_start=r["wall_start"], wall_end=r["wall_end"], action=dec.get("action"), who=dec.get("who"))
        else:
            ps = boxes[fp]
            if ps:
                score, box = ps[i]
                rec = s8.recognise(det, img, m, seed=a.seed, box=box, det_score=score, det_latency=det_lat[fp])
            else:
                rec = s8.recognise(det, img, m, seed=a.seed, box=None, det_score=None, det_latency=det_lat[fp])
                rec["det_box"] = None
            rec.update(arm=arm, frame_path=fp, box_index=i, n_boxes=len(ps))
        with LOCK:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")

    t0 = time.time()
    with ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, jobs))
    print("done in", round(time.time() - t0), "s", flush=True)


if __name__ == "__main__":
    main()
