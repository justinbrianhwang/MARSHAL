"""Extract the recorded Qwen2.5-VL query latencies and failure rate from the pilot episodes (inputs to the replay).

    python replay/extract_observation_model.py   -> replay/observation_model.json
"""
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
PILOT = HERE.parent / "gesture_pilot_20261125" / "raw_runs"
lat, nq, ne, eps = [], 0, 0, []
for ev_path in sorted(PILOT.glob("**/events.json")):
    if "Qwen2.5" not in str(ev_path):
        continue
    ev = json.load(open(ev_path, encoding="utf-8"))
    ev = ev["events"] if isinstance(ev, dict) else ev
    for e in ev:
        if e.get("name") == "vlm_query_summary":
            p = e["payload"]
            lat += [x for x in p.get("latencies") or [] if isinstance(x, (int, float))]
            nq += p["n_queries"]
            ne += p["n_errors"]
            eps.append(ev_path.parent.relative_to(PILOT).as_posix())
lat.sort()
q = lambda f: lat[min(len(lat) - 1, int(f * len(lat)))]
out = dict(source="gesture pilot Qwen2.5-VL episodes, events.json vlm_query_summary", episodes=eps,
           n_latencies=len(lat), latency_mean=round(statistics.mean(lat), 3), latency_median=round(q(0.5), 3),
           latency_p95=round(q(0.95), 3), latency_max=round(lat[-1], 3), n_queries=nq, n_errors=ne,
           failure_rate=round(ne / nq, 4), latencies=lat,
           note="latencies are wall-clock seconds of queries that returned; the simulator was paused during queries")
(HERE / "replay" / "observation_model.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print({k: v for k, v in out.items() if k not in ("latencies", "episodes")}, len(eps), "episodes")
