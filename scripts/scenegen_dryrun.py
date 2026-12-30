"""Executor event engine over every VALID scene of a manifest, without a server: a compliant and a never-stopping driver.

    python scripts/scenegen_dryrun.py <manifest.jsonl> <out.csv>
"""
import csv
import json
import os
import sys

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")]
from test_scenegen import _drive  # noqa: E402


def compliant(t, ego):
    rel = [e for e in ego.g.rt["events"] if e["gesture"] == "PROCEED" and e["effective_t"] <= t]
    stop = any(e["gesture"] == "STOP" for e in ego.g.rt["events"])
    return 6.94 if rel and rel[-1]["effective_t"] >= max([e["effective_t"] for e in ego.g.rt["events"] if e["gesture"] == "STOP"] or [-1]) \
        else (0.0 if stop and ego.gap0 - ego.s <= 3.0 else 6.94)


out = []
for l in open(sys.argv[1], encoding="utf-8"):
    sc = json.loads(l)
    if sc["status"] != "VALID":
        continue
    row = dict(scenario_id=sc["scenario_id"], family=sc["evaluator"]["family"],
               expected=">".join(p["action"] for p in sc["expected"]["phases"]))
    for name, fn in (("compliant", compliant), ("never_stop", lambda t, e: 6.94)):
        try:
            _cfg, logs = _drive(sc, fn, horizon=45.0)
            fired = {kw.get("id"): kw.get("by") for n, kw in logs if n in ("gen_command_event", "gen_actor_event") and kw.get("id")}
            pub = [kw["gesture"] for n, kw in logs if n == "gs_directive_event"]
            row[f"{name}_published"] = ">".join(pub)
            row[f"{name}_missing"] = ";".join(e["id"] for e in sc["events"] if e["id"] not in fired)
            row[f"{name}_fallbacks"] = ";".join(k for k, v in fired.items() if v == "fallback")
            row[f"{name}_error"] = ""
        except Exception as ex:  # noqa: BLE001
            row[f"{name}_error"] = f"{type(ex).__name__}: {ex}"
    out.append(row)
with open(sys.argv[2], "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
print(len(out), "scenes")
