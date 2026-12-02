"""Development benchmark of hosted role/gesture/target call variants (real requests, development frames only).

Each sample = one tracked person at one frame of a DEV-2 / DEV-3 development episode (tracker boxes from the stage-2
pose cache; truth from projections.jsonl, used for scoring only). Variants:
  TC6   frozen stage-2 temporal call (full frame 512 px + strip of six 288-px crops, long schema, max_tokens 2048)
  SC1   single structured call: strip of six 160-px crops + 512-px full frame, compact enum schema, max_tokens 64
  SC2   SC1 without the full frame (strip only)
Every variant is issued twice for each sample (rep 0 and 1, concurrently scheduled); a hedged request (first of two
concurrent requests) is evaluated from the same calls.

    <transfuser_ui python> c2_stage3/recog_dev/bench_calls.py --n 120 --workers 8 -> c2_stage3/recog_dev/bench/*.jsonl
"""
import argparse
import csv
import glob
import importlib.util
import json
import os
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

WS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WS / "c2_stage2" / "recog"))
_spec = importlib.util.spec_from_file_location("run_temporal", WS / "c2_stage2/recog/run_temporal.py")
rt = importlib.util.module_from_spec(_spec)
sys.modules["run_temporal"] = rt
_spec.loader.exec_module(rt)
s8 = rt.s8
SETS = {"DEV-2": WS / "c2/e1_dev2/capture_v1/DEV-2", "DEV-3": WS / "c2_stage2/capture2/capture_v2/DEV-3"}
OUT = WS / "c2_stage3/recog_dev/bench"
LOCK = threading.Lock()

SC_SCHEMA = ('Reply with ONLY this JSON, no other text: {"role":"police|flagger|civilian|none|unsure",'
             '"signal":"stop|proceed|left|right|slow|none|unsure","to_this_car":"yes|no|unsure",'
             '"facing":"toward_car|sideways|away|unsure"}')
SC_RULES = ("Definitions. role: police = uniformed police officer; flagger = road worker with vest or sign; civilian = "
            "any other person. signal (compare the crops, left = oldest, right = now): stop = hand raised beside or "
            "above the head, palm toward the viewer, held STILL across the crops; proceed = arm at shoulder height that "
            "MOVES across the body between crops (waving traffic through); left/right = arm held straight out to that "
            "side (the side as seen in the image); slow = arm moving up and down; none = arms down or no traffic "
            "signal. to_this_car = yes only if the person faces this camera's lane and signals it. facing = the "
            "person's body orientation relative to this camera. Use unsure when the person is too small to tell.")
SC1 = ("Image 1: a strip of six enlarged crops of the same person from consecutive dashcam frames over the last 1.5 s. "
       "Image 2: the current forward dashcam view of the car. " + SC_RULES + "\n" + SC_SCHEMA)
SC2 = ("The image is a strip of six enlarged crops of the same person from consecutive dashcam frames over the last "
       "1.5 s, seen from a car's forward dashcam. " + SC_RULES + "\n" + SC_SCHEMA)
PROMPTS = {"SC1": SC1, "SC2": SC2}


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0


