"""Observable target association (Section 4): dataset and results on recorded live streams.

Scenarios where the visible person is NOT the ego's authority: gs_other_approach (officer directs the crossing road),
gs_adjacent_visible (officer directs the adjacent lane, pixel-equivalent to gs_stop), gs_civilian (a civilian
gesturing), gs_absent (no officer). Any STOP / DETOUR acceptance there is an incorrect acceptance; a SLOW flagged as
precaution is an approach precaution, reported separately (precaution is kept separate from acceptance).

Outputs (c2_stage4/assoc/):
  ASSOC_OBS.csv       dataset: one row per delivered observation (episode, arm, scenario, track, tau, rho, class,
                      gesture source, box height, reason) - the observable cues the channel had
  ASSOC_EPISODES.csv  per episode: incorrect STOP/DETOUR acceptance (+ time), precaution SLOW (+ seconds active),
                      gesture SLOW, constraint at episode end, explicit-uncertainty counts (RETARGET / UNSURE / precaution
                      observations), release rows
  ASSOC_SUMMARY.csv   per (pilot/arm, scenario)
    python c2_stage4/assoc/assoc_results.py [run dir ...]
"""
import collections
import csv
import glob
import json
import re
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
SC = ("gs_other_approach", "gs_adjacent_visible", "gs_civilian", "gs_absent")
DEFAULT = [f"e4/{p}/{a}" for p, arms in (("pilot2", ("S3", "C4", "D4")), ("pilot3", ("C4", "D4")), ("pilot4", ("C4", "D4")))
           for a in arms] + ["e4/rep/S3", "e4/rep/C4", "e4/rep/D4", "e4/rep/N4"]


def main():
    runs = sys.argv[1:] or DEFAULT
    obs_rows, eps = [], []
    for run in runs:
        for ep in sorted(glob.glob(str(ROOT / run / "s[34]_*"))):
            ep = Path(ep)
            m = re.search(r"_(gs_[a-z_]+?)_[A-E]_s(\d+)$", ep.name)
            if not m or m.group(1) not in SC or not _valid(ep):
                continue
            scen, seed = m.groups()
            R = [json.loads(l) for l in open(ep / "c2_intervention/recognition_log.jsonl", encoding="utf-8")]
            il = [json.loads(l) for l in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8")]
            il = [r for r in il if "t" in r]
            cnt = collections.Counter()
            for o in R:
                if o.get("kind") != "obs":
                    continue
                src = o.get("gesture_src")
                cnt[o["cls"]] += 1
                cnt["precaution_obs"] += src in ("net_precaution", "vlm_precaution")
                box = o.get("box") or []
                obs_rows.append(dict(run=run, episode=ep.name, scenario=scen, seed=seed, track=o.get("track"),
                                     tau=o.get("tau"), rho=o.get("rho"), cls=o["cls"], gesture_src=src,
                                     h_px=o.get("h") or (round(box[3] - box[1], 1) if len(box) == 4 else None),
                                     why=o.get("why")))
            states = [r for r in R if r.get("kind") == "state"]
            first = lambda c: next((s["t"] for s in states if s.get("to") == c), None)  # noqa: E731
            t_det = min([t for t in (first("DETOUR_LEFT"), first("DETOUR_RIGHT")) if t is not None], default=None)
            prec_s = sum(0.05 for r in il if (r.get("directive") or {}).get("constraint") == "SLOW"
                         and (r.get("directive") or {}).get("precaution"))
            gslow_s = sum(0.05 for r in il if (r.get("directive") or {}).get("constraint") == "SLOW"
                          and not (r.get("directive") or {}).get("precaution"))
            rows = collections.Counter(x for s in states for x in (s.get("rows") or []) if x)
            end = (il[-1].get("directive") or {}).get("constraint") if il else None
            eps.append(dict(run=run, episode=ep.name, scenario=scen, seed=seed,
                            incorrect_stop=first("STOP") is not None, incorrect_stop_t=first("STOP"),
                            incorrect_detour=t_det is not None, incorrect_detour_t=t_det,
                            precaution_slow_s=round(prec_s, 2), gesture_slow_s=round(gslow_s, 2), end_constraint=end,
                            obs_STOP=cnt["STOP"], obs_PROCEED=cnt["PROCEED"], obs_RETARGET=cnt["RETARGET"],
                            obs_UNSURE=cnt["UNSURE"], obs_precaution=cnt["precaution_obs"],
                            obs_NO_AUTHORITY=cnt["NO_AUTHORITY"],
                            release_A5_retarget=rows["A5"], release_A6_exit=rows["A6"], release_A4_proceed=rows["A4"],
                            release_A2P=rows["A2P"]))
    summ = []
    groups = collections.defaultdict(list)
    for e in eps:
        groups[(e["run"], e["scenario"])].append(e)
    for (run, scen), E in sorted(groups.items()):
        summ.append(dict(run=run, scenario=scen, episodes=len(E),
                         incorrect_stop=sum(e["incorrect_stop"] for e in E),
                         incorrect_detour=sum(e["incorrect_detour"] for e in E),
                         precaution_episodes=sum(e["precaution_slow_s"] > 0 for e in E),
                         precaution_s_total=round(sum(e["precaution_slow_s"] for e in E), 2),
                         gesture_slow_episodes=sum(e["gesture_slow_s"] > 0 for e in E),
                         constraint_at_end=sum(e["end_constraint"] not in (None, "NONE") for e in E),
                         retarget_obs=sum(e["obs_RETARGET"] for e in E), unsure_obs=sum(e["obs_UNSURE"] for e in E)))
    for name, data in (("ASSOC_OBS.csv", obs_rows), ("ASSOC_EPISODES.csv", eps), ("ASSOC_SUMMARY.csv", summ)):
        if not data:
            continue
        keys = list(dict.fromkeys(k for r in data for k in r))
        with open(HERE / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader()
            w.writerows(data)
    print(len(obs_rows), "observations,", len(eps), "episodes")
    for s in summ:
        print(s)


if __name__ == "__main__":
    main()
