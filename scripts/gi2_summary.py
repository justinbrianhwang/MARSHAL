"""Compact tables of the second-round closed-loop runs (remote camera-language controllers).

    python scripts/gi2_summary.py <analysis/cl dir> <out dir>

Reads the frozen-evaluator outputs (s1, s13, s5, markoff: episodes.csv, effects.csv, paired_correct.csv) and
timing/vlm_episode_timing.csv. Writes:
  outcomes.csv          set x controller x condition: n, stopped at least once, at rest before the line at the end, went through, G3
  effects_compact.csv   Stage 1 contrasts on the binary measure "stopped": discordant and concordant block counts, exact p
  paired_compact.csv    STOP (A2) and GO (A3) both correct, by definition and pair set
  signal_cases.csv      six signal situations (green/red x no person, STOP, GO) x input mode: outcomes
  stop_classes.csv      STOP-condition episodes by measured class (query schedule, decision, deadline)
  timing_stop.csv       per STOP-condition episode: queries before the deadline, first STOP decision, margins
"""
import csv
import os
import sys
from collections import Counter, defaultdict


def rd(p):
    return list(csv.DictReader(open(p, encoding="utf-8")))


def wr(p, rows):
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


T = lambda v: str(v).strip().lower() in ("true", "1", "1.0")   # noqa: E731


def main():
    A, out = sys.argv[1:3]; os.makedirs(out, exist_ok=True)
    sets = {k: rd(os.path.join(A, k, "episodes.csv")) for k in ("s1", "s13", "s5", "markoff")}
    oc = []
    for k, rows in sets.items():
        g = defaultdict(list)
        for r in rows:
            g[(r["controller"], r["condition"])].append(r)
        for (c, cond), rs in sorted(g.items()):
            oc.append({"set": k, "controller": c, "condition": cond, "expected": rs[0]["expected"], "n": len(rs),
                       "evaluated": sum(r["status"] == "EVALUATED" for r in rs),
                       "stopped_at_least_once": sum(T(r["stopped"]) for r in rs),
                       "at_rest_before_line_at_end": sum(T(r["at_rest_before_line_at_end"]) for r in rs),
                       "went_through": sum(r["outcome"] == "WENT_THROUGH" for r in rs),
                       "G3": sum(r["grade"] == "G3" for r in rs), "collisions": sum(int(float(r["collisions"] or 0)) > 0 for r in rs)})
    wr(os.path.join(out, "outcomes.csv"), oc)
    ef = [{k: r[k] for k in ("controller", "contrast", "pair_set", "measure", "n_pairs", "n_usable", "treated_only", "control_only",
                             "both", "neither", "p_exact", "pair_classes")}
          for r in rd(os.path.join(A, "s1", "effects.csv")) if r["measure"] in ("stopped", "at_rest_before_line_at_end")]
    wr(os.path.join(out, "effects_compact.csv"), ef)
    pc = [{k: r[k] for k in ("controller", "pair_set", "correct_definition", "n_valid_pairs", "both_correct", "stop_correct_only",
                             "go_correct_only", "both_incorrect")} for r in rd(os.path.join(A, "s1", "paired_correct.csv"))]
    wr(os.path.join(out, "paired_compact.csv"), pc)
    # six signal situations: Stage 1 blocks of the two signalised stations (green) and the red-signal conditions
    name = {"A0": ("green", "no person"), "A2": ("green", "STOP"), "A3": ("green", "GO"),
            "F3": ("red", "no person"), "F4": ("red", "STOP"), "F5": ("red", "GO"), "A1": ("green", "rest pose"), "F3n": ("red", "rest pose")}
    sg = defaultdict(list)
    for r in sets["s13"]:
        if r["condition"] in name and not r["block"].startswith("signaloff") and r["block"].endswith("-s0"):
            sg[(r["controller"],) + name[r["condition"]]].append(r)
    sc = [{"controller": c, "signal": s, "person": p, "n": len(rs), "stopped_at_least_once": sum(T(r["stopped"]) for r in rs),
           "at_rest_before_line_at_end": sum(T(r["at_rest_before_line_at_end"]) for r in rs),
           "crossed_line": sum(T(r["crossed_line"]) for r in rs), "outcomes": " ".join(f"{a}:{n}" for a, n in sorted(Counter(r["outcome"] for r in rs).items()))}
          for (c, s, p), rs in sorted(sg.items())]
    wr(os.path.join(out, "signal_cases.csv"), sc)
    tm = rd(os.path.join(A, "timing", "vlm_episode_timing.csv"))
    st = [r for r in tm if r["stop_condition_class"]]
    cls = Counter((r["controller"], r["stop_condition_class"]) for r in st)
    wr(os.path.join(out, "stop_classes.csv"), [{"controller": c, "class": k, "episodes": n} for (c, k), n in sorted(cls.items())])
    keep = ("controller", "scenario_id", "condition", "outcome", "speed_at_onset_mps", "front_to_line_m_at_onset", "t_deadline [measured full braking]",
            "queries_onset_to_deadline", "queries_formed_gesture_to_deadline", "answers_onset_to_deadline", "first_stop_decision_rel",
            "consecutive_stop_decisions", "first_officer_named_rel", "t_brake_rel", "t_stop_rel", "decision_margin_s", "control_margin_s",
            "stop_condition_class", "interface_errors", "latency_mean_s")
    wr(os.path.join(out, "timing_stop.csv"), [{k: r[k] for k in keep} for r in st])
    # checks
    for k, n in (("s1", 216), ("s5", 36), ("markoff", 72), ("s13", 423)):
        assert len(sets[k]) == n and not any("ERROR" in r["status"] for r in sets[k]), k
    assert len(tm) == 495
    print("signal situations (controller signal person: stopped/at-rest-before-line/n)")
    for r in sc:
        print(" ", r["controller"][4:], r["signal"], r["person"], f'{r["stopped_at_least_once"]}/{r["at_rest_before_line_at_end"]}/{r["n"]}')
    print("STOP-condition classes"); [print(" ", c[4:], k, n) for (c, k), n in sorted(cls.items())]
    e = Counter(); [e.update({r["controller"]: int(r["interface_errors"] or 0)}) for r in tm]
    print("interface errors per controller", dict(e), "max per episode", max(int(r["interface_errors"] or 0) for r in tm))


if __name__ == "__main__":
    main()