def samples():
    rows = []
    for sname, root in SETS.items():
        for f in sorted(glob.glob(str(WS / "c2_stage2/recog/pose" / sname / "*.jsonl"))):
            ep = os.path.basename(f)[:-6]
            dd = glob.glob(str(root / "*" / ep))
            if not dd or "_R04_" in ep or "_R06_" in ep or "_R07_" in ep:   # superseded defect cells
                continue
            truth = {}
            for line in open(Path(dd[0]) / "projections.jsonl"):
                r = json.loads(line)
                truth[os.path.basename(r["frame_path"])] = r
            P = [json.loads(line) for line in open(f)]
            for i in range(30, len(P), 7):
                t = truth.get(P[i]["frame_file"])
                if not t or not P[i]["tracks"]:
                    continue
                ds = [o for o in t["objects"] if o["kind"] == "director" and o["in_image"]]
                tr = max(P[i]["tracks"], key=lambda k: (k["box"][3] - k["box"][1]))
                d = max(ds, key=lambda o: iou(o["clipped_box"], tr["box"]), default=None)
                if d is None or iou(d["clipped_box"], tr["box"]) < 0.3:
                    continue
                boxes = []
                for k in (30, 24, 18, 12, 6, 0):     # six crops 0.3 s apart (20 fps)
                    bb = [x["box"] for x in P[i - k]["tracks"] if x["track_id"] == tr["track_id"]]
                    boxes.append((P[i - k]["frame_file"], bb[0] if bb else None))
                if any(b is None for _, b in boxes):
                    continue
                t0 = truth.get(P[i - 30]["frame_file"])
                if t0 and any(o.get("actor_id") == d.get("actor_id") and o["gesture"] != d["gesture"]
                              for o in t0["objects"]):
                    continue    # gesture changed inside the window
                rows.append(dict(set=sname, episode=ep, ep_dir=dd[0], i=i, track=tr["track_id"], boxes=boxes,
                                 h=round(tr["box"][3] - tr["box"][1], 1), gesture=d["gesture"],
                                 authority=d.get("authority"), role=d.get("role"), target=d.get("target"),
                                 sim_time=t["sim_time"]))
    return rows


def band(h):
    return "<50" if h < 50 else "50-80" if h < 80 else "80-120" if h < 120 else ">=120"


def stratified(rows, n, seed):
    random.seed(seed)
    groups = {}
    for r in rows:
        auth = r["authority"] in ("police", "flagger")
        key = ((r["gesture"] if auth else "CIV_" + str(r["gesture"])), str(r["target"]), band(r["h"]))
        groups.setdefault(key, []).append(r)
    per = max(1, n // len(groups))
    out = []
    for k in sorted(groups):
        random.shuffle(groups[k])
        out += groups[k][:per]
    return out


def run_one(s, variant, rep):
    ep = Path(s["ep_dir"])
    imgs = [Image.open(ep / "frames_ego" / f).convert("RGB") for f, _ in s["boxes"]]
    cur = imgs[-1]
    if variant == "TC6":
        crops = [rt.crop_box(im, b) for im, (_, b) in zip(imgs, s["boxes"])]
        urls = [s8.client.jpeg_data_url(cur, 512), rt.url_of(rt.strip(crops))]
        t0 = time.perf_counter()
        r = s8.client.call("qwen25", rt.PROMPT_TC6, urls, timeout=90.0)
    else:
        crops = [rt.crop_box(im, b, h_out=160) for im, (_, b) in zip(imgs, s["boxes"])]
        urls = [rt.url_of(rt.strip(crops), quality=85)] + ([s8.client.jpeg_data_url(cur, 512)] if variant == "SC1" else [])
        t0 = time.perf_counter()
        r = s8.client.call("qwen25", PROMPTS[variant], urls, timeout=90.0, max_tokens=64)
    lat = time.perf_counter() - t0
    rec = {k: s[k] for k in ("set", "episode", "i", "track", "h", "gesture", "authority", "role", "target", "sim_time")}
    rec.update(variant=variant, rep=rep, status=r["status"], http_status=r.get("http_status"), latency_s=round(lat, 3),
               wall_start=round(t0, 3), content=r.get("content", ""), payload_bytes=sum(len(u) for u in urls),
               provider=r.get("provider"))
    with LOCK:
        with open(OUT / f"bench_{variant}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
    return rec["status"]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=120)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--variants", nargs="+", default=["SC1", "SC2", "TC6"])
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    S = stratified(samples(), a.n, a.seed)
    with open(OUT / "SAMPLES.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["set", "episode", "i", "track", "h", "gesture", "authority", "target"])
        for s in S:
            w.writerow([s[k] for k in ("set", "episode", "i", "track", "h", "gesture", "authority", "target")])
    print("samples", len(S), flush=True)
    jobs = [(s, v, rep) for s in S for rep in (0, 1) for v in a.variants]
    n = 0
    with ThreadPoolExecutor(a.workers) as ex:
        for st in ex.map(lambda j: run_one(*j), jobs):
            n += 1
            if n % 40 == 0:
                print(n, "/", len(jobs), flush=True)
