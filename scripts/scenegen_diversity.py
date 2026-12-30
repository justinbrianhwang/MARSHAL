"""Diversity / growth accounting of generator outputs (offline part of the funnel).

    python scripts/scenegen_diversity.py <out_csv> <label>=<manifest.jsonl> ...

Per manifest:
  candidates                 every realised candidate
  unique_configurations      distinct config_hash among all candidates
  valid                      offline-valid (status VALID)
  valid_unique_configurations
  semantic_distinct          distinct generator semantic signatures among VALID (situation: givers, commands, phases,
                             device, occupant, weather, difficulty choice, a_ref, background count, station)
  behaviour_distinct         distinct behaviour signatures among VALID: what the car must do and why (cell, motif set,
                             expected phases, commands with giver kind / gesture / addressee / clarity, authority checks,
                             device, severity occupant). No geometry, weather or background
  geometric_distinct         distinct (behaviour signature, layout class) pairs among VALID
  test_configurations        distinct (behaviour signature, difficulty / severity / complexity levels) among VALID
  test_configurations_x_layout_class   the same, per layout class (equals VALID when no scene differs only in
                             continuous values or position within a class)
  stations                   distinct stations (approaches) among VALID
  layout_classes             distinct layout classes among VALID
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys


def behaviour_sig(sc: dict) -> str:
    givers = {e["id"]: e.get("giver") for e in sc.get("entities", []) if e.get("kind") == "authority_person"}
    cmds = sorted((givers.get(c.get("giver"), c.get("giver")), c.get("gesture"), c.get("addressee", "ego"), c.get("clear", True),
                   json.dumps(c.get("checks"), sort_keys=True)) for c in sc.get("commands", []))
    sig = dict(cell=sc.get("cell"), motifs=sc.get("motif_set"), device=sc.get("device"), cmds=cmds,
               phases=[p["action"] for p in (sc.get("expected") or {}).get("phases", [])],
               occupant=(sc.get("severity") or {}).get("occupant"))
    return hashlib.sha256(json.dumps(sig, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _lv(r):
    return tuple(sorted(r["levels"].items()))


def stats(path: str) -> dict:
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    v = [r for r in rows if r["status"] == "VALID"]
    return dict(candidates=len(rows), unique_configurations=len({r["config_hash"] for r in rows}), valid=len(v),
                valid_unique_configurations=len({r["config_hash"] for r in v}),
                semantic_distinct=len({r["semantic_signature"] for r in v}),
                behaviour_distinct=len({behaviour_sig(r) for r in v}),
                geometric_distinct=len({(behaviour_sig(r), r["layout"]["layout_class"]) for r in v}),
                test_configurations=len({(behaviour_sig(r), _lv(r)) for r in v}),
                test_configurations_x_layout_class=len({(behaviour_sig(r), _lv(r), r["layout"]["layout_class"]) for r in v}),
                stations=len({r["layout"]["station"] for r in v}), layout_classes=len({r["layout"]["layout_class"] for r in v}),
                behaviour_set=sorted({behaviour_sig(r) for r in v}))


if __name__ == "__main__":
    out = []
    sets = {}
    for arg in sys.argv[2:]:
        label, path = arg.split("=", 1)
        s = stats(path); sets[label] = set(s.pop("behaviour_set")); out.append(dict(label=label, **s))
    for o in out:   # behaviours not present in the matching default set (same seed): real behavioural growth
        base = o["label"].replace("layoutx", "default").replace("expanded", "default")   # same version prefix and seed
        base = base if base in sets else None
        o["behaviours_not_in_default"] = len(sets[o["label"]] - sets[base]) if base and base != o["label"] else ""
    with open(sys.argv[1], "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
    for o in out:
        print(o)
