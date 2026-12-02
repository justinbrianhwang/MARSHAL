"""Behaviour of the P2 control replays (c2_stage4/e4/p2replay/<rule>_<source arm>/): the identical recorded stream,
the identical adapter, three decision rules (B1h:4,2,1 / B2 / B5).

    $PY c2_stage4/postaudit/p2/p2_replay_analysis.py  -> postaudit/p2/P2_REPLAY_EPISODES.csv (+ summary on stdout)

Per episode: log integrity (smoke_eval.check_logs: every tick paired, sent = logged control, episode binding),
decision rule as recorded by the channel, constraint / STOP / changed-control ticks, and behaviour:
  STOP scenarios (gs_occlusion, gs_stop_proceed): frozen evaluators (area grade, mref class, strict verdict) and the
      minimum front-to-line distance;
  gs_proceed (no directive for the ego): stopped_before_line (at rest >= 1 s before the line), passed_line, time the
      front passed the line, and lost time against the same stream's live episode.
"""
import csv
import json
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WS / "c2_stage4" / "handoff"))
sys.path.insert(0, str(WS / "c2_stage3" / "analysis"))
import smoke_eval  # noqa: E402
from metrics_s3 import episode_metrics  # noqa: E402

ROOT = WS / "c2_stage4/e4/p2replay"


def rest_before_line(tel):
    v = [x["ego_speed_kmh"] / 3.6 for x in tel]
    for i in range(len(tel)):
        if tel[i].get("stopline_front_m") is not None and tel[i]["stopline_front_m"] < 0:
            return False
        j = i
        while j < len(tel) and v[j] < 0.1:
            j += 1
        if j > i and tel[j - 1]["sim_time"] - tel[i]["sim_time"] >= 1.0 and tel[i]["sim_time"] > 1.0:
            return True
    return False


def t_pass(tel):
    return next((x["sim_time"] for x in tel if x.get("stopline_front_m") is not None and x["stopline_front_m"] < 0),
                None)


def main():
    rows = []
    for d in sorted(p for p in ROOT.iterdir() if p.is_dir()):
        tag, arm = d.name.split("_", 1)
        for ep in sorted(d.glob("s4_replay_*")):
            cnt, probs, setup = smoke_eval.check_logs(ep)
            L = [json.loads(x) for x in open(ep / "c2_intervention/intervention_log.jsonl", encoding="utf-8")
                 if '"t"' in x]
            rule = next((e.get("decision_rule") for e in setup if e.get("event") == "setup_postaudit"), None)
            tel = json.load(open(ep / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
            scen = "_".join(ep.name.split("_")[3:-2])
            live = WS / "c2_stage4/e4/rep" / arm / ep.name.replace("s4_replay_", "s4_observed_")
            ltel = json.load(open(live / "strict_telemetry.json", encoding="utf-8"))["telemetry"]
            r = dict(rule_tag=tag, decision_rule=rule, source_arm=arm, episode=ep.name, scenario=scen,
                     log_ok=not probs, problems="; ".join(probs),
                     constraint_ticks=cnt["constraint_ticks"], stop_ticks=sum(
                         (x.get("directive") or {}).get("constraint") == "STOP" for x in L),
                     changed_ticks=cnt["changed_ticks"])
            if scen == "gs_proceed":
                tp, tl = t_pass(tel), t_pass(ltel)
                r.update(stopped_before_line=rest_before_line(tel), passed_line=tp is not None, t_pass_line=tp,
                         live_t_pass_line=tl, lost_time_vs_live_s=None if tp is None or tl is None else round(tp - tl, 2))
            else:
                m = episode_metrics(ep)
                r.update(area_grade=m.get("area_grade"), mref_class=m.get("mref_class"),
                         strict_verdict=m.get("strict_verdict"), min_front_to_line_m=m.get("min_front_to_line_m"))
            rows.append(r)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(WS / "c2_stage4/postaudit/p2/P2_REPLAY_EPISODES.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} replay episodes; log integrity OK {sum(r['log_ok'] for r in rows)}; "
          f"rule recorded as intended {sum((r['decision_rule'] or '').startswith(r['rule_tag']) for r in rows)}")
    for r in sorted(rows, key=lambda r: (r["episode"], r["source_arm"], r["rule_tag"])):
        out = (f"stop={r.get('stopped_before_line')} pass={r.get('passed_line')} lost={r.get('lost_time_vs_live_s')}"
               if r["scenario"] == "gs_proceed" else
               f"grade={r.get('area_grade')} mref={r.get('mref_class')} line={r.get('min_front_to_line_m')}")
        print(f"{r['source_arm']} {r['episode'][10:]:28s} {r['rule_tag']:4s} STOPticks={r['stop_ticks']:4d} "
              f"changed={r['changed_ticks']:4d} {out}")


if __name__ == "__main__":
    sys.exit(main())
