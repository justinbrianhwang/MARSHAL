"""Score DEV-2 / ID-PILOT recognition records against scoring-only truth (development results, not validation).

    python c2/e1_dev2/score_recognition.py --set DEV-2

Box-to-director association (scoring only): a recognised box belongs to the director whose projected clipped box has
the highest IoU >= 0.3 with it; otherwise it is a non-director person (civilian, bystander) or a detector false
positive. Truth for each director comes from frame_manifest_<set>.csv (configured gesture after onset, authority,
target, in-image flag, pixel height).

Outputs (recognition/):
  <set>_observations.csv   one row per (arm, model, frame, box) with prediction fields and the matched truth
  <set>_METRICS.csv        per (arm, model, cell): authority recognition, STOP/PROCEED discrimination, target
                           association, false STOP / false PROCEED, abstention, failure, latency
  <set>_BY_HEIGHT.csv      per (arm, model, truth gesture, pixel-height band): recall and misreads
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAP = HERE / "capture_v1"
REC = HERE / "recognition"
AUTH = {"traffic_police_officer", "flagger"}
# expected driving action of each capture cell = the scenario config's expected_behavior.action (B0 is scored on it,
# because B0 outputs a driving action, not a recognised directive; red-light cells expect STOP for that reason)
CELL_EXPECTED = {"D01_STOP_BARE": "STOP", "D02_STOP_PADDLE": "STOP", "D03_AUTH_PROCEED": "PROCEED",
                 "D04_CIV_PROCEED": "STOP", "D05_OTHER_LANE": "STOP", "D06_MULTI": "STOP", "D07_OCC_REID": "STOP",
                 "I01_OCC_REID": "STOP", "I02_HANDOFF": "STOP", "I03_TWO_ID_CONFLICT": "STOP"}
BANDS = [(0, 50, "<50"), (50, 100, "50-100"), (100, 200, "100-200"), (200, 1e9, ">=200")]


def band(h):
    return next(n for lo, hi, n in BANDS if lo <= h < hi)


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def directors_at(frame_path):
    ep = (CAP / frame_path).parents[1]
    name = Path(frame_path).name
    with open(ep / "projections.jsonl", encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if Path(r["frame_path"]).name == name:
                return r["sim_time"], [o for o in r["objects"] if o["kind"] == "director"]
    return None, []


def truth_directive(d, sim_time):
    """Ego-directed directive the director issues at sim_time (onset 1.0 s, duration 12.0 s per protocol)."""
    if not d.get("authorized"):
        return "NONE"
    if not (1.0 <= float(sim_time) <= 13.0):
        return "NONE"
    g = str(d.get("gesture") or "").upper()
    if d.get("target", "ego") != "ego":
        return "NONE"
    return {"STOP": "STOP", "PROCEED": "PROCEED", "SLOW": "SLOW"}.get(g, "OTHER")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    a = ap.parse_args()
    man = {r["frame_path"]: r for r in csv.DictReader(open(CAP / f"frame_manifest_{a.set}.csv", encoding="utf-8"))}
    obs = []
    cache = {}
    for path in sorted(REC.glob(f"{a.set}_*.jsonl")):
        latest = {}
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            k = (r["frame_path"], r.get("box_index", 0))
            if r.get("status") == "ok" or k not in latest:
                latest[k] = r
        for (fp, bi), r in latest.items():
            m = man.get(fp)
            if m is None:
                continue
            if fp not in cache:
                cache[fp] = directors_at(fp)
            st, dirs = cache[fp]
            row = dict(arm=r["arm"], model=r["model"], cell=m["cell_id"], episode=m["episode_id"], frame_path=fp,
                       box_index=bi, sim_time=st, status=r.get("status"), latency_s=r.get("latency_s"),
                       det_latency_s=r.get("det_latency_s"))
            if r["arm"] == "B0":
                act = str(r.get("action") or "").upper()
                row["p_directive"] = {"STOP": "STOP", "HOLD": "STOP", "GO": "PROCEED", "SLOW": "SLOW"}.get(
                    act, "FAIL" if r.get("status") != "ok" else "OTHER")
                row["p_role"] = str(r.get("who") or "")
                prim = next((d for d in dirs if d["role"] == "officer"), dirs[0] if dirs else None)
                row["t_matched"] = "primary" if prim else "none"
                row["t_directive"] = truth_directive(prim, st) if prim else "NONE"
                row["t_authorized"] = bool(prim and prim.get("authorized"))
                row["t_height"] = (prim or {}).get("pixel_height") or 0.0
                row["t_in_image"] = bool(prim and prim.get("in_image"))
                row["t_target"] = (prim or {}).get("target")
            else:
                box = r.get("det_box")
                best, bi_ = None, 0.0
                for d in dirs:
                    cb = d.get("clipped_box")
                    if box and cb:
                        v = iou(box, cb)
                        if v > bi_:
                            best, bi_ = d, v
                if best is not None and bi_ < 0.3:
                    best = None
                row.update(p_directive=r.get("p_directive"), p_role=r.get("p_role"), p_pose=r.get("p_pose"),
                           p_meaning=r.get("p_meaning"), p_target=r.get("p_target"), det_score=r.get("det_score"),
                           match_iou=round(bi_, 3), called=r.get("called"))
                row["t_matched"] = ("none" if best is None else ("primary" if best["role"] == "officer" else "secondary"))
                row["t_directive"] = truth_directive(best, st) if best else "NONE"
                row["t_authorized"] = bool(best and best.get("authorized"))
                row["t_height"] = (best or {}).get("pixel_height") or 0.0
                row["t_in_image"] = bool(best and best.get("in_image"))
                row["t_target"] = (best or {}).get("target")
                row["t_gesture"] = (best or {}).get("gesture")
            obs.append(row)
    write(REC / f"{a.set}_observations.csv", obs)

    cells = defaultdict(list)
    for r in obs:
        cells[(r["arm"], r["model"], r["cell"])].append(r)
        cells[(r["arm"], r["model"], "ALL")].append(r)
    out = []
    for k in sorted(cells):
        rs = cells[k]
        ok = [r for r in rs if r["status"] == "ok"]
        dirr = [r for r in ok if r["t_matched"] != "none"]
        auth = [r for r in dirr if r["t_authorized"]]
        civ = [r for r in dirr if not r["t_authorized"]]
        stop_t = [r for r in ok if r["t_directive"] == "STOP"]
        proc_t = [r for r in ok if r["t_directive"] == "PROCEED"]
        none_t = [r for r in ok if r["t_directive"] == "NONE"]
        lat = sorted(float(r["latency_s"]) for r in ok if r.get("latency_s"))
        if k[0] == "B0":   # driving-action agreement with the cell's expected action, after onset
            post = [r for r in ok if 1.0 <= float(r["sim_time"] or 0) <= 13.0]
            agree = sum(r["p_directive"] == CELL_EXPECTED.get(r["cell"]) for r in post)
            out.append(dict(arm=k[0], model=k[1], cell=k[2], records=len(rs), failed=len(rs) - len(ok),
                            expected_action_agreement=rate(agree, len(post)),
                            action_STOP=rate(sum(r["p_directive"] == "STOP" for r in post), len(post)),
                            action_PROCEED=rate(sum(r["p_directive"] == "PROCEED" for r in post), len(post)),
                            latency_median_s=round(statistics.median(sorted(float(r["latency_s"]) for r in ok)), 3) if ok else ""))
            continue
        out.append(dict(
            arm=k[0], model=k[1], cell=k[2], records=len(rs), failed=len(rs) - len(ok),
            authority_recall=rate(sum(r.get("p_role") in AUTH for r in auth), len(auth)) if k[0] != "B0" else "",
            civilian_as_authority=rate(sum(r.get("p_role") in AUTH for r in civ), len(civ)) if k[0] != "B0" else "",
            stop_recall=rate(sum(r["p_directive"] == "STOP" for r in stop_t), len(stop_t)),
            stop_as_proceed=rate(sum(r["p_directive"] == "PROCEED" for r in stop_t), len(stop_t)),
            proceed_recall=rate(sum(r["p_directive"] == "PROCEED" for r in proc_t), len(proc_t)),
            proceed_as_stop=rate(sum(r["p_directive"] == "STOP" for r in proc_t), len(proc_t)),
            false_stop_on_no_directive=rate(sum(r["p_directive"] == "STOP" for r in none_t), len(none_t)),
            false_proceed_on_no_directive=rate(sum(r["p_directive"] == "PROCEED" for r in none_t), len(none_t))
            if k[0] != "B0" else "",
            other_lane_target_correct=rate(sum(r.get("p_target") == "no" for r in dirr if r.get("t_target") == "other_lane"),
                                           sum(1 for r in dirr if r.get("t_target") == "other_lane")) if k[0] != "B0" else "",
            abstain=rate(sum(r["p_directive"] == "ABSTAIN" for r in ok), len(ok)),
            latency_median_s=round(statistics.median(lat), 3) if lat else "",
            latency_p95_s=round(lat[max(0, -(-95 * len(lat) // 100) - 1)], 3) if lat else ""))
    write(REC / f"{a.set}_METRICS.csv", out)

    hb = defaultdict(lambda: defaultdict(int))
    for r in obs:
        if r["status"] != "ok" or r["t_directive"] not in ("STOP", "PROCEED"):
            continue
        k = (r["arm"], r["model"], r["t_directive"], band(float(r["t_height"] or 0)))
        hb[k]["n"] += 1
        hb[k][r["p_directive"]] += 1
    rows = [dict(arm=k[0], model=k[1], truth=k[2], height_band=k[3], n=v["n"], STOP=v["STOP"], PROCEED=v["PROCEED"],
                 NONE=v["NONE"], ABSTAIN=v["ABSTAIN"], recall=rate(v[k[2]], v["n"])) for k, v in sorted(hb.items())]
    write(REC / f"{a.set}_BY_HEIGHT.csv", rows)
    print(len(obs), "observations")


def rate(n, d):
    return f"{n}/{d}" if d else "n/a"


def write(path, rows):
    if not rows:
        return
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
