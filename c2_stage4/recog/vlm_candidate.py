"""Candidates 1-2: the Stage-3 structured hosted call (SC2 prompt, same model) on two crop constructions, evaluated on a
band-stratified sample of test windows (Stage-3 runs, S3E4):

  S3STRIP   the Stage-3 input: strip of 6 crops at 0.25-s spacing, each `crop_box(scale 2.5 x w, 1.6 x h, min 120 x 160
            px context) -> 160 px high` (c2_stage2/recog/run_temporal.py), as the v6 channel sends it.
  NATIVE    person-centred tight crops cut at native resolution (square, side 2.2 x box height) BEFORE any resize, then
            resized to 224 px high (upsampling cannot add detail; it only gives the model a larger view of the same
            native pixels), same 6-crop strip and prompt.
Sampling: per (pixel band x truth gesture in {STOP, PROCEED, NONE}) up to N windows (seeded), detector box available
for the last crop. Every reply, latency and status is logged; failed calls are kept as failures.

    <transfuser_ui python> c2_stage4/recog/vlm_candidate.py --n 20 -> VLM_CAND_CALLS.jsonl
"""
import argparse
import csv
import json
import random
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS = HERE.parents[1]
DEV = HERE / "devset"
for p in (str(WS / "c2_stage3" / "framework"), str(WS / "c2_stage2" / "recog"), str(WS / "c2" / "recognition"),
          str(WS / "c2_stage2" / "framework")):
    sys.path.insert(0, p)
HB = [(0, 30, "<30"), (30, 50, "30-49"), (50, 80, "50-79"), (80, 100, "80-99"), (100, 1e9, ">=100")]


def band(h):
    return next(n for lo, hi, n in HB if lo <= h < hi)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=4)
    a = ap.parse_args()
    from PIL import Image
    import run_temporal as rt
    import recognition_channel_v6 as v6
    import s8
    rows = [r for r in csv.DictReader(open(DEV / "SAMPLES_S3E4.csv", encoding="utf-8")) if r["source"] == "S3E4"]
    by = defaultdict(list)
    for r in rows:
        r["t"] = float(r["sim_time"])
        by[(r["episode"], r["role"])].append(r)
    epdir = {p.name: p for p in (WS / "c2_stage3/e4/main").glob("*/s3_*") if p.parent.name != "M6_legacy"}
    cand = defaultdict(list)
    for key, L in by.items():
        L.sort(key=lambda r: r["t"])
        for i, r in enumerate(L):
            if not r["crop_box"] or r["role"] != "officer":
                continue
            g = r["gesture"] if r["gesture"] in ("STOP", "PROCEED") else ("NONE" if r["gesture"] in ("IDLE", "NONE", "") else None)
            if g is None:
                continue
            win = []
            for k in range(5, -1, -1):
                tt = r["t"] - 0.25 * k
                c = min((x for x in L[:i + 1] if x["crop_box"]), key=lambda x: abs(x["t"] - tt))
                if abs(c["t"] - tt) <= 0.13:
                    win.append(c)
            if len(win) < 4:
                continue
            h = float(json.loads(r["crop_box"])[3]) - float(json.loads(r["crop_box"])[1])
            cand[(band(h), g)].append((r, win, h))
    rnd = random.Random(a.seed)
    jobs = []
    for k in sorted(cand):
        pick = rnd.sample(cand[k], min(a.n, len(cand[k])))
        jobs += [(k, *x) for x in pick]
    print({k: len(v) for k, v in sorted(cand.items())}, "jobs", len(jobs), flush=True)
    out = open(HERE / "VLM_CAND_CALLS.jsonl", "a", encoding="utf-8")
    lock = threading.Lock()

    def run(job):
        (b, g), r, win, h = job
        imgs = {}
        for c in win:
            if c["frame"] not in imgs:
                imgs[c["frame"]] = Image.open(epdir[r["episode"]] / "frames_ego" / f"{c['frame']}.png").convert("RGB")
        res = []
        for variant in ("S3STRIP", "NATIVE"):
            crops = []
            for c in win:
                box = json.loads(c["crop_box"])
                if variant == "S3STRIP":
                    crops.append(rt.crop_box(imgs[c["frame"]], box, h_out=160))
                else:
                    cx, cy, s = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 1.1 * (box[3] - box[1])
                    cc = imgs[c["frame"]].crop((int(cx - s), int(cy - s), int(cx + s), int(cy + s)))
                    crops.append(cc.resize((224, 224), Image.BICUBIC))
            url = rt.url_of(rt.strip(crops), quality=85)
            t0 = time.perf_counter()
            rr = None
            for attempt in range(4):
                rr = s8.client.call("qwen25", v6.PROMPTS["SC2"], [url],
                                    timeout=20.0, max_tokens=64)
                if rr.get("status") == "ok" or rr.get("http_status") not in (429, 500, 502, 503):
                    break
                time.sleep(1.0 + random.random())
            rec = dict(variant=variant, band=b, truth=g, h=round(h, 1), episode=r["episode"], t=r["t"],
                       dist_m=r["dist_m"], status=rr.get("status"), http_status=rr.get("http_status"),
                       reply=v6.parse_sc(rr.get("content")) if rr.get("status") == "ok" else None,
                       latency_s=round(time.perf_counter() - t0, 3), attempts=attempt + 1)
            res.append(rec)
        with lock:
            for rec in res:
                out.write(json.dumps(rec) + "\n")
            out.flush()

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(run, jobs))
    out.close()


if __name__ == "__main__":
    main()
