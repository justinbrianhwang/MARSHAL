import csv, json, sys
D = "reports/scenario_generation/data"
ids = open(f"{D}/stage4/sample_ids_postfix.txt").read().split()
M = {json.loads(l)["scenario_id"]: json.loads(l) for l in open(f"{D}/seed_0/manifest.jsonl", encoding="utf-8")}
with open(f"{D}/stage4/sample_postfix.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["scenario_id", "cell", "motif_set", "perturbation", "D", "S", "C", "device", "station", "layout_class", "weather",
                "expected", "family", "d_trigger_m", "t_react_s", "occupant", "config_hash", "status_now"])
    for i in ids:
        s = M[i]
        w.writerow([i, s["cell"], "+".join(map(str, s["motif_set"])), s.get("perturbation") or "", s["levels"]["D"], s["levels"]["S"],
                    s["levels"]["C"], s["device"], s["layout"]["station"], s["layout"]["layout_class"], s["environment"]["weather"],
                    ">".join(p["action"] for p in s["expected"]["phases"]), s["evaluator"]["family"], s["timing"]["d_trigger_m"],
                    s["timing"]["t_react_s"], (s.get("severity") or {}).get("occupant") or "", s["config_hash"], s["status"]])
print(len(ids))
