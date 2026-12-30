"""Overlap of a scene set with the scenes observed during development (every generated scene executed in CARLA before
the expanded run: oracle development runs and instantiation checks).

    python scripts/scenegen_independence.py <out_dir> <dev_glob> [<dev_glob> ...] -- <label>=<manifest.jsonl> ...

Development set = scenes driven by an oracle; instantiation-only checks are a separate flag.
Each VALID scene gets one exclusive class (first that applies):
  exact_config          its config_hash was executed during development
  same_config_earlier_version   same semantic signature (behaviour + event levels + situation) at the same station and
                        layout class, executed under an earlier manifest version (different config_hash)
  unseen_combination    behaviour observed and station observed, but not in this combination of levels / station
  unseen_geometry       behaviour observed, station (approach) never executed during development
  unseen_behaviour      behaviour signature never executed during development
Independent flags: behaviour_seen, station_seen, layout_class_seen, seed (seed 0 was the development seed; other seeds
are not treated as new behaviour by themselves).
Writes scenes.csv and summary.json.
"""
from __future__ import annotations

import collections
import csv
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenegen_diversity import behaviour_sig  # noqa: E402


def dev_scenes(globs: list) -> dict:
    out = {}
    for g in globs:
        for p in glob.glob(g, recursive=True):
            try:
                d = json.load(open(p, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            sc = d.get("scene") if isinstance(d, dict) else None
            if isinstance(sc, dict) and "config_hash" in sc:
                src = "instantiation" if "instantiate" in p.replace("\\", "/") else "oracle_run"
                out.setdefault(sc["config_hash"], dict(scene=sc, sources=set()))["sources"].add(src)
    return out


def main():
    i = sys.argv.index("--")
    out_dir, globs, mans = sys.argv[1], sys.argv[2:i], sys.argv[i + 1:]
    os.makedirs(out_dir, exist_ok=True)
    dev_all = dev_scenes(globs)
    # what oracle development saw while driving; instantiation checks spawn the scene without an oracle
    dev = {k: v for k, v in dev_all.items() if "oracle_run" in v["sources"]}
    d_beh = {behaviour_sig(v["scene"]) for v in dev.values()}
    d_station = {v["scene"]["layout"]["station"] for v in dev.values()}
    d_lclass = {v["scene"]["layout"]["layout_class"] for v in dev.values()}
    d_sem = {(v["scene"]["semantic_signature"], v["scene"]["layout"]["station"], v["scene"]["layout"]["layout_class"])
             for v in dev.values()}
    d_combo = {(behaviour_sig(v["scene"]), tuple(sorted(v["scene"]["levels"].items())), v["scene"]["layout"]["station"])
               for v in dev.values()}
    rows = []
    for m in mans:
        label, path = m.split("=", 1)
        for line in open(path, encoding="utf-8"):
            sc = json.loads(line)
            if sc["status"] != "VALID":
                continue
            b, st, lc = behaviour_sig(sc), sc["layout"]["station"], sc["layout"]["layout_class"]
            if sc["config_hash"] in dev:
                cls = "exact_config"
            elif (sc["semantic_signature"], st, lc) in d_sem:
                cls = "same_config_earlier_version"
            elif b in d_beh and st in d_station:
                cls = "unseen_combination"
            elif b in d_beh:
                cls = "unseen_geometry"
            else:
                cls = "unseen_behaviour"
            rows.append(dict(set=label, scenario_id=sc["scenario_id"], config_hash=sc["config_hash"], overlap_class=cls,
                             behaviour_seen=b in d_beh, station_seen=st in d_station, layout_class_seen=lc in d_lclass,
                             combo_seen=(b, tuple(sorted(sc["levels"].items())), st) in d_combo,
                             instantiated_in_development=sc["config_hash"] in dev_all,
                             behaviour=b, station=st, layout_class=lc))
    with open(os.path.join(out_dir, "scenes.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    summ = dict(dev_configs_any_execution=len(dev_all), dev_configs=len(dev), dev_behaviours=len(d_beh), dev_stations=sorted(d_station), dev_layout_classes=sorted(d_lclass),
                dev_sources=dict(collections.Counter("+".join(sorted(v["sources"])) for v in dev.values())), per_set={})
    for label in dict.fromkeys(r["set"] for r in rows):
        rs = [r for r in rows if r["set"] == label]
        summ["per_set"][label] = dict(valid=len(rs), classes=dict(collections.Counter(r["overlap_class"] for r in rs)),
                                      behaviour_seen=sum(r["behaviour_seen"] for r in rs),
                                      station_seen=sum(r["station_seen"] for r in rs),
                                      layout_class_seen=sum(r["layout_class_seen"] for r in rs))
    json.dump(summ, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)
    print(json.dumps(summ["per_set"], indent=1))
    print("dev configs", len(dev), "dev behaviours", len(d_beh), "dev stations", len(d_station))


if __name__ == "__main__":
    main()
