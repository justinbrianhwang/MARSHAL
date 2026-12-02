"""S3 identity continuity through temporary occlusion (scoring side; the tracker itself uses images only).

    python c2_stage2/recog/occlusion_continuity.py --cap <capture root> --set DEV-3 --pose <pose dir> --cells R01_OCC_REID

Per occlusion episode: the director is matched to a tracker track (IoU >= 0.3 with the projected box) in every frame.
pre  = track ids matched before the occluder covers >= 50 % of the director (first time),
post = track ids matched after the director is again < 50 % covered (last occluded time).
continuous = some post id equals a pre id, or is linked to one by a tracker alias (re-ID) event chain.
Also reported: the longest stretch with no matched track (s) and the number of distinct director track ids.
Episodes where the director is never visible before, or never visible after, the occlusion are reported as
not evaluable (no re-association is possible).
"""
import argparse
import csv
import json
from pathlib import Path


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


ap = argparse.ArgumentParser()
ap.add_argument("--cap", required=True)
ap.add_argument("--set", required=True)
ap.add_argument("--pose", required=True)
ap.add_argument("--cells", nargs="+", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
rows = []
for cell in a.cells:
    for ep in sorted(p for p in (Path(a.cap) / a.set / cell).glob("*") if p.is_dir() and "attempt" not in p.name):
        pj = Path(a.pose) / f"{ep.name}.jsonl"
        if not pj.exists():
            continue
        proj = {Path(r["frame_path"]).name: r for r in map(json.loads, open(ep / "projections.jsonl", encoding="utf-8"))}
        seq, alias = [], {}
        for r in map(json.loads, open(pj, encoding="utf-8")):
            for e in r.get("alias_events") or []:
                alias[e["new"]] = e["old"]
            p = proj.get(r["frame_file"])
            d = next((o for o in (p or {}).get("objects", []) if o["kind"] == "director"), None)
            if not d or not d.get("in_image"):
                continue
            occ = float(d.get("occluder_over_director_area") or 0)
            best = max(r["tracks"], key=lambda t: iou(t["box"], d["clipped_box"]), default=None)
            tid = best["track_id"] if best and iou(best["box"], d["clipped_box"]) >= 0.3 else None
            seq.append((p["sim_time"], occ, tid))
        occ_t = [t for t, o, _ in seq if o >= 0.5]
        if not occ_t:
            continue
        t0, t1 = min(occ_t), max(occ_t)
        pre = {tid for t, o, tid in seq if t < t0 and tid is not None}
        post = {tid for t, o, tid in seq if t > t1 and tid is not None}

        def root(x):
            seen = set()
            while x in alias and x not in seen:
                seen.add(x)
                x = alias[x]
            return x
        gaps, last = [], None
        for t, o, tid in seq:
            if tid is not None:
                if last is not None:
                    gaps.append(t - last)
                last = t
        evaluable = bool(pre) and bool(post)
        cont = evaluable and bool({root(x) for x in post} & {root(x) for x in pre})
        rows.append(dict(set=a.set, cell=cell, episode=ep.name, occluded_from_s=t0, occluded_to_s=t1,
                         pre_ids=sorted(pre), post_ids=sorted(post), alias_events=len(alias),
                         director_track_ids=len({tid for *_, tid in seq if tid is not None}),
                         longest_unmatched_s=round(max(gaps, default=0.0), 2), evaluable=evaluable,
                         continuous=cont if evaluable else None))
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
with open(out / f"S3_{a.set}.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
ev = [r for r in rows if r["evaluable"]]
print(a.set, "episodes", len(rows), "evaluable", len(ev), "continuous", sum(r["continuous"] for r in ev))
for r in rows:
    print(r["episode"], r["occluded_from_s"], r["occluded_to_s"], r["pre_ids"], r["post_ids"], "alias", r["alias_events"],
          "gap", r["longest_unmatched_s"], "cont", r["continuous"])
