"""Development: body orientation from the cached pose (MediaPipe world landmarks) for ego-addressed vs other-lane
directors. yaw_abs = |atan2(dz, dx)| of the left->right shoulder vector (0 deg = shoulders square to the camera).
Also image-space shoulder width / torso height. Truth label (scoring only) from projections.jsonl."""
import glob, json, math, os, collections, csv
WS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SETS = {"DEV-2": os.path.join(WS, "c2/e1_dev2/capture_v1/DEV-2"), "DEV-3": os.path.join(WS, "c2_stage2/capture2/capture_v2/DEV-3")}
def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]); i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i; return i / u if u > 0 else 0
rows = []
for s, root in SETS.items():
    for f in sorted(glob.glob(os.path.join(WS, "c2_stage2/recog/pose", s, "*.jsonl"))):
        ep = os.path.basename(f)[:-6]; dd = glob.glob(os.path.join(root, "*", ep))
        if not dd: continue
        cell = "_".join(ep.split("_")[2:4])
        truth = {os.path.basename(json.loads(l)["frame_path"]): json.loads(l) for l in open(os.path.join(dd[0], "projections.jsonl"))}
        for l in open(f):
            r = json.loads(l); t = truth.get(r["frame_file"])
            if not t: continue
            ds = [o for o in t["objects"] if o["kind"] == "director" and o["in_image"]]
            for tr in r["tracks"]:
                if not tr.get("world") or not tr.get("pose"): continue
                d = max(ds, key=lambda o: iou(o["clipped_box"], tr["box"]), default=None)
                if d is None or iou(d["clipped_box"], tr["box"]) < 0.3: continue
                W = tr["world"]; P = tr["pose"]
                ls, rs = W.get("l_sh"), W.get("r_sh")
                if not ls or not rs: continue
                dx, dz = rs[0] - ls[0], rs[2] - ls[2]
                yaw = abs(math.degrees(math.atan2(dz, dx)))
                yaw = min(yaw, 180 - yaw)
                pl, pr = P.get("l_sh"), P.get("r_sh")
                h = tr["box"][3] - tr["box"][1]
                sw = abs(pr[0] - pl[0]) / h if pl and pr else None
                rows.append(dict(cell=cell, target=d.get("target"), gesture=d["gesture"], h=round(h, 1), yaw=round(yaw, 1),
                                 sw=None if sw is None else round(sw, 3)))
with open(os.path.join(WS, "c2_stage3/recog_dev/FACING_DEV.csv"), "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
agg = collections.defaultdict(list)
for r in rows:
    agg[(r["cell"], r["target"], "h>=80" if r["h"] >= 80 else "h<80")].append(r)
for k in sorted(agg):
    ys = sorted(x["yaw"] for x in agg[k]); sws = sorted(x["sw"] for x in agg[k] if x["sw"] is not None)
    q = lambda a, p: a[int(p * (len(a) - 1))] if a else None
    print(k, len(ys), "yaw p10/50/90", q(ys, .1), q(ys, .5), q(ys, .9), "| sw p10/50/90", q(sws, .1), q(sws, .5), q(sws, .9))
