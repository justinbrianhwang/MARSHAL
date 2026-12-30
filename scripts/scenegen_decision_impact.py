"""VALID scenes each open decision would add (candidates whose every rejection reason is resolved by that decision, or by
that decision together with the others in a bundle). python scripts/scenegen_decision_impact.py <out_csv> <manifest>..."""
import collections, csv, json, re, sys
ITEMS = {
    "officer_vs_flagger": lambda l, r: l == "UNRESOLVED_PRECEDENCE" and "officer-flagger" in r,
    "flagger_vs_device": lambda l, r: l == "UNRESOLVED_PRECEDENCE" and re.search(r"flagger-control_device|control_device-flagger", r),
    "stop_arm_pairs": lambda l, r: l == "UNRESOLVED_PRECEDENCE" and "stop_arm" in r,
    "responder_pairs": lambda l, r: l == "UNRESOLVED_PRECEDENCE" and "responder" in r and "stop_arm" not in r,
    "bus_asset": lambda l, r: l == "UNSUPPORTED_ASSET" and "school_bus" in r,
    "firefighter_asset": lambda l, r: l == "UNSUPPORTED_ASSET" and "firefighter" in r,
    "multi_phase_evaluator": lambda l, r: l == "EVALUATOR_UNSUPPORTED",
    "early_command_legibility": lambda l, r: l == "INVALID_VISIBILITY" and "at the early command" in r,
}
BUNDLES = {"all precedence": ["officer_vs_flagger", "flagger_vs_device", "stop_arm_pairs", "responder_pairs"],
           "bus (asset + its precedence)": ["bus_asset", "stop_arm_pairs"],
           "responder (asset + its precedence)": ["firefighter_asset", "responder_pairs"],
           "officer_vs_flagger + early legibility": ["officer_vs_flagger", "early_command_legibility"],
           "responder (asset + precedence) + early legibility": ["firefighter_asset", "responder_pairs", "early_command_legibility"],
           "every open decision": [k for k in ITEMS if k != "early_command_legibility"],
           "every open decision + early legibility": list(ITEMS)}
out = []
for path in sys.argv[2:]:
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    rej = [r for r in rows if r["status"] != "VALID"]
    def gain(names):
        return sum(1 for r in rej if r["validation"] and all(any(ITEMS[n](v["label"], v["reason"]) for n in names) for v in r["validation"]))
    def touched(names):
        return sum(1 for r in rej if any(any(ITEMS[n](v["label"], v["reason"]) for n in names) for v in r["validation"]))
    valid = [r for r in rows if r["status"] == "VALID"]
    for n in ITEMS:
        out.append(dict(manifest=path, item=n, candidates_with_reason=touched([n]), valid_gain_alone=gain([n])))
    for b, ns in BUNDLES.items():
        out.append(dict(manifest=path, item="BUNDLE " + b, candidates_with_reason=touched(ns), valid_gain_alone=gain(ns)))
    ph = collections.Counter(tuple(p["action"] for p in r["expected"]["phases"]) for r in valid)
    out.append(dict(manifest=path, item="VALID with an ungraded SLOW phase", candidates_with_reason=sum(n for k, n in ph.items() if "SLOW" in k), valid_gain_alone=""))
    out.append(dict(manifest=path, item="VALID with a DETOUR phase", candidates_with_reason=sum(n for k, n in ph.items() if "DETOUR" in k), valid_gain_alone=""))
with open(sys.argv[1], "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
for o in out: print(o["manifest"][-30:], o["item"], o["candidates_with_reason"], o["valid_gain_alone"])
