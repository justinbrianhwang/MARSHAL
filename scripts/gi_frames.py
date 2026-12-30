"""Rendered-frame validation of matched conditions (sensor probe episodes).

    python scripts/gi_frames.py <probe_runs_root>/<controller> <out_dir> [--base A1] [--crops]

Input: episodes run with `gi_run.py run --probe` by a controller that drives the same path in every condition
(scripted_always_proceed). Each has frames_ego/ (1280x720, FOV 90), probe_aim_rgb/ (400x300, FOV 100),
probe_interfuser_rgb/ (800x600, FOV 100), tick_index.csv (sim_time, simulator frame) and scene_trace.jsonl.

For every block and every condition it compares the frame of the condition with the frame of the base condition taken
at the same episode time, in five image spaces:
  ego            the 1280x720 ego camera (the input a camera-language model is given before its own resizing)
  ego512         the same frame resized to 512x288 (vlm_model.py: longest side 512)
  aim_input      AIM's network input: centre crop 256x256 of the 400x300 camera (_legacy_vision_common.scale_and_crop_rgb)
  if_input       InterFuser's front input: resize to 341x256, centre crop 224x224 (interfuser_model._make_rgb_transform)
  if_raw         the 800x600 InterFuser front camera before the transform
Per comparison: mean absolute difference (0-255) over the whole frame, inside the person region and outside it; the
share of pixels outside the region that differ by more than 10; block SSIM (8x8 blocks, grey); the person's projected
height in pixels; the number of pixels in the person region that differ by more than 20 ("changed pixels").
The person region is the projected bounding box of the person widened by 0.9 m on each side and 0.4 m above
(arm reach), from the scene trace. Times are relative to the trigger of the block.

Output: <out_dir>/frame_pairs.csv, <out_dir>/person_size.csv and, with --crops, <out_dir>/crops/*.png.
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys

import numpy as np
from PIL import Image

REL_T = [-2.0, -1.0, 0.5, 1.0, 1.5, 2.0, 2.5]
PERSON_H = 1.94          # 2 x bb_extent z of the police walker (scene trace)
ARM_M, HEAD_M = 0.9, 0.4


def cam(space):
    """(folder, width, height, horizontal FOV deg, x forward of the ego centre, z, transform)"""
    if space in ("ego", "ego512"):
        return "frames_ego", 1280, 720, 90.0, 1.4, 1.4
    if space == "aim_input":
        return "probe_aim_rgb", 400, 300, 100.0, 1.3, 2.3
    return "probe_interfuser_rgb", 800, 600, 100.0, 1.3, 2.3


def to_space(img: Image.Image, space: str):
    """The image in `space` and the map from source pixels to it: (x scale, y scale, x offset, y offset)."""
    if space in ("ego", "if_raw"):
        return img, (1.0, 1.0, 0.0, 0.0)
    if space == "ego512":
        return img.resize((512, 288), Image.LANCZOS), (512 / 1280, 288 / 720, 0.0, 0.0)
    if space == "aim_input":
        x0, y0 = 400 // 2 - 128, 300 // 2 - 128
        return img.crop((x0, y0, x0 + 256, y0 + 256)), (1.0, 1.0, -x0, -y0)
    im = img.resize((341, 256))                      # PIL default filter, as the adapter calls it
    x0, y0 = round((341 - 224) / 2.0), round((256 - 224) / 2.0)
    return im.crop((x0, y0, x0 + 224, y0 + 224)), (341 / 800, 256 / 600, -x0, -y0)


def project(space, ego, person):
    """Person region in the pixels of `space`: (x0, y0, x1, y1), body height px, depth m, in view.
    The camera is rigidly mounted on the ego (x forward, z up of the vehicle origin) and follows its yaw and pitch."""
    _, w, h, fov, cx, cz = cam(space)
    f = w / 2.0 / math.tan(math.radians(fov) / 2.0)
    yaw, pit = math.radians(ego["yaw"]), math.radians(ego.get("pitch", 0.0))
    fwd = (math.cos(pit) * math.cos(yaw), math.cos(pit) * math.sin(yaw), math.sin(pit))
    up = (-math.sin(pit) * math.cos(yaw), -math.sin(pit) * math.sin(yaw), math.cos(pit))
    right = (-math.sin(yaw), math.cos(yaw), 0.0)
    c = [ego[k] + fwd[i] * cx + up[i] * cz for i, k in enumerate("xyz")]

    def rel(z):
        d = (person["x"] - c[0], person["y"] - c[1], z - c[2])
        return [sum(d[i] * ax[i] for i in range(3)) for ax in (fwd, right, up)]

    depth, lat, _ = rel(person["z"])
    if depth < 0.5:
        return None, 0.0, depth, False
    top, bot = rel(person["z"] + PERSON_H / 2.0 + HEAD_M), rel(person["z"] - PERSON_H / 2.0)
    u0, u1 = w / 2 + f * (lat - ARM_M) / depth, w / 2 + f * (lat + ARM_M) / depth
    v0, v1 = h / 2 - f * top[2] / top[0], h / 2 - f * bot[2] / bot[0]
    px = f * PERSON_H / depth
    inview = 0 <= w / 2 + f * lat / depth < w
    return (u0, v0, u1, v1), px, depth, inview


def block_ssim(a, b, k=8):
    h, w = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    A = a[:h, :w].reshape(h // k, k, w // k, k).astype(np.float64)
    B = b[:h, :w].reshape(h // k, k, w // k, k).astype(np.float64)
    ma, mb = A.mean((1, 3)), B.mean((1, 3))
    va, vb = A.var((1, 3)), B.var((1, 3))
    cov = ((A - ma[:, None, :, None]) * (B - mb[:, None, :, None])).mean((1, 3))
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    return float((((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma ** 2 + mb ** 2 + c1) * (va + vb + c2))).mean())


def load_episode(d):
    idx = {}
    for line in open(os.path.join(d, "tick_index.csv"), encoding="utf-8"):
        t, f = line.strip().split(",")
        idx[round(float(t), 2)] = int(f)
    trace = {}
    for line in open(os.path.join(d, "scene_trace.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        trace[round(r["sim_time"], 2)] = r
    ev = json.load(open(os.path.join(d, "events.json"), encoding="utf-8"))
    t0 = next(e["payload"]["sim_time"] for e in ev if e["name"] == "gs_trigger")
    sc = json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))["scene"]
    return dict(dir=d, idx=idx, trace=trace, t0=round(t0, 2), scene=sc)


def frame_at(ep, folder, t):
    """The saved frame nearest to episode time t (frames are written every n-th simulator frame); None beyond 0.1 s."""
    have = sorted(int(x[:-4]) for x in os.listdir(os.path.join(ep["dir"], folder)) if x.endswith(".png"))
    want = ep["idx"].get(round(t, 2))
    if want is None or not have:
        return None, None
    f = min(have, key=lambda x: abs(x - want))
    if abs(f - want) > 2:
        return None, None
    tt = next((k for k, v in ep["idx"].items() if v == f), None)
    return os.path.join(ep["dir"], folder, f"{f:08d}.png"), tt


def main():
    root, out = sys.argv[1], sys.argv[2]
    base = sys.argv[sys.argv.index("--base") + 1] if "--base" in sys.argv else "A1"
    crops = "--crops" in sys.argv
    os.makedirs(os.path.join(out, "crops"), exist_ok=True)
    eps = {}
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if name.startswith("gen_") and os.path.exists(os.path.join(d, "tick_index.csv")):
            e = load_episode(d)
            iv = e["scene"]["intervention"]
            eps[(iv["block"], iv["condition"])] = e
    rows, sizes = [], []
    for (blk, cond), e in sorted(eps.items()):
        ref = eps.get((blk, base))
        if ref is None:
            continue
        for rel in REL_T:
            for space in ("ego", "ego512", "aim_input", "if_input", "if_raw"):
                folder = cam(space)[0]
                pa, ta = frame_at(e, folder, e["t0"] + rel)
                pb, tb = frame_at(ref, folder, ref["t0"] + rel)
                if pa is None or pb is None or ta is None or tb is None:
                    continue
                tr = ref["trace"].get(tb) or {}
                ego = next((a for a in tr.get("actors", []) if a.get("role") == "ego"), None)
                per = next((p for p in tr.get("directors", []) if p.get("present") and p.get("x") is not None), None)
                # a condition without a person is compared on the region the base condition's person occupies
                box, px, depth, inview = project(space, ego, per) if ego and per else (None, 0.0, None, False)
                A, (s, sy, ox, oy) = to_space(Image.open(pa).convert("RGB"), space)
                B, _ = to_space(Image.open(pb).convert("RGB"), space)
                a, b = np.asarray(A).astype(np.int16), np.asarray(B).astype(np.int16)
                diff = np.abs(a - b).max(2)
                H, W = diff.shape
                mask = np.zeros((H, W), bool)
                if box is not None:
                    x0, y0, x1, y1 = [box[0] * s + ox, box[1] * sy + oy, box[2] * s + ox, box[3] * sy + oy]
                    xi0, yi0, xi1, yi1 = max(0, int(x0)), max(0, int(y0)), min(W, int(math.ceil(x1))), min(H, int(math.ceil(y1)))
                    if xi1 > xi0 and yi1 > yi0:
                        mask[yi0:yi1, xi0:xi1] = True
                ga, gb = a.mean(2), b.mean(2)
                row = dict(block=blk, condition=cond, base=base, rel_t=rel, t_cond=ta, t_base=tb, dt_frames=round(ta - e["t0"] - (tb - ref["t0"]), 2),
                           space=space, width=W, height=H, person_px=round(px * s, 1), person_depth_m=round(depth, 2) if depth else None,
                           person_in_view=inview, region_px=int(mask.sum()),
                           mad_all=round(float(diff.mean()), 3),
                           mad_region=round(float(diff[mask].mean()), 3) if mask.any() else None,
                           mad_outside=round(float(diff[~mask].mean()), 3),
                           frac_outside_gt10=round(float((diff[~mask] > 10).mean()), 5),
                           changed_px_region=int((diff[mask] > 20).sum()) if mask.any() else None,
                           changed_px_outside=int((diff[~mask] > 20).sum()), ssim=round(block_ssim(ga, gb), 4))
                rows.append(row)
                if cond == base:
                    sizes.append(dict(block=blk, rel_t=rel, space=space, person_px=row["person_px"], depth_m=row["person_depth_m"],
                                      in_view=inview))
                if crops and mask.any() and space in ("ego", "ego512", "aim_input", "if_input") and rel in (-1.0, 1.0, 2.0):
                    c = A.crop((xi0, yi0, xi1, yi1))
                    k = max(1, int(round(160 / max(1, c.height))))
                    c.resize((c.width * k, c.height * k), Image.NEAREST).save(
                        os.path.join(out, "crops", f"{blk}_{cond}_{space}_t{rel:+.1f}.png"))
    for name, rr in (("frame_pairs.csv", rows), ("person_size.csv", sizes)):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rr[0]) if rr else ["block"])
            w.writeheader()
            w.writerows(rr)
    print("wrote", len(rows), "comparisons")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selfcheck"]:
        a = np.random.RandomState(0).randint(0, 255, (64, 64)).astype(float)
        assert abs(block_ssim(a, a) - 1.0) < 1e-9 and block_ssim(a, 255 - a) < 0.2
        im = Image.new("RGB", (800, 600))
        assert to_space(im, "if_input")[0].size == (224, 224) and to_space(Image.new("RGB", (400, 300)), "aim_input")[0].size == (256, 256)
        box, px, depth, ok = project("ego", dict(x=0, y=0, z=0.0, yaw=0, pitch=0), dict(x=21.4, y=3.0, z=0.97))
        assert abs(box[3] - (360 + 640 * 1.4 / 20.0)) < 1e-6      # feet: 1.4 m below the camera
        # a car pitched with a road that rises 0.907 degrees sees the feet of a person on that road at the same row
        e2 = dict(x=-88.4479, y=-30.4641, z=-0.2849, yaw=89.843, pitch=0.907)
        b2 = project("aim_input", e2, dict(x=-93.1545, y=-10.8242, z=1.0369))[0]
        flat = project("aim_input", dict(e2, pitch=0.0, z=1.0369 - 0.97), dict(x=-93.1545, y=-10.8242, z=1.0369))[0]
        assert abs(b2[3] - flat[3]) < 1.5, (b2, flat)
        assert abs(depth - 20.0) < 1e-6 and abs(px - 640 * PERSON_H / 20.0) < 1e-6 and ok and box[0] < 640 + 640 * 3 / 20 < box[2]
        print("selfcheck ok")
    else:
        main()
