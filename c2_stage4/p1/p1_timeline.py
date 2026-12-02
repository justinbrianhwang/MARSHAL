"""P1: the four moments per episode (computation, acceptance, intervention, hold/release), and intervention by
scenario condition, from recorded logs only (no simulator).

    $PY c2_stage4/p1/p1_timeline.py <run dir> [<run dir> ...]
        -> c2_stage4/p1/P1_TIMELINE.csv (one row per valid episode), P1_CONDITIONS.csv (per arm x scenario)

Per episode (sim time in s; frame id and wall clock joined from strict_telemetry.json at the same sim time):
  compute_start_t     first channel record with a capture time (first vision 'timing' tau)
  first_track_t       first 'net' or 'call' record (a person track exists)
  onset_t             first telemetry tick with officer_active (scenario truth; evaluation only)
  first_gesture_obs_t first delivered observation with class STOP/PROCEED/SLOW (rho = delivery time)
  first_slow_t, first_stop_t, first_release_t   directive transitions in the 'state' records
  first_intervention_t, first_intervention_reason   first intervention_log tick whose adapter changed control
  intervened_ticks, intervened_precaution_ticks, intervened_stop_ticks, intervened_gesture_slow_ticks
Valid episode = c2_row.json with no exception and a termination reason (others are listed with valid=False).
"""
import collections
import csv
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = re.compile(r"s4_(observed|privileged|replay)_(\w+?)_(gs_[a-z_]+?)_([A-E])_s(\d+)$")


def tel_index(ep):
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    return tel, {round(x["sim_time"], 3): x for x in tel}


def at(ix, t, key):
    x = ix.get(round(t, 3)) if t is not None else None
    return None if x is None else x.get(key)


def episode(ep, arm):
    m = NAME.search(ep.name)
    row0 = json.load(open(ep / "c2_row.json", encoding="utf-8")) if (ep / "c2_row.json").exists() else {}
    valid = bool(row0) and row0.get("exception") is None and row0.get("terminated_reason") is not None
    r = dict(arm=arm, episode=ep.name, source=m and m.group(1), system=m and m.group(2), scenario=m and m.group(3),
             condition=m and m.group(4), seed=m and int(m.group(5)), valid=valid)
    if not valid:
        return r
    tel, ix = tel_index(ep)
    r["onset_t"] = next((x["sim_time"] for x in tel if x.get("officer_active")), None)
    rl = ep / "c2_intervention" / "recognition_log.jsonl"
    R = [json.loads(l) for l in open(rl, encoding="utf-8")] if rl.exists() else []
    tim = [x for x in R if x.get("kind") == "timing" and x.get("tau") is not None]
    r["compute_start_t"] = min((x["tau"] for x in tim), default=None)
    r["first_track_t"] = min((x["tau"] for x in R if x.get("kind") in ("net", "call") and x.get("tau") is not None),
                             default=None)
    g = [x for x in R if x.get("kind") == "obs" and x.get("cls") in ("STOP", "PROCEED", "SLOW")]
    r["first_gesture_obs_t"] = min((x["rho"] for x in g), default=None)
    st = [x for x in R if x.get("kind") == "state"]
    r["first_slow_t"] = next((x["t"] for x in st if x.get("to") == "SLOW"), None)
    r["first_stop_t"] = next((x["t"] for x in st if x.get("to") == "STOP"), None)
    r["first_release_t"] = next((x["t"] for x in st if x.get("from") == "STOP" and x.get("to") != "STOP"), None)
    r["n_state_transitions"] = len(st)
    il = ep / "c2_intervention" / "intervention_log.jsonl"
    ticks = [x for x in map(json.loads, open(il, encoding="utf-8")) if "t" in x] if il.exists() else []
    c = collections.Counter()
    first = None
    for x in ticks:
        a = x.get("reactive") or {}
        if not a.get("intervened"):
            continue
        d = x.get("directive") or {}
        kind = ("precaution" if d.get("precaution") else
                "stop" if d.get("constraint") == "STOP" else
                "gesture_slow" if d.get("constraint") == "SLOW" else "other")
        c[kind] += 1
        if first is None:
            first = (x["t"], f"{d.get('constraint')}/{kind}/{a.get('phase')}")
    r["first_intervention_t"], r["first_intervention_reason"] = first or (None, None)
    r["intervened_ticks"] = sum(c.values())
    for k in ("precaution", "stop", "gesture_slow", "other"):
        r[f"intervened_{k}_ticks"] = c[k]
    for k in ("compute_start_t", "first_stop_t", "first_intervention_t", "first_release_t"):
        r[k.replace("_t", "_frame")] = at(ix, r[k], "world_frame")
        r[k.replace("_t", "_wall_s")] = at(ix, r[k], "wall_monotonic_s")
    return r


def main():
    rows = []
    for run in sys.argv[1:]:
        run = Path(run)
        for ep in sorted(run.glob("s4_*")):
            rows.append(episode(ep, f"{run.parent.name}/{run.name}"))
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(HERE / "P1_TIMELINE.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    agg = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        k = (r["arm"], r["scenario"])
        a = agg[k]
        a["episodes"] += 1
        a["valid"] += r["valid"]
        if not r["valid"]:
            continue
        a["any_intervention"] += (r.get("intervened_ticks") or 0) > 0
        a["precaution_intervention"] += (r.get("intervened_precaution_ticks") or 0) > 0
        a["stop_accepted"] += r.get("first_stop_t") is not None
        a["stop_intervention"] += (r.get("intervened_stop_ticks") or 0) > 0
        a["gesture_slow_intervention"] += (r.get("intervened_gesture_slow_ticks") or 0) > 0
    out = [dict(arm=k[0], scenario=k[1], **v) for k, v in sorted(agg.items())]
    keys = ["arm", "scenario", "episodes", "valid", "any_intervention", "precaution_intervention", "stop_accepted",
            "stop_intervention", "gesture_slow_intervention"]
    with open(HERE / "P1_CONDITIONS.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    print(len(rows), "episodes")
    for r in out:
        print({k: r.get(k, 0) for k in keys})


if __name__ == "__main__":
    main()
