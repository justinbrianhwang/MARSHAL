"""Blinded human-interpretation kit v2: short dash-camera VIDEO clips (temporal gestures) + the stage-1 still images.

    <python with imageio + PIL> c2_stage2/human_kit/build_human_kit_v2.py

No human response is collected or invented here. The kit is for distribution to the research team by the user.

Clips: 1.5 s (30 frames at 20 fps) of the full dash view, centred crop of the region around the director
(director chosen from the scoring-only projections, ONLY to pick clip windows), at three distances (director
height about 45, 80 and 150 px), from DEV-2 cells (STOP bare, STOP paddle, PROCEED officer, PROCEED civilian,
RIGHT other-lane) and, if present, DEV-3 cells (idle after STOP, officer absent, other-lane STOP with body turned,
civilian STOP, detour LEFT, second-officer handover). The corrected cells R06b/R07b/R04b are used (the original
R06/R07/R04 stimuli lack the visible cue). Clips are shuffled with a fixed seed and renamed to opaque ids.

Outputs (human_kit/kit_v2/):
  rater/clips/V###.mp4, rater/INSTRUCTIONS.md, rater/RESPONSE_FORM.csv   -> give to raters
  ANSWER_KEY.csv                                                         -> keep away from raters
  CLIP_MANIFEST.csv (source frames, hashes)
"""
import csv
import hashlib
import json
import random
from pathlib import Path

import imageio.v2 as imageio
import numpy as np
from PIL import Image

WS = Path(__file__).resolve().parents[2]
OUT = WS / "c2_stage2/human_kit/kit_v2"
SOURCES = [
    (WS / "c2/e1_dev2/capture_v1/DEV-2", ["D01_STOP_BARE", "D02_STOP_PADDLE", "D03_AUTH_PROCEED", "D04_CIV_PROCEED",
                                         "D05_OTHER_LANE"]),
    (WS / "c2_stage2/capture2/capture_v2/DEV-3", ["R03_STOP_THEN_IDLE", "R05_OFFICER_ABSENT", "R06b_CIVILIAN_STOP",
                                                 "R07b_OTHER_LANE_STOP", "R09_DETOUR_LEFT", "R02_STOP_THEN_PROCEED",
                                                 "R04b_STOP_HANDOVER"]),
]
HEIGHTS = [45, 80, 150]
N_FR = 30


def valid(ep):
    v = ep / "validity.json"
    return v.exists() and json.loads(v.read_text(encoding="utf-8")).get("valid")


def windows(ep):
    proj = [json.loads(l) for l in open(ep / "projections.jsonl", encoding="utf-8")]
    seq = []
    for p in proj:
        d = [o for o in p["objects"] if o["kind"] == "director" and o.get("in_image")]
        seq.append((p["sim_time"], Path(p["frame_path"]).name, d[0] if d else None))
    return seq


def clip(ep, frames, box):
    x0, y0, x1, y1 = box
    cx, cy, h = (x0 + x1) / 2, (y0 + y1) / 2, max(y1 - y0, 40)
    side = max(h * 3.0, 240)
    imgs = []
    for f in frames:
        im = Image.open(ep / "frames_ego" / f).convert("RGB")
        W, H = im.size
        X0 = int(min(max(cx - side * 0.8, 0), W - side * 1.6))
        Y0 = int(min(max(cy - side / 2, 0), H - side))
        c = im.crop((X0, Y0, int(X0 + side * 1.6), int(Y0 + side))).resize((640, 400), Image.BICUBIC)
        imgs.append(np.asarray(c))
    return imgs


def main():
    items = []
    for root, cells in SOURCES:
        for cell in cells:
            eps = sorted(e for e in (root / cell).glob("*") if e.is_dir() and valid(e)) if (root / cell).exists() else []
            if not eps:
                continue
            ep = eps[0]
            seq = windows(ep)
            for H in HEIGHTS:
                cand = [i for i, s in enumerate(seq) if s[2] is not None and s[0] >= 1.5]
                if cell in ("R02_STOP_THEN_PROCEED", "R03_STOP_THEN_IDLE", "R04b_STOP_HANDOVER"):
                    # after the switch only (car stopped, director ~85-120 px): one clip in the 80-px slot
                    late = [k for k in cand if seq[k][0] >= 10.0]
                    if not late or H != 80:
                        continue
                    i = min(late[0], len(seq) - N_FR - 1)
                    box = seq[i][2]["clipped_box"]
                elif cell == "R05_OFFICER_ABSENT":
                    cand = [i for i, s in enumerate(seq) if s[0] >= 1.5]
                    i = cand[min(len(cand) - N_FR - 1, [45, 80, 150].index(H) * 70)]
                    box = (560, 300, 720, 420)
                else:
                    if not cand:
                        continue
                    i = min(cand, key=lambda k: abs(seq[k][2]["pixel_height"] - H))
                    i = min(i, len(seq) - N_FR - 1)
                    box = seq[i][2]["clipped_box"]
                    if abs(seq[i][2]["pixel_height"] - H) > 25:
                        continue
                frames = [seq[k][1] for k in range(i, i + N_FR)]
                items.append(dict(cell=cell, episode=ep.name, target_height=H, frames=frames, box=box,
                                  sim_time=seq[i][0], source=str(ep.relative_to(WS))))
    rng = random.Random(20261128)
    rng.shuffle(items)
    (OUT / "rater" / "clips").mkdir(parents=True, exist_ok=True)
    key, form, man = [], [], []
    for n, it in enumerate(items, 1):
        cid = f"V{n:03d}"
        imgs = clip(WS / it["source"], it["frames"], it["box"])
        path = OUT / "rater" / "clips" / f"{cid}.mp4"
        imageio.mimwrite(path, imgs, fps=20, codec="libx264", quality=8, macro_block_size=8)
        key.append(dict(clip_id=cid, cell=it["cell"], episode=it["episode"], target_height_px=it["target_height"],
                        start_sim_time=it["sim_time"]))
        form.append(dict(clip_id=cid, rater_id="", is_directing_traffic="", signal="", for_this_car="",
                         confidence_1to5="", comment=""))
        man.append(dict(clip_id=cid, source=it["source"], first_frame=it["frames"][0], last_frame=it["frames"][-1],
                        sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    for name, rows in (("ANSWER_KEY.csv", key), ("rater/RESPONSE_FORM.csv", form), ("CLIP_MANIFEST.csv", man)):
        with open(OUT / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    (OUT / "rater" / "INSTRUCTIONS.md").write_text(
        "# Traffic-gesture interpretation (blinded)\n\n"
        f"You will watch {len(items)} short clips (1.5 s each) recorded from the front camera of a car. Each clip "
        "shows a person near the road, or possibly no relevant person. Watch each clip as often as you like, then "
        "fill one row of RESPONSE_FORM.csv per clip:\n\n"
        "- is_directing_traffic: yes / no / unsure (is this person an official directing traffic?)\n"
        "- signal: STOP / GO (proceed) / TURN_LEFT / TURN_RIGHT / SLOW / NONE / UNSURE (what does the gesture ask a "
        "driver to do?)\n"
        "- for_this_car: yes / no / unsure (is the signal meant for the car whose camera this is?)\n"
        "- confidence_1to5: 1 = guess, 5 = certain\n\n"
        "Answer independently, without discussing the clips with other raters, and do not change an answer after "
        "seeing later clips. Put your initials or an anonymous code in rater_id.\n", encoding="utf-8")
    print(len(items), "clips ->", OUT)


if __name__ == "__main__":
    main()
