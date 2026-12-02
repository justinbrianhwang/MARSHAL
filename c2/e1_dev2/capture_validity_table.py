"""Tabulate validity.json of every captured episode -> CAPTURE_VALIDITY.csv (one row per episode)."""
import csv
import json
from pathlib import Path

rows = []
for vp in sorted(Path(__file__).resolve().parent.glob("capture_v1/*/*/*/validity.json")):
    v = json.loads(vp.read_text(encoding="utf-8"))
    ep = json.loads((vp.parent / "episode.json").read_text(encoding="utf-8"))
    r = {"set": vp.parts[-4], "cell": vp.parts[-3], "episode": vp.parts[-2], "town": ep.get("actual_town"),
         "valid": v["valid"], "missing_ticks_deviation": v.get("deviation_frames_missing_ticks", 0),
         "failed_items": " ".join(c["name"] for c in v["checks"] if not c["pass"])}
    for c in v["checks"]:
        if c["name"] == "visibility":
            r["primary_visible_frames"] = c["measured"].get("primary_visible_frames")
        if c["name"] == "occlusion_reidentification":
            r["occlusion_hidden_runs"] = json.dumps(c["measured"].get("hidden_runs"))
    rows.append(r)
keys = []
for r in rows:
    keys += [k for k in r if k not in keys]
with open(Path(__file__).resolve().parent / "CAPTURE_VALIDITY.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=keys)
    w.writeheader()
    w.writerows(rows)
print(len(rows), "episodes;", sum(r["valid"] for r in rows), "valid")
