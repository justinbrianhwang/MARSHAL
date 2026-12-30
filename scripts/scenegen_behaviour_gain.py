"""VALID candidates and NEW behaviours (scenegen_diversity.behaviour_sig, absent from the VALID set) each open item would
add if it were the only change. python scripts/scenegen_behaviour_gain.py <out_csv> <label>=<manifest.jsonl> ..."""
import csv, json, sys
sys.path.insert(0, __file__.rsplit("scripts", 1)[0] + "scripts")
from scenegen_diversity import behaviour_sig
ITEMS = {
    "precedence (all undecided pairs)": lambda l, r: l == "UNRESOLVED_PRECEDENCE",
    "bus asset": lambda l, r: l == "UNSUPPORTED_ASSET" and "school_bus" in r,
    "firefighter asset": lambda l, r: l == "UNSUPPORTED_ASSET" and "firefighter" in r,
    "early-command legibility": lambda l, r: l == "INVALID_VISIBILITY" and "at the early command" in r,
    "multi-phase evaluator": lambda l, r: l == "EVALUATOR_UNSUPPORTED",
}
BUNDLES = {"every open decision": [n for n in ITEMS if "legib" not in n], "every open decision + early legibility": list(ITEMS)}
out = []
for arg in sys.argv[2:]:
    label, path = arg.split("=", 1)
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    base = {behaviour_sig(r) for r in rows if r["status"] == "VALID"}
    for name, names in [(n, [n]) for n in ITEMS] + list(BUNDLES.items()):
        ok = [r for r in rows if r["status"] != "VALID" and r["validation"]
              and all(any(ITEMS[n](v["label"], v["reason"]) for n in names) for v in r["validation"])]
        out.append(dict(manifest=label, item=name, valid_gain=len(ok), new_behaviours=len({behaviour_sig(r) for r in ok} - base),
                        valid_now=sum(r["status"] == "VALID" for r in rows), behaviours_now=len(base)))
with open(sys.argv[1], "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
