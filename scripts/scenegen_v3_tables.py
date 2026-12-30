"""Tables for the v3 expanded run: execution, results by dimension, development overlap split, behaviours.

usage: scenegen_v3_tables.py <out_dir> <independence scenes.csv> <label>=<manifest>,<eval.csv>,<run root> ...

Writes
  execution.csv        per set x controller: scenes locked, episodes with a result, first-attempt exceptions, retries,
                       INVALID scenes, EVALUATED, mean / p95 runtime
  by_dimension.csv     per controller x dimension x value: scenes, G3, G2, G1, G0, INVALID, G3 share
  overlap_split.csv    per controller x development-overlap class (and seen / not seen): the same counts
  behaviours.csv       per behaviour: scenes, stations, layout classes, G3 per controller, min grade per controller
Grades are read from the eval CSVs (scripts/scenegen_eval.py); nothing is recomputed.
"""
from __future__ import annotations

import collections
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenegen_diversity import behaviour_sig  # noqa: E402
from scenegen_diversity_v3 import dims  # noqa: E402

CTLS = ("oracle", "oracle_exp")
SEEN = {"exact_config", "same_config_earlier_version"}


def label_of(r):
    if r is None:
        return "missing"
    if r.get("scene_valid") not in ("True", "true", "1"):
        return "INVALID"
    if r.get("ext_final_status") != "EVALUATED":
        return "UNRESOLVED"
    return r["ext_final_grade"]


def counts(labels):
    c = collections.Counter(labels)
    n = len(labels)
    ev = sum(c[g] for g in ("G3", "G2", "G1", "G0"))
    return dict(scenes=n, G3=c["G3"], G2=c["G2"], G1=c["G1"], G0=c["G0"], INVALID=c["INVALID"],
                UNRESOLVED=c["UNRESOLVED"], missing=c["missing"], g3_share_of_evaluated=round(c["G3"] / ev, 4) if ev else "")


def pct(vals, p):
    vals = sorted(vals)
    if not vals:
        return ""
    return round(vals[min(len(vals) - 1, int(round((len(vals) - 1) * p)))], 2)


def write(path, rows):
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, keys)
        w.writeheader()
        w.writerows(rows)


def main(argv):
    out, indep = argv[0], argv[1]
    os.makedirs(out, exist_ok=True)
    overlap = {r["scenario_id"]: r for r in csv.DictReader(open(indep, encoding="utf-8"))}
    execution, scenes = [], []
    for arg in argv[2:]:
        label, rest = arg.split("=", 1)
        man, ev_path, root = rest.split(",")
        lock = json.load(open(os.path.join(root, "run_lock.json"), encoding="utf-8"))
        locked = {s["scenario_id"] for s in lock["scenes"]}
        rows = {r["scenario_id"]: r for r in (json.loads(l) for l in open(man, encoding="utf-8")) if r["scenario_id"] in locked}
        ev = collections.defaultdict(dict)
        for r in csv.DictReader(open(ev_path, encoding="utf-8")):
            ev[r["scenario_id"]][r["controller"]] = r
        log = [json.loads(l) for l in open(os.path.join(root, "run_log.jsonl"), encoding="utf-8")]
        for ctl in CTLS:
            lg = [x for x in log if x.get("controller") == ctl]
            first = [x for x in lg if not x.get("attempt")]
            done = [x for x in lg if x.get("exception") is None]
            rt = [float(x["runtime_s"]) for x in done if x.get("runtime_s") is not None]
            labs = [label_of(ev.get(s, {}).get(ctl)) for s in rows]
            execution.append(dict(set=label, controller=ctl, scenes_locked=len(rows), log_entries=len(lg),
                                  first_attempt_exceptions=sum(1 for x in first if x.get("exception")),
                                  retries=sum(1 for x in lg if x.get("attempt")),
                                  episodes_with_result=sum(1 for s in rows if ev.get(s, {}).get(ctl)),
                                  INVALID=labs.count("INVALID"), EVALUATED=sum(l in ("G3", "G2", "G1", "G0") for l in labs),
                                  runtime_mean_s=round(sum(rt) / len(rt), 2) if rt else "", runtime_p95_s=pct(rt, .95)))
        for sid, sc in rows.items():
            d = dims(sc)
            o = overlap.get(sid, {})
            d.update(set=label, overlap_class=o.get("overlap_class", "unknown"),
                     development=("seen" if o.get("overlap_class") in SEEN else "not_seen"),
                     behaviour=behaviour_sig(sc))
            for ctl in CTLS:
                d[ctl] = label_of(ev.get(sid, {}).get(ctl))
            d["scenario_id"] = sid
            scenes.append(d)
    write(os.path.join(out, "execution.csv"), execution)
    write(os.path.join(out, "scene_grades.csv"), scenes)
    dim_names = ["set", "coverage_cell", "motif_set", "difficulty_D", "severity_S", "complexity_C", "authority",
                 "gesture", "event_sequence", "road_geometry", "layout_station", "expected_behaviour", "device",
                 "weather", "hazards"]
    by_dim = []
    for ctl in CTLS:
        for dn in dim_names:
            groups = collections.defaultdict(list)
            for s in scenes:
                groups[str(s[dn])].append(s[ctl])
            for val, labs in sorted(groups.items()):
                by_dim.append(dict(controller=ctl, dimension=dn, value=val, **counts(labs)))
    write(os.path.join(out, "by_dimension.csv"), by_dim)
    split = []
    for ctl in CTLS:
        for key in ("overlap_class", "development"):
            groups = collections.defaultdict(list)
            for s in scenes:
                groups[s[key]].append(s[ctl])
            for val, labs in sorted(groups.items()):
                split.append(dict(controller=ctl, grouping=key, value=val, **counts(labs)))
        split.append(dict(controller=ctl, grouping="all", value="all", **counts([s[ctl] for s in scenes])))
    write(os.path.join(out, "overlap_split.csv"), split)
    beh = collections.defaultdict(list)
    for s in scenes:
        beh[s["behaviour"]].append(s)
    order = {"G0": 0, "G1": 1, "G2": 2, "G3": 3}
    brows = []
    for b, ss in sorted(beh.items(), key=lambda kv: -len(kv[1])):
        r = dict(behaviour=b, scenes=len(ss), sets=len({s["set"] for s in ss}), stations=len({s["layout_station"] for s in ss}),
                 layout_classes=len({s["road_geometry"] for s in ss}), cell=ss[0]["coverage_cell"],
                 expected=ss[0]["expected_behaviour"], event_sequence=ss[0]["event_sequence"])
        for ctl in CTLS:
            labs = [s[ctl] for s in ss]
            graded = [order[l] for l in labs if l in order]
            r[f"g3_{ctl}"] = labs.count("G3")
            r[f"min_grade_{ctl}"] = f"G{min(graded)}" if graded else ""
            r[f"invalid_{ctl}"] = labs.count("INVALID")
        brows.append(r)
    write(os.path.join(out, "behaviours.csv"), brows)
    for ctl in CTLS:
        print(ctl, counts([s[ctl] for s in scenes]),
              "behaviours all-G3:", sum(1 for r in brows if r[f"g3_{ctl}"] == r["scenes"]), "/", len(brows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
