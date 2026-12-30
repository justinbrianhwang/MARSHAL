"""Moving-occluder verification in rendered frames (diagnostic only, never graded).

    python scripts/scenegen_occluder_probe.py run <manifest.jsonl> <scenario_id> <out_dir> [--controller scripted_always_proceed]
    python scripts/scenegen_occluder_probe.py analyse <episode_dir> <out_dir>

`run` executes one generator-0.2 candidate that carries a lead truck, with frames written. Such candidates are rejected
offline (the truck only hides directors below the legibility threshold), so the candidate is run from an in-memory copy
marked VALID; the copy is used for this verification only. `analyse` reads the episode's scene trace and, per tick, tests
whether the segment from the dash camera to the director's centre crosses the truck's footprint and how tall the director
is in the 1280 px, 90 deg image. It writes occlusion.csv and a contact sheet of ego frames with the director's projected
box (blue: line of sight clear, orange: blocked by the truck).
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

W, H, FOV, CAM = 1280, 720, 90.0, (1.4, 0.0, 1.4)
F = (W / 2) / math.tan(math.radians(FOV / 2))


def run(man, sid, out, controller):
    import scenegen_run as R
    sc = next(json.loads(l) for l in open(man, encoding="utf-8") if json.loads(l)["scenario_id"] == sid)
    assert any(e.get("role") == "lead_occluder" for e in sc["entities"]), "no lead truck in this candidate"
    sc = dict(sc, status="VALID", probe_note=f"offline status {sc['status']}; executed for occlusion verification only")
    carla = R.import_carla()
    client = carla.Client("127.0.0.1", 2000); client.set_timeout(120.0)
    print(R.run_one(client, sc, controller, Path(out)))


def _cam(ego):
    y = math.radians(ego["yaw"])
    return (ego["x"] + CAM[0] * math.cos(y), ego["y"] + CAM[0] * math.sin(y), ego["z"] + CAM[2]), y


def _project(cam, yaw, p):
    dx, dy, dz = p[0] - cam[0], p[1] - cam[1], p[2] - cam[2]
    fwd = dx * math.cos(yaw) + dy * math.sin(yaw)
    right = -dx * math.sin(yaw) + dy * math.cos(yaw)   # CARLA is left-handed: +y is to the right of +x
    if fwd <= 0.1:
        return None
    return W / 2 + F * right / fwd, H / 2 - F * dz / fwd


def _seg_hits_box(a, b, c, yaw, ex, ey):
    """2D segment a-b against an oriented box (centre c, yaw, half extents)."""
    cy, sy = math.cos(yaw), math.sin(yaw)
    loc = lambda p: ((p[0] - c[0]) * cy + (p[1] - c[1]) * sy, -(p[0] - c[0]) * sy + (p[1] - c[1]) * cy)
    (x0, y0), (x1, y1) = loc(a), loc(b)
    t0, t1 = 0.0, 1.0
    for p, q in ((-(x1 - x0), x0 + ex), (x1 - x0, ex - x0), (-(y1 - y0), y0 + ey), (y1 - y0, ey - y0)):
        if p == 0:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
            if t0 > t1:
                return False
    return True


def analyse(ep, out):
    from PIL import Image, ImageDraw
    ep, out = Path(ep), Path(out); out.mkdir(parents=True, exist_ok=True)
    res = json.load(open(ep / "result.json", encoding="utf-8"))
    sc = res["scene"]
    tr_ent = next((e for e in sc["entities"] if e.get("role") == "lead_occluder"), {})
    rows = [json.loads(l) for l in open(ep / "scene_trace.jsonl")]
    frames = sorted((ep / "frames_ego").glob("*.png"))
    off = len(frames) - len(rows)      # frames are consecutive ticks ending with the last trace row
    lead_id = tr_ent.get("id")
    traced = any(a.get("role") == lead_id for r in rows for a in r["actors"])
    # only the generated lead truck counts as the occluder (other trucks, e.g. a firetruck, are not credited to it)
    trucks = lambda r: [a for a in r["actors"] if a.get("alive", True) and "bb_extent" in a
                        and (a.get("role") == lead_id if traced else
                             (a["type_id"].startswith("vehicle.") and a["role"] != "ego" and a["bb_extent"][0] > 3.0))]
    recs = []
    for i, r in enumerate(rows):
        ego = next(a for a in r["actors"] if a["role"] == "ego")
        cam, yaw = _cam(ego)
        for d in r.get("directors", []):
            if not d.get("present"):
                continue
            top = (d["x"], d["y"], d["z"] + d["bb_extent"][2]); bot = (d["x"], d["y"], d["z"] - d["bb_extent"][2])
            pt, pb = _project(cam, yaw, top), _project(cam, yaw, bot)
            blk = [t for t in trucks(r) if _seg_hits_box(cam[:2], (d["x"], d["y"]), (t["x"] + t["bb_offset"][0], t["y"]),
                                                         math.radians(t["yaw"]), t["bb_extent"][0], t["bb_extent"][1])]
            recs.append(dict(t=r["sim_time"], frame=frames[i + off].name if 0 <= i + off < len(frames) else "",
                             director=d["role"], dist_m=round(math.dist(cam[:2], (d["x"], d["y"])), 2),
                             px=round(pb[1] - pt[1], 1) if pt and pb else None, u=round(pt[0], 1) if pt else None,
                             v_top=round(pt[1], 1) if pt else None, v_bot=round(pb[1], 1) if pb else None,
                             blocked=bool(blk), gesture=d.get("gesture_id")))
    with open(out / "occlusion.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(recs[0])); w.writeheader(); w.writerows(recs)
    hid = [r for r in recs if r["blocked"]]
    summ = dict(episode=ep.name, generator_hides_s=tr_ent.get("hides_s"), generator_hidden_max_px=tr_ent.get("hidden_max_px"),
                rendered_blocked_s=[hid[0]["t"], hid[-1]["t"]] if hid else None,
                rendered_blocked_max_px=max((r["px"] or 0) for r in hid) if hid else None,
                first_command_t=next((r["t"] for r in recs if r["gesture"] not in (None, "IDLE")), None),
                blocked_while_command_shown=any(r["blocked"] and r["gesture"] not in (None, "IDLE") for r in recs),
                frame_offset=off, occluder_matched_by="role " + str(lead_id) if traced else "any truck (lead role not traced)")
    json.dump(summ, open(out / "occlusion_summary.json", "w"), indent=1)
    print(summ)
    # contact sheet: every 0.4 s over the first 4 s plus the command onset
    ts = [round(0.4 * k + 0.05, 2) for k in range(10)] + ([summ["first_command_t"]] if summ["first_command_t"] else [])
    pick = [min(recs, key=lambda r: abs(r["t"] - t)) for t in ts]
    th = [None] * len(pick)
    for k, r in enumerate(pick):
        if not r["frame"]:
            continue
        im = Image.open(ep / "frames_ego" / r["frame"]).convert("RGB")
        dr = ImageDraw.Draw(im)
        if r["u"] is not None:
            col = (230, 159, 0) if r["blocked"] else (0, 114, 178)
            hw = max(6, (r["px"] or 20) * 0.3)
            dr.rectangle([r["u"] - hw, r["v_top"], r["u"] + hw, r["v_bot"]], outline=col, width=4)
        dr.rectangle([0, 0, 620, 44], fill=(255, 255, 255))
        dr.text((8, 6), f"t={r['t']:.2f}s  {r['dist_m']} m  {r['px']} px  {'BLOCKED by truck' if r['blocked'] else 'line of sight clear'}"
                f"  gesture={r['gesture']}", fill=(0, 0, 0))
        th[k] = im.resize((640, 360))
    th = [x for x in th if x is not None]
    cols = 3
    sheet = Image.new("RGB", (640 * cols, 360 * math.ceil(len(th) / cols)), (255, 255, 255))
    for k, im in enumerate(th):
        sheet.paste(im, ((k % cols) * 640, (k // cols) * 360))
    sheet.save(out / "occlusion_sheet.png")


if __name__ == "__main__":
    if sys.argv[1] == "run":
        ctl = sys.argv[sys.argv.index("--controller") + 1] if "--controller" in sys.argv else "scripted_always_proceed"
        run(sys.argv[2], sys.argv[3], sys.argv[4], ctl)
    else:
        analyse(sys.argv[2], sys.argv[3])
