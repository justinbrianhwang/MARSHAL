"""Logged weather vs the requested CARLA preset, for every episode under the given run roots.

    python scripts/scenegen_weather_check.py OUT_CSV RUN_ROOT [RUN_ROOT ...]
"""
import csv, json, os, sys
import carla

out, roots = sys.argv[1], sys.argv[2:]
rows = []
for root in roots:
    for ctl in sorted(os.listdir(root)):
        d = os.path.join(root, ctl)
        if not os.path.isdir(d):
            continue
        for ep in sorted(os.listdir(d)):
            p = os.path.join(d, ep, "result.json")
            if not os.path.exists(p):
                continue
            res = json.load(open(p))["result"]
            want = res["ground_truth"]["W_weather"]
            got = res["condition"]["weather"]
            ref = getattr(carla.WeatherParameters, want)
            fields = [f for f in got if hasattr(ref, f)]          # every logged parameter the preset defines
            diff = {f: (got[f], getattr(ref, f)) for f in fields if abs(got[f] - getattr(ref, f)) > 1e-3}
            rows.append(dict(run_root=os.path.basename(root.rstrip("/\\")), controller=ctl, episode=ep, requested=want, n_fields=len(fields),
                             match=not diff, differences=json.dumps(diff)))
with open(out, "w", newline="") as f:
    w = csv.DictWriter(f, list(rows[0])); w.writeheader(); w.writerows(rows)
print(f"{sum(r['match'] for r in rows)} / {len(rows)} episodes log the requested preset -> {out}")
