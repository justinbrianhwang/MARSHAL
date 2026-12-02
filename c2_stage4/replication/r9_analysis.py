"""Section 9: Reactive Control (C) vs Plan Patching (D) vs selector (E) on identical replayed streams (e4/rep/R9).

Selector equivalence, per E tick: whenever the directive constraint is STOP or SLOW, the selected mechanism must be
REACTIVE / REACTIVE_HOLD and the applied control must equal the Reactive adapter's output on that tick.
Stream identity: first STOP time and first release time of each replay equal those of the live stream it replays.
Outcomes: stop-line measures (pilot_summary definitions), per mechanism.
    python c2_stage4/replication/r9_analysis.py -> R9_EPISODES.csv, R9_SELECTOR_CHECK.csv
"""
import csv
import glob
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _valid(ep):
    """Completed episode: c2_row.json present with no exception (infrastructure failures are rerun, never analysed)."""
    import json as _j
    p = Path(ep) / "c2_row.json"
    if not p.exists():
        return False
    r = _j.load(open(p, encoding="utf-8"))
    return r.get("exception") is None and r.get("terminated_reason") is not None
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "pilots"))
from pilot_summary import summarise  # noqa: E402


def selector_check(ep):
    n = bad_sel = bad_out = 0
    for line in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8"):
        r = json.loads(line)
        con = (r.get("directive") or {}).get("constraint")
        if "t" not in r or con not in ("STOP", "SLOW"):
            continue
        n += 1
        if r.get("selected") not in ("REACTIVE", "REACTIVE_HOLD"):
            bad_sel += 1
            continue
        a, oc = r.get("reactive") or {}, r.get("output_control")
        if oc is None or a.get("out_brake") is None or any(abs(x - y) > 1e-6 for x, y in
                                                         zip(oc, (a["out_throttle"], a["out_brake"], a["out_steer"]))):
            bad_out += 1
    return n, bad_sel, bad_out


def main():
    rows, chk = [], []
    for ep in sorted(glob.glob(str(ROOT / "e4/rep/R9/s[34]_*"))):
        ep = Path(ep)
        if not _valid(ep):
            continue
        r = summarise(ep)
        live = ROOT / "e4/pilot4/C4" / f"s4_observed_{r['system']}_{r['scenario']}_C_s{r['seed']}"
        lv = summarise(live) if live.exists() else {}
        r.update(live_stop_t=lv.get("stop_t"), live_release_t=lv.get("release_t"),
                 same_stop_t=lv.get("stop_t") == r["stop_t"], same_release_t=lv.get("release_t") == r["release_t"])
        rows.append(r)
        if r["condition"] == "E":
            n, bs, bo = selector_check(ep)
            chk.append(dict(episode=ep.name, constraint_ticks=n, non_reactive_selected=bs, output_differs_from_reactive=bo))
    for name, data in (("R9_EPISODES.csv", rows), ("R9_SELECTOR_CHECK.csv", chk)):
        if not data:
            continue
        keys = list(dict.fromkeys(k for r in data for k in r))
        with open(HERE / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(data)
    print(len(rows), "replay episodes;", sum(c["constraint_ticks"] for c in chk), "E constraint ticks;",
          sum(c["non_reactive_selected"] + c["output_differs_from_reactive"] for c in chk), "selector violations")
    for r in rows:
        print(r["system"], r["scenario"], r["condition"], "stop", r["stop_t"], "live", r["live_stop_t"],
              "minline", r["min_line_before_release_m"], r["strict_v2_verdict"])


if __name__ == "__main__":
    main()
