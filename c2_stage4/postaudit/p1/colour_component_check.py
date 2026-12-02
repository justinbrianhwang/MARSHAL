"""Same-frame check of the colour-order defect (erratum E2) per component: person detector and pose.

    $PY      c2_stage4/postaudit/p1/colour_component_check.py det    # runner env: detector, both orders
    $POSE_PY c2_stage4/postaudit/p1/colour_component_check.py pose   # pose env: MediaPipe pose, both orders

Frames: the stored dash-camera frames (frames_ego/*.png, written by the simulator's own encoder, i.e. the exact RGB
image the camera callback delivered) of the frozen replication D4 gs_stop and gs_occlusion episodes, seed 301, all
three systems; every 10th frame from 4 s to 17 s (officer visible and signalling). Each frame is evaluated as RGB
(correct) and with red and blue swapped (what every reported run fed the components).

det  : persons with score >= 0.5 per order; boxes matched across orders at IoU >= 0.5; the officer is the
       highest-scoring person in the RGB order.  -> COLOUR_DET.csv
pose : MediaPipe pose (complexity 1, static, the runtime crop of pose_tracks.py) on the RGB-order officer box, in both
       orders: landmarks found, mean visibility, mean wrist/elbow/shoulder displacement in pixels.  -> COLOUR_POSE.csv
The temporal gesture net was compared on the same question earlier (p1/COLOUR_SWAP_*). The hosted-call image is built
from the same swapped PIL image; its effect needs a credential and was not measured.
"""
import csv
import json
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[3]
OUT = WS / "c2_stage4/postaudit/p1"
EPS = [WS / f"c2_stage4/e4/rep/D4/s4_observed_{s}_{sc}_C_s301" for s in ("pid", "neat", "vlm")
       for sc in ("gs_stop", "gs_occlusion")]


def frames():
    out = []
    for ep in EPS:
        tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
        want = {x["obs_image_frame"] for x in tel if 4.0 <= x["sim_time"] <= 17.0}
        pngs = sorted(p for p in (ep / "frames_ego").glob("*.png") if int(p.stem) in want)
        out += [(ep.name, p) for p in pngs[::10]]
    return out


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def det():
    sys.path.insert(0, str(WS / "c2" / "recognition"))
    import s8
    from PIL import Image
    d = s8.Detector()
    rows = []
    for name, p in frames():
        rgb = Image.open(p).convert("RGB")
        bgr = Image.fromarray(__import__("numpy").asarray(rgb)[:, :, ::-1].copy())
        a, _ = d.persons(rgb, min_score=0.5)
        b, _ = d.persons(bgr, min_score=0.5)
        top = a[0] if a else None
        m = max((iou(top[1], x[1]) for x in b), default=0.0) if top else None
        mb = next((x for x in b if top and iou(top[1], x[1]) >= 0.5), None)
        rows.append(dict(episode=name, frame=p.stem, persons_rgb=len(a), persons_swapped=len(b),
                         officer_score_rgb=round(top[0], 3) if top else None,
                         officer_found_swapped=mb is not None, officer_iou=None if m is None else round(m, 3),
                         officer_score_swapped=round(mb[0], 3) if mb else None,
                         officer_box=json.dumps([round(v, 1) for v in top[1]]) if top else None))
    write("COLOUR_DET.csv", rows)
    t = [r for r in rows if r["officer_score_rgb"] is not None]
    print(f"frames {len(rows)}; officer detected RGB {len(t)}; also found swapped {sum(r['officer_found_swapped'] for r in t)};"
          f" persons RGB {sum(r['persons_rgb'] for r in rows)} swapped {sum(r['persons_swapped'] for r in rows)};"
          f" mean score RGB {sum(r['officer_score_rgb'] for r in t)/max(1,len(t)):.3f} swapped "
          f"{sum(r['officer_score_swapped'] or 0 for r in t if r['officer_found_swapped'])/max(1,sum(r['officer_found_swapped'] for r in t)):.3f}")


def pose():
    import importlib.util
    import numpy as np
    from PIL import Image
    spec = importlib.util.spec_from_file_location("pose_tracks", WS / "c2_stage2/recog/pose_tracks.py")
    pt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pt)
    runner = pt.PoseRunner()
    det_rows = list(csv.DictReader(open(OUT / "COLOUR_DET.csv", encoding="utf-8")))
    ep_dir = {e.name: e for e in EPS}
    rows = []
    for r in det_rows:
        if not r["officer_box"]:
            continue
        box = json.loads(r["officer_box"])
        rgb = Image.open(ep_dir[r["episode"]] / "frames_ego" / f"{r['frame']}.png").convert("RGB")
        bgr = Image.fromarray(np.asarray(rgb)[:, :, ::-1].copy())
        pa, _, _ = runner.run(rgb, box)
        pb, _, _ = runner.run(bgr, box)
        keys = [k for k in (pa or {}) if k[2:] in ("wr", "el", "sh")]   # wrists, elbows, shoulders
        disp = [((pa[k][0] - pb[k][0]) ** 2 + (pa[k][1] - pb[k][1]) ** 2) ** 0.5 for k in keys] if pa and pb else []
        rows.append(dict(episode=r["episode"], frame=r["frame"], box_h=round(box[3] - box[1], 1),
                         pose_rgb=pa is not None, pose_swapped=pb is not None,
                         vis_rgb=round(sum(v[2] for v in pa.values()) / len(pa), 3) if pa else None,
                         vis_swapped=round(sum(v[2] for v in pb.values()) / len(pb), 3) if pb else None,
                         arm_landmark_disp_px=round(sum(disp) / len(disp), 2) if disp else None))
    write("COLOUR_POSE.csv", rows)
    both = [r for r in rows if r["pose_rgb"] and r["pose_swapped"]]
    d = sorted(r["arm_landmark_disp_px"] for r in both)
    print(f"officer crops {len(rows)}; pose RGB {sum(r['pose_rgb'] for r in rows)} swapped "
          f"{sum(r['pose_swapped'] for r in rows)}; arm-landmark displacement px median "
          f"{d[len(d)//2] if d else None} p90 {d[int(0.9*(len(d)-1))] if d else None} (n={len(d)})")


def write(name, rows):
    with open(OUT / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    {"det": det, "pose": pose}[sys.argv[1]]()
