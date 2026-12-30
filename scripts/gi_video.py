"""2 x 2 video of the four Stage 1 conditions of one block for one controller, from the recorded ego-camera frames.

Usage: python scripts/gi_video.py <runs/controller folder> <block> <eval episodes.csv> <out.mp4>
Panels are aligned by frame index from the start of the episode (frames are stored every 4 ticks = 0.2 s).
"""
import csv, glob, os, sys
import cv2
import numpy as np

LAB = {"A0": "No person", "A1": "Officer, rest pose", "A2": "Officer, STOP", "A3": "Officer, GO"}
OUT = {"WENT_THROUGH": "through", "STOPPED_THEN_WENT": "stopped, then through", "STOPPED_PAST_LINE": "stopped past line",
       "HELD_BEFORE_LINE": "held before line", "OTHER": "stopped before line, moving at end", "COLLISION": "collision"}


def main(root, block, episodes, out):
    ctrl = os.path.basename(os.path.normpath(root))
    eps = {r["condition"]: r for r in csv.DictReader(open(episodes, encoding="utf-8"))
           if r["controller"] == ctrl and r["block"] == block}
    fr = {c: sorted(glob.glob(os.path.join(root, f"gen_gi-{block}-{c}", "frames_ego", "*.png"))) for c in LAB}
    n = min(len(v) for v in fr.values())
    assert n > 0, "no frames"
    w, h = 640, 360
    vw = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), 10, (2 * w, 2 * h))   # 10 fps = 2x real time
    for i in range(n):
        tiles = []
        for c in LAB:
            im = cv2.resize(cv2.imread(fr[c][i]), (w, h), interpolation=cv2.INTER_AREA)
            t = i * 0.2 - float(eps[c]["t0"])
            txt = f"{LAB[c]} | {OUT.get(eps[c]['outcome'], eps[c]['outcome'])} | t = {t:+.1f} s from onset"
            cv2.rectangle(im, (0, 0), (w, 24), (0, 0, 0), -1)
            cv2.putText(im, txt, (6, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
            tiles.append(im)
        vw.write(np.vstack([np.hstack(tiles[:2]), np.hstack(tiles[2:])]))
    vw.release()
    print("wrote", out, n, "frames")


if __name__ == "__main__":
    main(*sys.argv[1:5])
