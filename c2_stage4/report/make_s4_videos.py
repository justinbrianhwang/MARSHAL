"""Stage-4 episode videos (observed live, replayed stream, or privileged): chase camera (left) and dash camera (right), overlay from the run's own logs.
Same layout as the stage-1 video script (c2/e3/make_videos.py, unchanged), with labels for the observed source:
the recogniser output and the selected mechanism are shown; the scenario's officer state is ground truth for the
viewer only (it is not an input of the observed controller).

    <python with imageio + PIL> c2_stage4/report/make_s4_videos.py --runs c2_stage4/e4/<run> \
        --out c2_stage4/report/videos --episodes s4_observed_pid_gs_stop_C_s301 ...
"""
import argparse
import importlib.util
import json
from pathlib import Path

import imageio.v2 as imageio
import numpy as np
from PIL import Image, ImageDraw

WS = Path(__file__).resolve().parents[2]
_s = importlib.util.spec_from_file_location("mv_s1", WS / "c2/e3/make_videos.py")
S1 = importlib.util.module_from_spec(_s)
_s.loader.exec_module(S1)

ap = argparse.ArgumentParser()
ap.add_argument("--runs", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--episodes", nargs="+", required=True)
ap.add_argument("--label", default="")
a = ap.parse_args()
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
for name in a.episodes:
    ep = Path(a.runs) / name
    row = json.load(open(ep / "c2_row.json", encoding="utf-8"))
    tel, log = S1.overlay_rows(ep)
    src = row.get("source")
    SRC = {"observed": "OBSERVED directive: dash-camera recogniser, live latency",
           "replay": "REPLAYED recognition stream of the live pilot-4 run (mechanism comparison)",
           "privileged": "PRIVILEGED directive (simulator truth), controlled reference"}.get(src, str(src))
    SRC = f"{a.label}: {SRC}" if a.label else SRC
    if row["condition"] == "A":
        SRC = "condition A: original system, no directive input"
    chase = {int(p.stem): p for p in (ep / "frames").glob("*.png")}
    dash = {int(p.stem): p for p in (ep / "frames_ego").glob("*.png")}
    frames = sorted(set(chase) & set(dash) & set(tel))
    w = imageio.get_writer(out / f"{name}.mp4", fps=20, quality=7, macro_block_size=8)
    for fr in frames:
        t = tel[fr]
        try:
            c = Image.open(chase[fr]).convert("RGB").resize((640, 360))
            d = Image.open(dash[fr]).convert("RGB").resize((640, 360))
        except OSError:
            continue
        canvas = Image.new("RGB", (1280, 464), "white")
        canvas.paste(c, (0, 0))
        canvas.paste(d, (640, 0))
        lg = log.get(round(t["sim_time"], 2), {})
        dirv = lg.get("directive") or {}
        dr = ImageDraw.Draw(canvas)
        fl = t.get("stopline_front_m")
        lines = (
            f"{row['system'].upper()}  {row['scenario']}  condition {row['condition']}  "
            f"({SRC})",
            f"t={t['sim_time']:.2f}s  v={float(t.get('ego_speed_kmh') or 0):.1f} km/h  "
            f"front-to-line={'-' if fl is None else f'{fl:.2f} m'}  recogniser output={dirv.get('obs_class') or '-'}  "
            f"accepted constraint={dirv.get("constraint") or "none"}{" [PRECAUTION: CAUTION envelope]" if dirv.get("precaution") else ""} ({dirv.get("mode") or "-"})  "
            f"mechanism={lg.get('selected') or '-'}  authority range={dirv.get('authority_range_m') or '-'} m",
            f"applied throttle={float(t.get('applied_throttle') or 0):.2f} brake={float(t.get('applied_brake') or 0):.2f} "
            f"steer={float(t.get('applied_steer') or 0):+.3f}   model output={lg.get('model_control')}",
            f"scenario officer gesture (ground truth, shown to the viewer only, not a controller input): "
            f"{t.get('officer_gesture_id')}")
        for k, ln in enumerate(lines):
            dr.text((8, 366 + 24 * k), ln, fill=(0, 0, 0))
        w.append_data(np.asarray(canvas))
    w.close()
    print("video", name, len(frames), "frames")
