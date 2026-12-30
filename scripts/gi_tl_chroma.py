"""Colour of the lamp boxes per signal state, in each image space (after gi_tl_probe.py analyze).

    python scripts/gi_tl_chroma.py <probe dir>   -> tl_chroma.csv, tl_chroma_summary.csv

For every lamp box (the projected box plus one pixel) and state: the largest green excess G - max(R, B) and red excess
R - max(G, B) of any pixel, and the same for the Off frame. A state counts as "distinguishable from Off" in a box when its
own colour excess is at least MARGIN levels above the Off frame's in that box. MARGIN is one above the largest such difference found
in boxes of the same size placed on background next to the lamps (between-frame noise) in any probe run.
"""
import csv, json, math, sys
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gi_frames, gi_tl_probe as T

MARGIN = 20      # one above the largest background difference found in any probe run (19, three Stage 1 stations)

def excess(a):
    a = a.astype(np.int16).reshape(-1, 3)
    return dict(g=int((a[:, 1] - np.maximum(a[:, 0], a[:, 2])).max()), r=int((a[:, 0] - np.maximum(a[:, 1], a[:, 2])).max()),
                y=int((np.minimum(a[:, 0], a[:, 1]) - a[:, 2]).max()))

def main(d):
    d = Path(d); cap = json.load(open(d / "capture.json")); specs = cap["specs"]
    rows = [r for r in cap["rows"] if "error" not in r]; out = []
    spaces = [("ego", "ego", "raw 1280x720"), ("ego", "ego512", "resized 512x288"), ("aim_rgb", "aim_input", "AIM input 256x256"),
              ("interfuser_rgb", "if_raw", "InterFuser camera 800x600"), ("interfuser_rgb", "if_input", "InterFuser input 224x224")]
    for k in sorted({(r["station"], r["dist"]) for r in rows}):
        g = {r["state_set"]: r for r in rows if (r["station"], r["dist"]) == k}
        for camname, space, label in spaces:
            sp = specs[camname]; im = {}
            for s, r in g.items():
                pre, m = gi_frames.to_space(Image.open(d / "frames" / r["files"][camname]).convert("RGB"), space)
                im[s] = np.asarray(pre)
            sx, sy, ox, oy = m; H, W = im["Off"].shape[:2]
            for bi, b in enumerate(g["Off"]["light_boxes"]):
                pts = [T.project(c, g["Off"]["cam_tf"][camname], sp["w"], sp["h"], sp["fov"]) for c in T.box_corners(b)]
                if any(p is None for p in pts):
                    continue
                us, vs = [p[0] * sx + ox for p in pts], [p[1] * sy + oy for p in pts]
                w, h = max(us) - min(us), max(vs) - min(vs)
                a0, a1, b0, b1 = int(math.floor(min(us))) - 1, int(math.ceil(max(us))) + 2, int(math.floor(min(vs))) - 1, int(math.ceil(max(vs))) + 2
                if a0 < 0 or b0 < 0 or a1 > W or b1 > H:
                    out.append(dict(station=k[0], dist=k[1], space=label, box=bi, in_image=False, width_px=round(w, 2), height_px=round(h, 2))); continue
                row = dict(station=k[0], dist=k[1], space=label, box=bi, in_image=True, lamp_m=round(sum(q[2] for q in pts) / len(pts), 1), width_px=round(w, 2), height_px=round(h, 2))
                off = excess(im["Off"][b0:b1, a0:a1])
                # the same box shifted sideways by three box widths: background, for the noise level between frames
                s0 = a0 + 3 * (a1 - a0); noise = 0
                for s in T.STATES:
                    e = excess(im[s][b0:b1, a0:a1])
                    row.update({f"{s}_green": e["g"], f"{s}_red": e["r"], f"{s}_yellow": e["y"]})
                    if s0 + (a1 - a0) <= W and s != "Off":
                        n, n0 = excess(im[s][b0:b1, s0:s0 + a1 - a0]), excess(im["Off"][b0:b1, s0:s0 + a1 - a0])
                        noise = max(noise, abs(n["g"] - n0["g"]), abs(n["r"] - n0["r"]), abs(n["y"] - n0["y"]))
                row.update(green_gain=row["Green_green"] - off["g"], red_gain=row["Red_red"] - off["r"], yellow_gain=row["Yellow_yellow"] - off["y"],
                           green_vs_red=row["Green_green"] - row["Red_green"], red_vs_green=row["Red_red"] - row["Green_red"], background_noise=noise)
                out.append(row)
    cols = []
    for r in out:
        cols += [c for c in r if c not in cols]
    w = csv.DictWriter(open(d / "tl_chroma.csv", "w", newline="", encoding="utf-8"), fieldnames=cols); w.writeheader(); w.writerows(out)
    ok = [r for r in out if r["in_image"]]
    noise = int(max(r["background_noise"] for r in ok))
    margin = MARGIN
    summ = []
    for key in sorted({(r["station"], r["dist"], r["space"]) for r in out}, key=lambda t: (t[0], -t[1], t[2])):
        rr = [r for r in ok if (r["station"], r["dist"], r["space"]) == key]
        if not rr:
            summ.append(dict(station=key[0], dist=key[1], space=key[2], boxes_in_image=0)); continue
        best = lambda f: max(r[f] for r in rr)
        summ.append(dict(station=key[0], dist=key[1], space=key[2], boxes_in_image=len(rr), lamp_m=rr[0]["lamp_m"], lamp_width_px=rr[0]["width_px"],
                         lamp_height_px=rr[0]["height_px"], green_gain=best("green_gain"), red_gain=best("red_gain"), yellow_gain=best("yellow_gain"),
                         green_vs_red=best("green_vs_red"), red_vs_green=best("red_vs_green"), margin=margin,
                         green_distinct=best("green_gain") >= margin, red_distinct=best("red_gain") >= margin, yellow_distinct=best("yellow_gain") >= margin,
                         green_red_distinct=any(r["green_vs_red"] >= margin and r["red_vs_green"] >= margin for r in rr)))   # in the same head
    cols = []
    for r in summ:
        cols += [c for c in r if c not in cols]
    w = csv.DictWriter(open(d / "tl_chroma_summary.csv", "w", newline="", encoding="utf-8"), fieldnames=cols); w.writeheader(); w.writerows(summ)
    print("margin", margin, "largest background difference in this run", noise, "rows", len(summ))
    for r in summ:
        if r["boxes_in_image"]:
            print(f"{r['station']:15s} d{int(r['dist']):02d} {r['space']:26s} lamp {r['lamp_m']:5.1f} m {r['lamp_width_px']:5.1f}x{r['lamp_height_px']:5.1f}px  gain G{r['green_gain']:4d} R{r['red_gain']:4d} Y{r['yellow_gain']:4d}  G/R {r['green_vs_red']:4d}/{r['red_vs_green']:4d}  distinct G{int(r['green_distinct'])} R{int(r['red_distinct'])} Y{int(r['yellow_distinct'])} GR{int(r['green_red_distinct'])}")

if __name__ == "__main__":
    main(sys.argv[1])
