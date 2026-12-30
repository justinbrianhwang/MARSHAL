"""Representative media of generated-scene episodes: a captioned chase-camera MP4 (10 fps, 960x540) and dash-camera
screenshots at the command, 3 s later, the release (if any) and the end.

    python scripts/scenegen_media.py <out_dir> <episode_dir> [<episode_dir> ...]
"""
import json
import os
import sys

import imageio.v2 as imageio
from PIL import Image, ImageDraw


def events(d):
    ev = json.load(open(os.path.join(d, "events.json"), encoding="utf-8"))
    return ev if isinstance(ev, list) else ev.get("events", ev)


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    for d in sys.argv[2:]:
        d = d.rstrip("/\\")
        name = os.path.basename(d)
        ctl = os.path.basename(os.path.dirname(d))
        rj = json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))
        sc = rj["scene"]
        ev = events(d)
        dirs = [e.get("payload") or {} for e in ev if e.get("name") == "gs_directive_event"]
        cmds = [e.get("payload") or {} for e in ev if e.get("name") == "gen_command_event"]
        title = (f"{sc['scenario_id']}  {sc['cell']}  motifs {'+'.join(map(str, sc['motif_set']))}  "
                 f"D{sc['levels']['D']} S{sc['levels']['S']} C{sc['levels']['C']}  expected {'>'.join(p['action'] for p in sc['expected']['phases'])}")
        tel = json.load(open(os.path.join(d, "strict_telemetry.json"), encoding="utf-8"))["telemetry"]
        f0 = tel[0]["world_frame"] - round(tel[0]["sim_time"] / 0.05)          # world frame of sim_time 0
        for cam, sub in (("frames", "chase"), ("frames_ego", "ego")):
            fd = os.path.join(d, cam)
            if not os.path.isdir(fd):
                continue
            fr = sorted(os.listdir(fd))                   # files are named by CARLA world frame
            t_of = lambda i: (int(fr[i][:-4]) - f0) * 0.05
            if sub == "chase":
                w = imageio.get_writer(os.path.join(out, f"{ctl}_{name}.mp4"), fps=10, codec="libx264", quality=7)
                for i in range(0, len(fr), 2):
                    im = Image.open(os.path.join(fd, fr[i])).convert("RGB").resize((960, 544))
                    dr = ImageDraw.Draw(im)
                    t = t_of(i)
                    now = [f"{c['id']}:{c['gesture']}" for c in cmds if c["sim_time"] <= t]
                    ob = [f"{x['gesture']}" for x in dirs if x["effective_t"] <= t]
                    dr.rectangle([0, 0, 960, 44], fill=(0, 0, 0))
                    dr.text((6, 3), title[:150], fill=(255, 255, 255))
                    dr.text((6, 23), f"t={t:5.2f}s  controller={ctl}  commands: {', '.join(now[-3:]) or '-'}  obligation: {ob[-1] if ob else '-'}",
                            fill=(255, 220, 120))
                    w.append_data(__import__("numpy").asarray(im))
                w.close()
            else:
                trig = next((c["sim_time"] for c in cmds), None)
                rel = next((x["effective_t"] for x in dirs if x["gesture"] == "PROCEED"), None)
                for tag, t in (("command", trig), ("command+3s", trig + 3 if trig is not None else None), ("release", rel),
                               ("end", t_of(len(fr) - 1))):
                    if t is None:
                        continue
                    i = min(range(len(fr)), key=lambda k: abs(t_of(k) - t))
                    Image.open(os.path.join(fd, fr[i])).convert("RGB").save(os.path.join(out, f"{ctl}_{name}_{tag}.png"))
        print("media", ctl, name)


if __name__ == "__main__":
    main()
