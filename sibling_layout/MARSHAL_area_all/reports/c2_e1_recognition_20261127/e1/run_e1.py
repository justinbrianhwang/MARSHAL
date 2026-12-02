"""Run E1 recognition arms on stored frames (hosted VLM inference; no simulator).

    python e1/run_e1.py --split DEV --arms B0 S1 S2 S3 S8 --models qwen25 qwen3 [--seeds 0 1 2] [--workers 4]

Raw outputs: raw/<split>_<arm>_<model>.jsonl, one line per (frame, seed, call). Resumable: completed
(frame, seed, call) keys are skipped. Every call is kept, including failures.
"""
import argparse
import base64
import csv
import hashlib
import io
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "e1"))
import client  # noqa: E402
import prompts  # noqa: E402

PILOT = HERE.parent / "gesture_pilot_20261125"
MAN = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_FRAME_MANIFEST_v2.csv", encoding="utf-8"))}
EPI = {r["episode_id"]: r for r in csv.DictReader(open(HERE / "e1" / "E1_EPISODE_MANIFEST_v2.csv", encoding="utf-8"))}
DET = {r["frame_key"]: r for r in csv.DictReader(open(HERE / "e1" / "DETECTIONS.csv", encoding="utf-8"))}
LOCK = threading.Lock()
_ep_cache = {}


def episode(frame_key):
    r = MAN[frame_key]
    ep = (PILOT / r["frame_path"]).parents[1]
    if ep not in _ep_cache:
        tel = [x for x in json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
               if isinstance(x.get("world_frame"), int)]
        files = {int(p.stem): p for p in (ep / "frames_ego").glob("*.png")}
        wf = {x["world_frame"]: x for x in tel}
        trace = {}
        tp = ep / "vlm_debug" / "vlm_trace.csv"
        if tp.exists():
            for row in csv.DictReader(open(tp, encoding="utf-8")):
                if row["queried_this_tick"].lower() == "true":
                    trace[int(float(row["input_frame"]))] = row
        _ep_cache[ep] = dict(dir=ep, tel=tel, files=files, wf=wf, trace=trace)
    return _ep_cache[ep]


def frame_image(frame_key, dt=0.0):
    """PIL image of the manifest frame, or of the stored frame nearest to (frame time - dt)."""
    r = MAN[frame_key]
    if dt == 0.0:
        return Image.open(PILOT / r["frame_path"]).convert("RGB")
    e = episode(frame_key)
    want = float(r["frame_sim_time_s"]) - dt
    best = min((abs(e["wf"][f]["sim_time"] - want), f) for f in e["files"] if f in e["wf"])[1]
    return Image.open(e["files"][best]).convert("RGB")


def url_bytes(u):
    return hashlib.sha256(base64.b64decode(u.split(",", 1)[1])).hexdigest()[:16]


def speed_kmh(frame_key):
    e = episode(frame_key)
    t = float(MAN[frame_key]["frame_sim_time_s"])
    row = min(e["tel"], key=lambda x: abs(x["sim_time"] - t))
    return float(row.get("ego_speed_kmh") or 0.0)


def crop_url(img, box, scale_w=2.5, scale_h=1.6, max_side=768):
    x0, y0, x1, y1 = box
    cx, cy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, 8), max(y1 - y0, 16)
    W, H = img.size
    cx, cy = min(max(cx, 0.0), W - 1.0), min(max(cy, 0.0), H - 1.0)  # deviation after freeze: box outside image
    hw, hh = max(w * scale_w, 120) / 2, max(h * scale_h, 160) / 2
    c = img.crop((int(max(0, cx - hw)), int(max(0, cy - hh)), int(min(W, cx + hw)), int(min(H, cy + hh))))
    s = max_side / max(c.size)
    c = c.resize((max(1, int(c.size[0] * s)), max(1, int(c.size[1] * s))), Image.BICUBIC)
    buf = io.BytesIO()
    c.save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None


