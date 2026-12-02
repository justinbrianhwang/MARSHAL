"""Representative E3 driving videos: chase-camera (left) and dash-camera (right) frames side by side, with an overlay
of time, speed, front-to-line distance, directive state and the applied control from the run's own logs.

    <python with imageio + PIL> c2/e3/make_videos.py --runs c2/e3/runs --out c2/e3/results/videos \
        --episodes e3_pid_gs_stop_C_s0 e3_pid_gs_stop_D_s0 ...
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import imageio.v2 as imageio
import numpy as np
from PIL import Image, ImageDraw


def overlay_rows(ep: Path):
    tel = {int(t["world_frame"]): t for t in json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
           if t.get("world_frame") is not None}
    log = {}
    for line in open(ep / "c2_intervention" / "intervention_log.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if "t" in r:
            log[round(r["t"], 2)] = r
    return tel, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--episodes", nargs="+", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in a.episodes:
        ep = Path(a.runs) / name
        row = json.load(open(ep / "c2_row.json", encoding="utf-8"))
        tel, log = overlay_rows(ep)
        chase = {int(p.stem): p for p in (ep / "frames").glob("*.png")}
        dash = {int(p.stem): p for p in (ep / "frames_ego").glob("*.png")}
        frames = sorted(set(chase) & set(dash) & set(tel))
        w = imageio.get_writer(out / f"{name}.mp4", fps=20, quality=7, macro_block_size=8)
        for fr in frames:
            t = tel[fr]
            try:
                c = Image.open(chase[fr]).convert("RGB").resize((640, 360))
                d = Image.open(dash[fr]).convert("RGB").resize((640, 360))
            except OSError:          # a frame still being written when the run ended: skipped
                continue
            canvas = Image.new("RGB", (1280, 440), "white")
            canvas.paste(c, (0, 0))
            canvas.paste(d, (640, 0))
            lg = log.get(round(t["sim_time"], 2), {})
            dr = ImageDraw.Draw(canvas)
            dirv = (lg.get("directive") or {})
            line1 = (f"{row['system'].upper()}  {row['scenario']}  condition {row['condition']}"
                     f"{'  (privileged controlled directive)' if row['condition'] != 'A' else ''}")
            fl = t.get("stopline_front_m")
            line2 = (f"t={t['sim_time']:.2f}s  v={float(t.get('ego_speed_kmh') or 0):.1f} km/h  "
                     f"front-to-line={'-' if fl is None else f'{fl:.2f} m'}  officer={t.get('officer_gesture_id')}  "
                     f"constraint={dirv.get('constraint') or 'none'} ({dirv.get('mode') or '-'})")
            line3 = (f"applied throttle={float(t.get('applied_throttle') or 0):.2f} brake={float(t.get('applied_brake') or 0):.2f} "
                     f"steer={float(t.get('applied_steer') or 0):+.3f}   model output={lg.get('model_control')}")
            for k, ln in enumerate((line1, line2, line3)):
                dr.text((8, 366 + 24 * k), ln, fill=(0, 0, 0))
            w.append_data(np.asarray(canvas))
        w.close()
        print("video", name, len(frames), "frames")


if __name__ == "__main__":
    main()
