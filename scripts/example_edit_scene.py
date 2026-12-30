"""Copy one scene out of a manifest, change one event, and write a one-row manifest.
    python scripts/example_edit_scene.py <manifest.jsonl> <scenario_id> <out manifest.jsonl>"""
import json, sys
src, sid, out = sys.argv[1:4]
row = next(r for r in map(json.loads, open(src, encoding="utf-8")) if r["scenario_id"] == sid)
print("events before:", json.dumps(row["events"])[:600])
print("entities:", [(e.get("id"), e.get("kind") or e.get("role")) for e in row["entities"]][:8])
for ev in row["events"]:
    tr = ev.get("trigger", {})
    if tr.get("type") == "stopped_for":           # make the officer hold the car twice as long before waving it on
        tr["value"] = round(tr["value"] * 2, 2)
        tr["fallback_after_s"] = round(tr["fallback_after_s"] + tr["value"] / 2, 2)
        print("changed:", json.dumps(ev)[:300])
row["scenario_id"] = sid + "-edit"
open(out, "w", encoding="utf-8").write(json.dumps(row) + "\n")