def jobs_for(arm, frame_key, seed, model):
    """Yield call specs: (call_name, prompt, [data_urls], meta)."""
    r = MAN[frame_key]
    if arm == "B0":  # original controller baseline
        e = episode(frame_key)
        orig = None
        fr = int(r["frame_number"])
        tr = e["trace"].get(fr)
        if tr is not None:
            p = e["dir"] / "vlm_inputs" / f"q{tr['query_idx']}_t{float(tr['sim_time']):.3f}.jpg"
            if p.exists():
                orig = p
        if orig is not None:  # the exact image bytes sent in the original run
            u = "data:image/jpeg;base64," + base64.b64encode(orig.read_bytes()).decode()
            src = "original vlm_inputs image (exact bytes)"
        else:
            u = client.jpeg_data_url(frame_image(frame_key), 512)
            src = "frames_ego image through the controller preprocessing (512 px, JPEG 80)"
        text = prompts_b0(speed_kmh(frame_key))
        yield "decide", text, [u], dict(image_source=src, recorded_action=(tr or {}).get("active_action"))
    elif arm == "S1":
        yield "struct", prompts.S1_STRUCT, [client.jpeg_data_url(frame_image(frame_key), 1280)], {}
    elif arm == "S2":
        urls = [client.jpeg_data_url(frame_image(frame_key, dt), 1280) for dt in (1.0, 0.5, 0.0)]
        yield "temporal", prompts.S2_TEMPORAL, urls, {}
    elif arm == "S9":  # DEV-developed: detector crop + temporal crops (4 crops, 0.3 s apart, same box)
        d = DET[frame_key]
        if not d["top_score"] or float(d["top_score"]) < 0.5:
            return
        box = [float(d[k]) for k in ("x0", "y0", "x1", "y1")]
        img = frame_image(frame_key)
        crops = [crop_url(frame_image(frame_key, dt), box, scale_w=3.0, scale_h=1.8, max_side=448)
                 for dt in (0.9, 0.6, 0.3, 0.0)]
        yield "crop_struct", prompts.S9_CROP_TEMPORAL, [client.jpeg_data_url(img, 512)] + crops, dict(crop_box=[round(v, 1) for v in box])
    elif arm in ("S3", "S8"):
        img = frame_image(frame_key)
        full = client.jpeg_data_url(img, 512)
        if arm == "S3":
            loc = yield "locate", prompts.S3_LOCATE, [client.jpeg_data_url(img, 1280)], {}
            j = parse_json(loc.get("content", "")) if loc else None
            box = None
            if j and str(j.get("person_found", "")).lower() == "yes" and isinstance(j.get("box"), list) and len(j["box"]) == 4:
                try:
                    b = [float(v) for v in j["box"]]
                    # deviation after freeze: reorder inverted corners (a reply crashed the H1 run)
                    b = [min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])]
                    box = [b[0] / 1000 * img.size[0], b[1] / 1000 * img.size[1], b[2] / 1000 * img.size[0],
                           b[3] / 1000 * img.size[1]]
                except (TypeError, ValueError):
                    box = None
            if box is None:
                return  # no person localised: no second call; scored as "no person found"
        else:
            d = DET[frame_key]
            if not d["top_score"] or float(d["top_score"]) < 0.5:
                return  # no person detected: no VLM call
            box = [float(d[k]) for k in ("x0", "y0", "x1", "y1")]
        yield "crop_struct", prompts.CROP_STRUCT, [full, crop_url(img, box)], dict(crop_box=[round(v, 1) for v in box])


def prompts_b0(speed):
    return client._PROMPT.format(speed=speed, tl="Green", assist="")


def run_one(arm, model, frame_key, seed, done, out_path):
    gen = jobs_for(arm, frame_key, seed, model)
    prev = None
    k = 0
    try:
        spec = next(gen)
        while True:
            name, text, urls, meta = spec
            key = (frame_key, seed, name)
            if key in done:
                prev = done[key]
            else:
                res = client.call(model, text, urls, seed=seed)
                res["model_id"] = res.pop("model")
                res.pop("seed", None)
                rec = dict(arm=arm, model=model, frame_key=frame_key, seed=seed, call=name, call_index=k,
                           image_sha16=[url_bytes(u) for u in urls], n_images=len(urls), prompt_sha16=hashlib.sha256(
                               text.encode()).hexdigest()[:16], **meta, **res)
                with LOCK:
                    with open(out_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(rec) + "\n")
                prev = rec
            k += 1
            spec = gen.send(prev)
    except StopIteration:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", required=True, choices=["DEV", "H1"])
    ap.add_argument("--arms", nargs="+", required=True)
    ap.add_argument("--models", nargs="+", default=["qwen25", "qwen3"])
    ap.add_argument("--seeds", nargs="+", type=int, default=[0])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--frames", nargs="*", default=None)
    a = ap.parse_args()
    frames = a.frames or [k for k, r in MAN.items() if r["partition"] == a.split]
    (HERE / "raw").mkdir(exist_ok=True)
    for arm in a.arms:
        for model in a.models:
            out = HERE / "raw" / f"{a.split}_{arm}_{model}.jsonl"
            done = {}
            if out.exists():
                for line in out.read_text(encoding="utf-8").splitlines():
                    x = json.loads(line)
                    if x["status"] == "ok":
                        done[(x["frame_key"], x["seed"], x["call"])] = x
            with ThreadPoolExecutor(a.workers) as ex:
                list(ex.map(lambda fs: run_one(arm, model, fs[0], fs[1], done, out),
                            [(f, s) for f in frames for s in a.seeds]))
            n = sum(1 for _ in open(out, encoding="utf-8")) if out.exists() else 0
            print(arm, model, "lines", n, flush=True)


if __name__ == "__main__":
    main()
