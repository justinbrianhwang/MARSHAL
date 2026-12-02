"""Directive-state transitions with the recognition outputs that preceded each one (raw logs only).

    python c2_stage4/pilots/state_trace.py <run-dir glob> [...] -> c2_stage4/pilots/STATE_TRACE.csv

One row per manager state transition: time, from -> to, manager rows, and the emitted observations (obs events with
rho in (previous transition, this transition]) summarised as class@track/src/why for the last 4 before the transition.
Also counts per episode: proceed_unconfirmed, far_stop_authority_unconfirmed, distinct tracks with an observation.
"""
import csv
import glob
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def trace(ep):
    ep = Path(ep)
    R = [json.loads(l) for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")]
    obs = sorted((r for r in R if r.get("kind") == "obs"), key=lambda r: r["rho"])
    states = [r for r in R if r.get("kind") == "state"]
    n_unconf = sum(r.get("why") == "proceed_unconfirmed" for r in obs)
    n_far_unconf = sum(r.get("why") == "far_stop_authority_unconfirmed" for r in obs)
    tracks = sorted({r["track"] for r in obs if r.get("track") is not None})
    rows, prev = [], -1.0
    for s in states:
        pre = [o for o in obs if prev < o["rho"] <= s["t"]]
        tag = lambda o: f"{o['cls']}@{o.get('track')}/{o.get('gesture_src') or o.get('gesture') or '-'}" \
                        + (f"/{o['why']}" if o.get("why") else "") + f"/{o.get('h') or 0:.0f}px"
        rows.append({"run": ep.parent.parent.name + "/" + ep.parent.name, "episode": ep.name, "t": s["t"], "from": s["from"], "to": s["to"],
                     "mode": s.get("mode"), "rows": "+".join(s.get("rows") or []),
                     "last_obs": " ; ".join(tag(o) for o in pre[-4:]), "n_proceed_unconfirmed": n_unconf,
                     "n_far_stop_unconfirmed": n_far_unconf, "obs_tracks": " ".join(map(str, tracks))})
        prev = s["t"]
    return rows


if __name__ == "__main__":
    out = [r for pat in sys.argv[1:] for ep in sorted(glob.glob(pat))
           if (Path(ep) / "c2_intervention/recognition_log.jsonl").exists() for r in trace(ep)]
    with open(HERE / "STATE_TRACE.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    print(len(out), "transitions")
