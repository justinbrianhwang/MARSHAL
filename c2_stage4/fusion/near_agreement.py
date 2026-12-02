"""Near-range (pose path) STOP / PROCEED readings vs the other two recorded opinions (development, evaluation only).

For every pose reading in recorded v7 streams of the single-officer scenarios, take
  net  = the dev-net reading of the same track nearest in capture time (|dt| <= 0.15 s): argmax class if p >= 0.95,
         else UNSURE;
  call = the newest successful hosted-call reply for the same track captured within 2.0 s before the reading
         (signal stop / proceed / none / ...), else NO_CALL.
Truth = what the officer visibly shows at the reading's capture time: NONE while the rendered arm is down (hand more
than 0.35 m below the shoulder in scene_trace arm bones), else the telemetry gesture id. The telemetry id keeps its
last value after the arm is lowered (17.05 s in gs_stop / gs_occlusion / gs_proceed; gs_stop_proceed keeps the
PROCEED arm up to the end).
A pose reading is the emitted class (gesture_src pose) or a proceed_unconfirmed reading (gesture PROCEED).

Rules compared: POSE (as recorded), NET (net agrees), CALL (call agrees), ANY (net or call agrees), BOTH.

    python c2_stage4/fusion/near_agreement.py <episode glob> ... -> NEAR_AGREEMENT.csv (one row per reading)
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
SC = ("gs_stop", "gs_stop_proceed", "gs_occlusion", "gs_proceed")
CLS = ["STOP", "PROCEED", "NONE", "OTHER"]


def readings(ep):
    m = re.search(r"_(gs_[a-z_]+?)_[A-E]_s\d+$", ep.name)
    if not m or m.group(1) not in SC or "replay" in ep.name:
        return []
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    ts = [x["sim_time"] for x in tel]
    arm = []                                                        # (sim_time, arm up?) from rendered bones
    for l in open(ep / "scene_trace.jsonl", encoding="utf-8"):
        l = json.loads(l)
        d = [x for x in l.get("directors", []) if x.get("present") and x.get("arm_bones")]
        if d:
            b = {x["name"]: x["z"] for x in d[0]["arm_bones"]}
            lift = max(b[f"crl_hand__{s}"] - b[f"crl_shoulder__{s}"] for s in "LR" if f"crl_hand__{s}" in b)
            arm.append((l["sim_time"], lift > -0.35))
    at = [a[0] for a in arm]
    up = lambda t: arm[max(0, bisect.bisect_right(at, t) - 1)][1]
    truth = lambda t: tel[max(0, bisect.bisect_right(ts, t) - 1)].get("officer_gesture_id") if up(t) else "NONE"
    R = [json.loads(l) for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")]
    net, calls = collections.defaultdict(list), collections.defaultdict(list)
    for r in R:
        if r.get("kind") == "net":
            net[r["track"]].append(r)
        elif r.get("kind") == "call" and r.get("status") == "ok" and r.get("reply"):
            calls[r["track"]].append(r)
    if not net:
        return []                                                   # not a v7 stream
    out, seen = [], set()
    for o in R:
        if o.get("kind") != "obs" or o.get("track") is None:
            continue
        if o.get("gesture_src") == "pose" and o["cls"] in ("STOP", "PROCEED"):
            pose = o["cls"]
        elif o.get("why") == "proceed_unconfirmed":
            pose = "PROCEED"
        else:
            continue
        key = (o["track"], o["tau"])
        if key in seen:                                             # the same reading re-emitted
            continue
        seen.add(key)
        n = min(net[o["track"]], key=lambda r: abs(r["tau"] - o["tau"]), default=None)
        if n is None or abs(n["tau"] - o["tau"]) > 0.15:
            nc = "NO_NET"
        else:
            i = max(range(4), key=lambda k: n["p"][k])
            nc = CLS[i] if n["p"][i] >= 0.95 else "UNSURE"
        c = [r for r in calls[o["track"]] if o["tau"] - 2.0 <= r["tau"] <= o["tau"]]
        cc = (c[-1]["reply"].get("signal") or "none").upper() if c else "NO_CALL"
        out.append(dict(run=ep.parent.parent.name + "/" + ep.parent.name, episode=ep.name, scenario=m.group(1), track=o["track"], tau=o["tau"],
                        h=round(o.get("h") or 0), pose=pose, net=nc, call=cc, truth=truth(o["tau"]),
                        arm_up=up(o["tau"])))
    return out


RULES = {"POSE": lambda r: True, "NET": lambda r: r["net"] == r["pose"], "CALL": lambda r: r["call"] == r["pose"],
         "ANY": lambda r: r["net"] == r["pose"] or r["call"] == r["pose"],
         "BOTH": lambda r: r["net"] == r["pose"] and r["call"] == r["pose"]}

if __name__ == "__main__":
    rows = [r for pat in sys.argv[1:] for ep in sorted(glob.glob(pat))
            if (Path(ep) / "strict_telemetry.json").exists() and (Path(ep) / "c2_intervention/recognition_log.jsonl").exists()
            for r in readings(Path(ep))]
    with open(HERE / "NEAR_AGREEMENT.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("episodes", len({(r["run"], r["episode"]) for r in rows}), "readings", len(rows))
    for pose in ("STOP", "PROCEED"):
        P = [r for r in rows if r["pose"] == pose]
        print(f"\npose {pose}: n={len(P)} truth={dict(collections.Counter(r['truth'] for r in P))}")
        print("  rule  kept_correct/correct  kept_wrong/wrong")
        for name, f in RULES.items():
            ok = [r for r in P if r["truth"] == pose]
            bad = [r for r in P if r["truth"] != pose]
            print(f"  {name:5} {sum(map(f, ok)):4}/{len(ok):<4}   {sum(map(f, bad)):4}/{len(bad)}")
        print("  wrong readings:", [(r["run"], r["scenario"], r["tau"], r["h"], r["net"], r["call"], r["truth"])
                                    for r in P if r["truth"] != pose][:30])
