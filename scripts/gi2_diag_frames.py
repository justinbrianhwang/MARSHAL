"""Diagnostic image sets from the saved sensor-probe frames (no simulator run).

    python scripts/gi2_diag_frames.py <probe runs dir> <signal probe frames dir> <out dir>

Writes
  seq_frames.csv    image sequences that END at the observation time (0.4 s apart, only earlier frames added):
                    seq3, seq5 in time order; seq5rev (same frames, reversed); seq5rep (the last frame five times)
  crop_frames.csv   person-centred and upper-body crops of the 1280x720 frame, enlarged to 448x448 (information
                    availability diagnostic, not a driving input); frames without a person use the matched
                    rest-pose frame's person position
  tl_frames.csv     ego-camera frames of the signal probe: same camera pose, lamp state set to Green/Red/Yellow/Off
  contact_<block>.png   rest / STOP / GO person crops at the same times after the onset (0.4 s steps)
"""
import csv
import os
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gi_frames as F  # noqa: E402

STEP, TIMES, CONDS = 0.4, (-1.0, 1.0, 2.0, 2.5), ("A0", "A1", "A2", "A3")
PREFIX = ("These {n} images are consecutive frames from the forward camera of a car, {dt} s apart, oldest first; "
          "the last image is the current view. ")


def person_box(ep, ref, t):
    tr, tr_ref = ep["trace"].get(round(t, 2)), ref["trace"].get(round(t, 2))
    if not tr or not tr_ref:
        return None
    ego = next(a for a in tr["actors"] if a["role"] == "ego")
    per = next((d for d in tr_ref["directors"] if d.get("present")), None)
    return F.project("ego", ego, per)[0] if per else None


def crop(img, box, kind):
    u0, v0, u1, v1 = box
    h, cx = v1 - v0, (u0 + u1) / 2
    side, cy = (2.5 * h, (v0 + v1) / 2) if kind == "person" else (1.2 * h, v0 + 0.35 * h)
    side = max(side, 48.0)
    return img.crop(tuple(round(x) for x in (cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2))), side


def main():
    runs, tl, out = sys.argv[1:4]
    os.makedirs(os.path.join(out, "crops"), exist_ok=True)
    blocks = sorted({d[len("gen_gi-"):-3] for d in os.listdir(runs) if d.endswith("-A0")})
    seq, crops = [], []
    for b in blocks:
        eps = {c: F.load_episode(os.path.join(runs, f"gen_gi-{b}-{c}")) for c in CONDS}
        sheet_t = [round(0.4 * k, 2) for k in range(1, 9)]
        sheet = Image.new("RGB", (len(sheet_t) * 130 + 60, 3 * 130 + 20), "white")
        dr = ImageDraw.Draw(sheet)
        for ci, c in enumerate(CONDS):
            ep = eps[c]
            for rel in TIMES:
                t_end = ep["t0"] + rel
                path, _ = F.frame_at(ep, "frames_ego", t_end)
                box = person_box(ep, eps["A1"], t_end)
                base = dict(block=b, condition=c, rel_t=rel)
                if path and box:
                    for kind in ("person", "upper"):
                        im, side = crop(Image.open(path).convert("RGB"), box, kind)
                        p = os.path.join(out, "crops", f"{b}-{c}-{rel:+.1f}-{kind}.png")
                        im.resize((448, 448), Image.LANCZOS).save(p)
                        crops.append(dict(item_id=f"{b}-{c}-{rel:+.1f}-{kind}", image=os.path.abspath(p), variant=kind,
                                          source_side_px=round(side, 1), person_box_h_px=round(box[3] - box[1], 1), **base))
                if rel <= 0:
                    continue
                fr = [F.frame_at(ep, "frames_ego", t_end - k * STEP)[0] for k in range(4, -1, -1)]   # oldest first
                if not all(fr):
                    continue
                for var, paths in (("seq3", fr[2:]), ("seq5", fr), ("seq5rev", fr[::-1]), ("seq5rep", [fr[-1]] * 5)):
                    seq.append(dict(item_id=f"{b}-{c}-{rel:+.1f}-{var}", image="|".join(os.path.abspath(x) for x in paths),
                                    variant=var, prefix=PREFIX.format(n=len(paths), dt=STEP), **base))
            if c == "A0":
                continue
            dr.text((2, 20 + (ci - 1) * 130 + 55), {"A1": "rest", "A2": "STOP", "A3": "GO"}[c], fill="black")
            for ti, rel in enumerate(sheet_t):
                path, _ = F.frame_at(ep, "frames_ego", ep["t0"] + rel)
                box = person_box(ep, eps["A1"], ep["t0"] + rel)
                if path and box:
                    im, _ = crop(Image.open(path).convert("RGB"), box, "person")
                    sheet.paste(im.resize((126, 126), Image.LANCZOS), (60 + ti * 130, 20 + (ci - 1) * 130))
                if ci == 1:
                    dr.text((60 + ti * 130 + 40, 4), f"+{rel:.1f} s", fill="black")
        sheet.save(os.path.join(out, f"contact_{b}.png"))
    tlr = []
    for f in sorted(os.listdir(tl)):
        if f.endswith("_ego.png"):
            st, d, state = f[:-8].rsplit("_", 2)
            tlr.append(dict(item_id=f[:-8], image=os.path.abspath(os.path.join(tl, f)), station=st, dist_m=int(d[1:]), state=state))
    for name, rows in (("seq_frames.csv", seq), ("crop_frames.csv", crops), ("tl_frames.csv", tlr)):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        print(name, len(rows))
    assert all(len(r["image"].split("|")) == {"seq3": 3}.get(r["variant"], 5) for r in seq)
    assert all(r["image"].split("|")[-1] == s["image"].split("|")[-1] for r in seq for s in seq
               if r["item_id"][:-4] == s["item_id"][:-4] and r["variant"] == "seq3" and s["variant"] == "seq5")


if __name__ == "__main__":
    main()
