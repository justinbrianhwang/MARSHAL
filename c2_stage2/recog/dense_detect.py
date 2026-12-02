"""Dense person detection on every dash-camera frame of a capture set (images only; no scoring files are opened).

    <python with torch> c2_stage2/recog/dense_detect.py <capture_root> <set> <out_dir>
Writes <out_dir>/<episode>.csv with frame_file, score, x0, y0, x1, y1 (score >= 0.3) and latency per frame.
"""
import csv, importlib.util, sys, time
from pathlib import Path
from PIL import Image

WS = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("s8", WS / "c2/recognition/s8.py")
s8 = importlib.util.module_from_spec(spec); spec.loader.exec_module(s8)

root, setname, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
det = s8.Detector()
eps = sorted(p.parent for p in (root / setname).glob("*/*/frames_ego"))
for i, ep in enumerate(eps):
    dst = out / f"{ep.name}.csv"
    if dst.exists():
        continue
    tmp = dst.with_suffix(".part")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["frame_file", "score", "x0", "y0", "x1", "y1", "det_latency_s"])
        for f in sorted((ep / "frames_ego").glob("*.png")):
            try:
                im = Image.open(f).convert("RGB")
            except OSError:
                continue
            ps, lat = det.persons(im, min_score=0.3)
            if not ps:
                w.writerow([f.name, "", "", "", "", "", round(lat, 4)])
            for s, b in ps:
                w.writerow([f.name, round(s, 4), *[round(v, 1) for v in b], round(lat, 4)])
    tmp.replace(dst)
    print(f"{i+1}/{len(eps)} {ep.name}", flush=True)
