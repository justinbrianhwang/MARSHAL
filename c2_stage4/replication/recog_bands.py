"""STOP / PROCEED recognition of the live channel by pixel and distance band (Sections 2-3), on recorded episodes.

Unit: one delivered observation carrying a gesture opinion of a track (classes STOP, PROCEED, SLOW, NONE_SEEN, UNSURE;
the precaution SLOW counts as an abstention on the gesture). Readings re-emitted with the same (track, tau) count once.
Truth at the capture time tau (evaluation only): the telemetry gesture id while the rendered arm is up (hand > -0.35 m
relative to the shoulder in scene_trace arm bones), NONE while it is down. Only scenarios whose single officer
addresses the ego are used (gs_stop, gs_occlusion, gs_stop_proceed, gs_proceed).
Bands: box height h (px) <30 / 30-49 / 50-79 / 80-99 / >=100; true ego-officer distance 0-15 / 15-25 / 25-40 / >40 m.
Per episode: earliest correct STOP (distance, h), stable STOP (first correct STOP followed by two more correct STOP
readings with no other gesture class in between), and onset-to-first-correct latency.

    python c2_stage4/replication/recog_bands.py <run dir> ... -> RECOG_BANDS.csv, RECOG_EPISODES.csv
"""
import bisect
import collections
import csv
import glob
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _valid(ep):
    """Completed episode: c2_row.json present with no exception (infrastructure failures are rerun, never analysed)."""
    import json as _j
    p = Path(ep) / "c2_row.json"
    if not p.exists():
        return False
    r = _j.load(open(p, encoding="utf-8"))
    return r.get("exception") is None and r.get("terminated_reason") is not None
SC = ("gs_stop", "gs_stop_proceed", "gs_occlusion", "gs_proceed")
GEST = ("STOP", "PROCEED")
PX = ((0, 30, "<30"), (30, 50, "30-49"), (50, 80, "50-79"), (80, 100, "80-99"), (100, 1e9, ">=100"))
DI = ((0, 15, "0-15"), (15, 25, "15-25"), (25, 40, "25-40"), (40, 1e9, ">40"))
band = lambda x, B: next((n for lo, hi, n in B if lo <= x < hi), None)  # noqa: E731


def readings(ep):
    m = re.search(r"_(gs_[a-z_]+?)_[A-E]_s(\d+)$", ep.name)
    if not m or m.group(1) not in SC:
        return None, []
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    ts = [x["sim_time"] for x in tel]
    at = lambda t: tel[max(0, bisect.bisect_right(ts, t) - 1)]  # noqa: E731
    arm = []
    for line in open(ep / "scene_trace.jsonl", encoding="utf-8"):
        line = json.loads(line)
        d = [x for x in line.get("directors", []) if x.get("present") and x.get("arm_bones")]
        if d:
            b = {x["name"]: x["z"] for x in d[0]["arm_bones"]}
            lift = max(b[f"crl_hand__{s}"] - b[f"crl_shoulder__{s}"] for s in "LR" if f"crl_hand__{s}" in b)
            arm.append((line["sim_time"], lift > -0.35))
    tt = [a[0] for a in arm]
    up = lambda t: bool(arm) and arm[max(0, bisect.bisect_right(tt, t) - 1)][1]  # noqa: E731
    onset = next((x["sim_time"] for x in tel if x.get("officer_active")), None)
    out, seen = [], set()
    for line in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8"):
        o = json.loads(line)
        if o.get("kind") != "obs" or o.get("track") is None or o.get("cls") not in ("STOP", "PROCEED", "SLOW", "NONE_SEEN", "UNSURE"):
            continue
        if onset is None or o["tau"] < onset:
            continue
        key = (o["track"], o["tau"], o["cls"])
        if key in seen:
            continue
        seen.add(key)
        x = at(o["tau"])
        g = x.get("officer_gesture_id") if up(o["tau"]) else "NONE"
        truth = g if g in GEST else "NONE"
        box = o.get("box") or [0, 0, 0, 0]
        h = o.get("h") or (box[3] - box[1] if len(box) == 4 else 0)
        dist = x.get("distance_to_officer_m")
        pred = o["cls"] if o["cls"] in GEST else ("NONE" if o["cls"] == "NONE_SEEN" else "ABSTAIN")
        out.append(dict(tau=o["tau"], rho=o.get("rho"), h=h, dist=dist, truth=truth, pred=pred,
                        src=o.get("gesture_src"), onset=onset))
    return m.group(1), out


def main():
    runs = sys.argv[1:]
    cells = collections.defaultdict(collections.Counter)
    eps = []
    for run in runs:
        for ep in sorted(glob.glob(str(Path(run) / "s[34]_*"))):
            ep = Path(ep)
            if not _valid(ep):
                continue
            scen, R = readings(ep)
            if scen is None:
                continue
            arm = Path(run).name
            for r in R:
                for kind, val in (("px", band(r["h"], PX)), ("dist", band(r["dist"], DI) if r["dist"] is not None else None)):
                    if val is None:
                        continue
                    c = cells[(arm, kind, val)]
                    c[(r["truth"], r["pred"])] += 1
            stops = [r for r in R if r["pred"] in GEST]
            first = next((r for r in R if r["truth"] == "STOP" and r["pred"] == "STOP"), None)
            stable = None
            for i, r in enumerate(stops):
                if r["pred"] == "STOP" and r["truth"] == "STOP" and len(stops) >= i + 3 \
                        and all(s["pred"] == "STOP" for s in stops[i:i + 3]):
                    stable = r
                    break
            eps.append(dict(arm=arm, episode=ep.name, scenario=scen,
                            first_correct_stop_tau=first and first["tau"], first_correct_stop_dist_m=first and round(first["dist"], 2),
                            first_correct_stop_h_px=first and round(first["h"], 1),
                            onset_to_first_correct_s=first and round(first["tau"] - first["onset"], 2),
                            capture_to_delivery_s=first and first["rho"] is not None and round(first["rho"] - first["tau"], 2),
                            stable_stop_dist_m=stable and round(stable["dist"], 2), stable_stop_tau=stable and stable["tau"]))
    rows = []
    for (arm, kind, val), c in sorted(cells.items()):
        row = dict(arm=arm, band_kind=kind, band=val, n=sum(c.values()))
        for g in GEST:
            tp = c[(g, g)]
            n_true = sum(v for (t, p), v in c.items() if t == g)
            n_pred = sum(v for (t, p), v in c.items() if p == g)
            row[f"{g}_n"] = n_true
            row[f"{g}_recall"] = round(tp / n_true, 3) if n_true else None
            row[f"{g}_precision"] = round(tp / n_pred, 3) if n_pred else None
        row["STOP_as_PROCEED"] = c[("STOP", "PROCEED")]
        row["PROCEED_as_STOP"] = c[("PROCEED", "STOP")]
        row["NONE_as_STOP"] = c[("NONE", "STOP")]
        row["abstain_frac"] = round(sum(v for (t, p), v in c.items() if p == "ABSTAIN") / row["n"], 3)
        rows.append(row)
    for name, data in (("RECOG_BANDS.csv", rows), ("RECOG_EPISODES.csv", eps)):
        keys = list(dict.fromkeys(k for r in data for k in r))
        with open(HERE / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(data)
    print(len(rows), "band rows,", len(eps), "episodes")


if __name__ == "__main__":
    main()
