"""Overlap of the expanded scenes with the development scenes along separate dimensions (one flag per dimension).

    python scripts/scenegen_overlap_dims.py <out_dir> <dev_glob> [...] -- <label>=<manifest.jsonl> ...

Development scenes = every generated scene an oracle drove before the expanded run (same definition as
scenegen_independence.py). A flag is True when some development scene has the same value of that dimension:
  exact            config_hash (identical configuration)
  semantic         semantic_signature (same situation description, any station)
  behavioural      behaviour signature (cell, motifs, device, commands and their checks, expected phases, occupant)
  geometric        layout station (the approach road and stop line)
  event_sequence   ordered command gestures with their trigger kinds, actor events and expected phases
  parameters       behaviour + difficulty/severity/complexity levels
  layout           layout class (road type and junction arms)
  behaviour_x_station, parameters_x_station   joint combinations
Writes scenes.csv, summary.json.
"""
from __future__ import annotations

import collections
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenegen_diversity import behaviour_sig  # noqa: E402
from scenegen_independence import dev_scenes  # noqa: E402


def _trig(t):
    return t[0] if isinstance(t, list) else t


def dims(sc: dict) -> dict:
    b = behaviour_sig(sc)
    lv = tuple(sorted(sc["levels"].items()))
    st, lc = sc["layout"]["station"], sc["layout"]["layout_class"]
    ev = (tuple((c.get("gesture"), _trig(c.get("trigger")), bool(c.get("after"))) for c in sc.get("commands", [])),
          tuple((a.get("action"), _trig(a.get("trigger"))) for a in sc.get("actor_events", [])),
          tuple(p["action"] for p in (sc.get("expected") or {}).get("phases", [])))
    return dict(exact=sc["config_hash"], semantic=sc["semantic_signature"], behavioural=b, geometric=st,
                event_sequence=json.dumps(ev), parameters=(b, lv), layout=lc,
                behaviour_x_station=(b, st), parameters_x_station=(b, lv, st))


def main():
    i = sys.argv.index("--")
    out_dir, globs, mans = sys.argv[1], sys.argv[2:i], sys.argv[i + 1:]
    os.makedirs(out_dir, exist_ok=True)
    dev = [v["scene"] for v in dev_scenes(globs).values() if "oracle_run" in v["sources"]]
    seen = collections.defaultdict(set)
    for sc in dev:
        for k, v in dims(sc).items():
            seen[k].add(v)
    rows, vals = [], collections.defaultdict(set)
    for m in mans:
        label, path = m.split("=", 1)
        for line in open(path, encoding="utf-8"):
            sc = json.loads(line)
            if sc["status"] != "VALID":
                continue
            d = dims(sc)
            for k, v in d.items():
                vals[k].add(v if not isinstance(v, (list, dict)) else json.dumps(v))
            rows.append(dict(set=label, scenario_id=sc["scenario_id"], **{k: v in seen[k] for k, v in d.items()},
                             behaviour=d["behavioural"], station=d["geometric"], layout_class=d["layout"]))
    keys = list(dims(dev[0]))
    with open(os.path.join(out_dir, "scenes.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    new_cfg = [r for r in rows if not r["exact"] and not r["semantic"]]
    summ = dict(development_scenes=len(dev), development_distinct={k: len(seen[k]) for k in keys}, scenes=len(rows),
                seen_per_dimension={k: sum(r[k] for r in rows) for k in keys},
                not_seen_exact_or_semantic=len(new_cfg),
                among_not_seen={k: sum(r[k] for r in new_cfg) for k in keys},
                profiles_among_not_seen=dict(collections.Counter(
                    "".join("1" if r[k] else "0" for k in keys) for r in new_cfg).most_common()),
                profile_key=keys,
                expanded_distinct={k: len(vals[k]) for k in keys})
    json.dump(summ, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)
    print(json.dumps({k: summ[k] for k in ("development_scenes", "scenes", "seen_per_dimension", "not_seen_exact_or_semantic",
                                          "among_not_seen")}, indent=1))
    print(list(summ["profiles_among_not_seen"].items())[:8])


if __name__ == "__main__":
    main()
