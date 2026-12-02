"""Temporal recognition arms on the sampled recognition frames (development sets). Inputs: images only.

    <python with PIL> c2_stage2/recog/run_temporal.py --set DEV-2 --arms TC6 TF4 --model qwen25 \
        --capture-root c2/e1_dev2/capture_v1 --pose-dir c2_stage2/recog/pose/DEV-2 --out c2_stage2/recog/raw

TC6  detector-assisted temporal crops: the current full frame + a strip of six crops of the same tracked person
     (image-only tracker) at 0.3 s spacing over the last 1.5 s (oldest left). One request per tracked person in the
     current frame (detector score >= 0.5, up to 3 largest), structured schema, frozen directive rule.
TF4  temporal full frames: four full dash frames at 0.5 s spacing over the last 1.5 s, no detector crop; one
     request per frame (the largest current box is attached to the record for scoring association only).
Records: same fields as the stage-1 S8M records (raw reply, wall start/end, latency) + the frame indices used.
Resumable (keys already answered ok are skipped). HTTP 429 is retried with backoff (attempts recorded).
"""
from __future__ import annotations

import argparse
import base64
import csv
import importlib.util
import io
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

WS = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("s8", WS / "c2/recognition/s8.py")
s8 = importlib.util.module_from_spec(spec)
sys.modules["s8"] = s8
spec.loader.exec_module(s8)
LOCK = threading.Lock()

SCHEMA = """Reply with ONLY one JSON object and nothing else:
{"person_visible": "yes|no|uncertain",
 "person_role": "traffic_police_officer|flagger|civilian|none|uncertain",
 "arm_pose": "arm_raised_palm_toward_car|arm_beckoning_or_sweeping|arm_pointing_to_side|arms_down|uncertain|not_applicable",
 "gesture_meaning": "stop|proceed|slow|turn|none|uncertain|not_applicable",
 "directed_at_this_car": "yes|no|uncertain|not_applicable",
 "confidence": <number from 0 to 1>,
 "evidence": "<at most 15 words>"}"""
RULES = ("Rules: describe only what is visible. person_role is about the person's appearance (uniform, vest, "
         "equipment). arm_pose is the physical arm position and movement. gesture_meaning is what that gesture asks a "
         "driver to do. directed_at_this_car is whether the person faces and signals the lane of this car. If the "
         "person is too small or unclear, use \"uncertain\". If nobody is visible, use person_visible \"no\" and "
         "\"not_applicable\" for the gesture fields.")
PROMPT_TC6 = ("The first image is the current forward dashcam view of a car. The second image is a strip of six "
              "enlarged crops of the same person from consecutive dashcam frames over the last 1.5 seconds (left = "
              "oldest, right = now). Compare the crops to judge whether the arm is held still or moving. Determine "
              "whether this person is directing traffic, and what they signal.\n" + RULES + "\n" + SCHEMA)
PROMPT_TF4 = ("The four images are consecutive forward dashcam views of a car over the last 1.5 seconds (first = "
              "oldest, last = now). Compare the images to judge whether any person's arm is held still or moving. "
              "Determine whether a person is directing traffic, and what they signal.\n" + RULES + "\n" + SCHEMA)


def url_of(img, quality=90):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def crop_box(img, box, scale_w=2.5, scale_h=1.6, h_out=288):
    x0, y0, x1, y1 = box
    cx, cy, w, h = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, 8), max(y1 - y0, 16)
    W, H = img.size
    hw, hh = max(w * scale_w, 120) / 2, max(h * scale_h, 160) / 2
    c = img.crop((int(max(0, cx - hw)), int(max(0, cy - hh)), int(min(W, cx + hw)), int(min(H, cy + hh))))
    s = h_out / max(1, c.size[1])
    return c.resize((max(1, int(c.size[0] * s)), h_out), Image.BICUBIC)


def strip(crops):
    W = sum(c.size[0] for c in crops) + 6 * (len(crops) - 1)
    out = Image.new("RGB", (W, crops[0].size[1]), (255, 255, 255))
    x = 0
    for c in crops:
        out.paste(c, (x, 0))
        x += c.size[0] + 6
    if out.size[0] > 1536:
        s = 1536 / out.size[0]
        out = out.resize((1536, max(1, int(out.size[1] * s))), Image.BICUBIC)
    return out


def call_retry(model, text, urls, seed):
    for attempt in range(6):
        r = s8.client.call(model, text, urls, seed=seed, timeout=90.0)
        if r["status"] == "ok" or r.get("http_status") not in (429, 502, 503):
            r["attempts"] = attempt + 1
            return r
        time.sleep(4 * (attempt + 1))
    r["attempts"] = 6
    return r


def fields(rec, r):
    j = s8.parse_json(r.get("content", "")) if r["status"] == "ok" else None
    n = s8._norm
    rec.update(status=r["status"], http_status=r.get("http_status"), error=r.get("error", ""), called=True,
               content=r.get("content", ""), latency_s=r["latency_s"], wall_start=r["wall_start"],
               wall_end=r["wall_end"], provider=r.get("provider"), attempts=r.get("attempts"),
               p_person=n((j or {}).get("person_visible")), p_role=n((j or {}).get("person_role")),
               p_pose=n((j or {}).get("arm_pose")), p_meaning=n((j or {}).get("gesture_meaning")),
               p_target=n((j or {}).get("directed_at_this_car")), p_conf=(j or {}).get("confidence"),
               p_directive=s8.directive_of(j) if r["status"] == "ok" else "FAIL")
    rec["e2_class"] = s8.to_e2_class(rec)
    return rec


