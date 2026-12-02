"""Offline replay of a v7 run's processed frames through detector (+ multi-scale) and the frozen TrackerV3, to measure
track-id churn under different detector score thresholds (development diagnostic; no simulator).

Frames: the capture times the run's vision loop actually processed (`timing` records, stage vision) mapped to the saved
dash frames via strict telemetry (tick sim_time == tau -> obs_image_frame). Per variant: detections per frame, frames with
no detection, distinct track ids, reacquire / lost / new-id events in [t0, t1].

    <transfuser_ui python> c2_stage4/framework/tracker_churn_check.py <episode dir> [t0 t1]
"""
import json
import sys
from collections import Counter
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
for p in ("c2_stage3/framework", "c2_stage2/recog", "c2/recognition", "c2_stage2/framework"):
    sys.path.insert(0, str(WS / p))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from recognition_channel_v7 import MS_REGION, _iou  # noqa: E402  (same constants as the run)


def frames(ep):
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    f_of = {round(x["sim_time"], 3): x["obs_image_frame"] for x in tel if x.get("obs_image_frame") is not None}
    taus = [json.loads(l)["tau"] for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")
            if '"stage": "vision"' in l]
    return [(t, ep / "frames_ego" / f"{f_of[round(t, 3)]:08d}.png") for t in taus if round(t, 3) in f_of]


def run(ep, score, t0, t1, det, version="v3"):
    import tracker_v3
    import tracker_v4
    from PIL import Image
    tr = tracker_v4.TrackerV4() if version == "v4" else tracker_v3.TrackerV3()
    c, ids, empty, n, seq = Counter(), set(), 0, 0, []
    for tau, fp in frames(ep):
        if not fp.exists():
            continue
        img = Image.open(fp).convert("RGB")
        persons, _ = det.persons(img, min_score=score)
        x0, y0, x1, y1 = MS_REGION
        sub = img.crop(MS_REGION).resize(((x1 - x0) * 2, (y1 - y0) * 2), Image.BICUBIC)
        for s, b in det.persons(sub, min_score=score)[0]:
            bb = [b[0] / 2 + x0, b[1] / 2 + y0, b[2] / 2 + x0, b[3] / 2 + y0]
            if all(_iou(bb, q) <= 0.5 for _, q in persons):
                persons.append((s, bb))
        out, ev = tr.update_t([b for _, b in persons], img, tau)
        if t0 <= tau <= t1:
            n += 1
            empty += not persons
            ids |= {o["track_id"] for o in out}
            if len(out) == 1:
                seq.append(out[0]["track_id"])
            c.update(e["event"] for e in ev)
    return dict(tracker=version, score=score, frames=n, frames_without_detection=empty, distinct_ids=len(ids), id_switches=sum(a != b for a, b in zip(seq, seq[1:])), id_seq=seq, **c)


if __name__ == "__main__":
    import s8
    ep = Path(sys.argv[1])
    t0, t1 = (float(sys.argv[2]), float(sys.argv[3])) if len(sys.argv) > 3 else (5.0, 12.0)
    det = s8.Detector()
    for version in ("v3", "v4"):
        print(run(ep, 0.5, t0, t1, det, version), flush=True)
