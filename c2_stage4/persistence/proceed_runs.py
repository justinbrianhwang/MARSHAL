"""Consecutive pose-PROCEED runs in recorded observation streams vs telemetry truth (development, evaluation only).

For single-officer scenarios (gs_stop, gs_stop_proceed, gs_occlusion, gs_proceed) every pose observation of a track is
taken in order; a run = maximal sequence of consecutive PROCEED observations of the same track. Truth = telemetry
officer_gesture_id at each observation's rho. A run is FALSE if truth is STOP at all its observations, TRUE if truth is
PROCEED at all. Reported by run length and mean box height band. Question: would requiring k consecutive PROCEED for a
release in the < 100 px band remove false releases, and at what latency cost on true ones?

    python c2_stage4/persistence/proceed_runs.py <episode glob> ... -> PROCEED_RUNS.csv
"""
import bisect, collections, csv, glob, json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOW_END = 17.0
SC = ("gs_stop", "gs_stop_proceed", "gs_occlusion", "gs_proceed")


def episode(ep):
    m = re.search(r"_(gs_[a-z_]+?)_[A-E]_s\d+$", ep.name)
    if not m or m.group(1) not in SC or "replay" in ep.name:          # replay folders duplicate recorded streams
        return []
    tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
    ts = [x["sim_time"] for x in tel]
    truth = lambda t: tel[max(0, bisect.bisect_right(ts, t) - 1)].get("officer_gesture_id")
    R = [json.loads(l) for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")]
    # every observation of a track (any class) and its lost / reacquire events, in capture-time order, up to 17.0 s
    # (the active window end): a run = consecutive pose-PROCEED observations with nothing else of that track between
    ev = [(r["tau"], 0, r) for r in R if r.get("kind") == "obs" and r.get("source") is not None and r["tau"] <= WINDOW_END]
    ev += [(r["tau"], 1, dict(r, source=r.get("track_id"), cls="TRACK_" + r["event"])) for r in R
           if r.get("kind") == "track_event" and r.get("event") in ("lost", "reacquire") and r["tau"] <= WINDOW_END]
    out, by = [], collections.defaultdict(list)
    for _, _, r in sorted(ev, key=lambda x: (x[0], x[1])):
        by[r["source"]].append(r)
    for src, L in by.items():
        run = []
        for o in L + [None]:
            if o is not None and o["cls"] == "PROCEED" and o.get("gesture_src") == "pose":
                run.append(o); continue
            if run:
                tr = {truth(r["tau"]) for r in run}                    # truth at capture time (REV3-3)
                h = sum(r.get("h") or 0 for r in run) / len(run)
                out.append(dict(run_dir=ep.parent.name, episode=ep.name, scenario=m.group(1), source=src,
                                t0=run[0]["tau"], length=len(run), mean_h=round(h, 1),
                                band="<100" if h < 100 else ">=100",
                                truth="FALSE" if tr == {"STOP"} else "TRUE" if tr == {"PROCEED"} else "MIXED",
                                ended_by=o["cls"] if o else "END"))
            run = []
    return out


rows = [r for pat in sys.argv[1:] for ep in sorted(glob.glob(pat)) if (Path(ep) / "strict_telemetry.json").exists()
        and (Path(ep) / "c2_intervention/recognition_log.jsonl").exists() for r in episode(Path(ep))]
with open(HERE / "PROCEED_RUNS.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
c = collections.Counter((r["band"], r["truth"], min(r["length"], 4)) for r in rows)
print("true runs >= 3:", sum(r["truth"] == "TRUE" and r["length"] >= 3 for r in rows), "/", sum(r["truth"] == "TRUE" for r in rows),
      "max false run:", max((r["length"] for r in rows if r["truth"] == "FALSE"), default=0))
print("episodes", len({r["episode"] for r in rows}), "runs", len(rows))
for k in sorted(c): print(k, c[k])