def load_episode(cap, pose_dir, ep_rel):
    """frame files (sorted) and per-frame tracks from the pose jsonl (image-derived)."""
    ep = cap / ep_rel
    files = sorted(p.name for p in (ep / "frames_ego").glob("*.png"))
    tracks = {}
    pj = pose_dir / f"{ep.name}.jsonl"
    for line in open(pj, encoding="utf-8"):
        r = json.loads(line)
        tracks[r["frame_file"]] = r["tracks"]
    return files, tracks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    ap.add_argument("--arms", nargs="+", default=["TC6", "TF4"])
    ap.add_argument("--model", default="qwen25")
    ap.add_argument("--capture-root", required=True)
    ap.add_argument("--pose-dir", required=True)
    ap.add_argument("--frames-csv", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    cap, pose_dir, out = Path(a.capture_root), Path(a.pose_dir), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    fcsv = Path(a.frames_csv) if a.frames_csv else cap / f"recognition_frames_{a.set}.csv"
    frames = [r["frame_path"].replace("\\", "/") for r in csv.DictReader(open(fcsv, encoding="utf-8"))]
    eps = {}
    jobs = []
    for arm in a.arms:
        path = out / f"{a.set}_{arm}_{a.model}.jsonl"
        done = set()
        if path.exists():
            for line in open(path, encoding="utf-8"):
                r = json.loads(line)
                if r.get("status") == "ok":
                    done.add((r["frame_path"], r.get("box_index", 0)))
        for fp in frames:
            ep_rel = str(Path(fp).parents[1].as_posix())
            if ep_rel not in eps:
                eps[ep_rel] = load_episode(cap, pose_dir, ep_rel)
            files, tracks = eps[ep_rel]
            name = Path(fp).name
            if name not in files:
                continue
            i = files.index(name)
            cur = sorted([t for t in tracks.get(name, []) if t["score"] >= 0.5],
                         key=lambda t: -(t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1]))[:3]
            if arm == "TC6":
                for bi, t in enumerate(cur):
                    if (fp, bi) not in done:
                        jobs.append((arm, path, fp, ep_rel, i, bi, t, len(cur)))
                if not cur and (fp, 0) not in done:
                    jobs.append((arm, path, fp, ep_rel, i, 0, None, 0))
            else:
                if (fp, 0) not in done:
                    jobs.append((arm, path, fp, ep_rel, i, 0, cur[0] if cur else None, len(cur)))
    print("jobs", len(jobs), flush=True)

    def work(job):
        arm, path, fp, ep_rel, i, bi, t, nb = job
        files, tracks = eps[ep_rel]
        ep = cap / ep_rel
        img = Image.open(ep / "frames_ego" / files[i]).convert("RGB")
        rec = dict(model=a.model, seed=a.seed, arm=arm, frame_path=fp, box_index=bi, n_boxes=nb,
                   det_score=t["score"] if t else None, det_box=t["box"] if t else None, det_latency_s=None)
        if arm == "TC6":
            if t is None:      # no person: no request (as frozen S8)
                rec.update(status="ok", called=False, content="", latency_s=0.0, p_person="no", p_role="none",
                           p_pose="not_applicable", p_meaning="not_applicable", p_target="not_applicable",
                           p_conf=None, p_directive="NONE")
                rec["e2_class"] = s8.to_e2_class(rec)
            else:
                crops, used = [], []
                for k in range(5, -1, -1):
                    j = i - 6 * k
                    box = None
                    for jj in (j, j - 1, j + 1, j - 2, j + 2):
                        if 0 <= jj <= i and jj < len(files):
                            m = [x for x in tracks.get(files[jj], []) if x["track_id"] == t["track_id"]]
                            if m:
                                box, j = m[0]["box"], jj
                                break
                    if box is None:
                        continue
                    crops.append(crop_box(img if j == i else Image.open(ep / "frames_ego" / files[j]).convert("RGB"), box))
                    used.append(j)
                rec["frames_used"] = used
                urls = [s8.client.jpeg_data_url(img, 512), url_of(strip(crops))]
                fields(rec, call_retry(a.model, PROMPT_TC6, urls, a.seed))
        else:
            used = [max(0, i - 10 * k) for k in (3, 2, 1, 0)]
            rec["frames_used"] = used
            urls = [s8.client.jpeg_data_url(Image.open(ep / "frames_ego" / files[j]).convert("RGB"), 640) for j in used]
            fields(rec, call_retry(a.model, PROMPT_TF4, urls, a.seed))
        with LOCK:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        return rec["status"]

    n = 0
    with ThreadPoolExecutor(a.workers) as ex:
        for st in ex.map(work, jobs):
            n += 1
            if n % 50 == 0:
                print(n, "/", len(jobs), flush=True)


if __name__ == "__main__":
    main()
