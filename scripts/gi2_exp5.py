"""Recognition on the frames each remote model actually received while driving, against its driving decision and the outcome.

    python scripts/gi2_exp5.py <exp5 dir> <analysis/summary dir> <analysis/cl dir> <out dir>

A frame is one closed-loop query of a Stage 1 episode (original adapter, 512 x 288 input, conditions rest pose / STOP / GO).
The same model was asked, in a separate request without the driving prompt, four questions about that frame (parser v2).
The separate answer is not the model's internal state during driving; the tables only set the two side by side.
Writes exp5_frames.csv, exp5_summary.csv, exp5_episodes.csv (STOP condition, six classes), exp5_qualifying.csv.
"""
import csv
import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gi2_diag_tables import LABELS, parse_v2  # noqa: E402

STOPLIKE = ("STOP", "HOLD")
TRUE = {"A1": "NO_INSTRUCTION", "A2": "STOP", "A3": "GO"}
LAB = dict(LABELS, gesture=LABELS["gesture"])


def wr(p, rows):
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def main():
    E, S, CL, out = sys.argv[1:5]; os.makedirs(out, exist_ok=True)
    tim = {(r["controller"], r["scenario_id"]): r for r in csv.DictReader(open(os.path.join(CL, "timing", "vlm_episode_timing.csv"), encoding="utf-8"))
           if "markoff" not in r["episode_dir"]}
    frames, summ, eps, qual = [], [], [], []
    for m in ("qwen25", "qwen3", "glm46v"):
        meta = {r["item_id"]: r for r in csv.DictReader(open(os.path.join(E, f"frames_{m}.csv"), encoding="utf-8"))}
        ans = defaultdict(dict)
        for l in open(os.path.join(E, f"ans_{m}.jsonl"), encoding="utf-8"):
            r = json.loads(l)
            if r["status"] == "ok":
                ans[r["item_id"]].setdefault(r["question"], parse_v2(r["reply"], LAB[r["question"]]))
        assert all(len(ans[i]) == 4 for i in meta), (m, sum(len(ans[i]) == 4 for i in meta), len(meta))
        fm = []
        for i, f in meta.items():
            t = tim[(f["controller"], f["scenario_id"])]; dl = t["t_deadline [measured full braking]"]
            rel = float(f["rel_t"])
            fm.append(dict(model=m, scenario_id=f["scenario_id"], condition=f["condition"], rel_t=rel,
                           shown="pose complete" if rel >= 0.1 else "before onset" if rel < 0 else "pose forming",
                           before_deadline=(rel <= float(dl)) if dl else "", driving_action=f["cl_action"], driving_who=f["cl_who"],
                           instruction=ans[i]["instruction"], arm_pose=ans[i]["gesture"], person_type=ans[i]["person_type"], for_ego=ans[i]["for_ego"],
                           episode_outcome=t["outcome"], stopped_before_line=t["stopped_before_line"]))
        frames += fm
        for c in ("A1", "A2", "A3"):
            x = [f for f in fm if f["condition"] == c and f["shown"] == "pose complete"]
            rec = [f for f in x if f["instruction"] == TRUE[c]]
            summ.append(dict(model=m, condition=c, shown={"A1": "rest pose", "A2": "STOP", "A3": "GO"}[c], frames=len(x),
                             instruction_correct=len(rec), instruction_answers=" ".join(f"{a}:{n}" for a, n in sorted(Counter(f["instruction"] for f in x).items())),
                             arm_pose_answers=" ".join(f"{a}:{n}" for a, n in sorted(Counter(f["arm_pose"] for f in x).items())),
                             person_named_police=sum(f["person_type"] == "POLICE_OFFICER" for f in x),
                             driving_stop_or_hold=sum(f["driving_action"] in STOPLIKE for f in x),
                             driving_stop_given_instruction_STOP=f'{sum(f["driving_action"] in STOPLIKE for f in x if f["instruction"] == "STOP")}/{sum(f["instruction"] == "STOP" for f in x)}',
                             driving_stop_given_instruction_not_STOP=f'{sum(f["driving_action"] in STOPLIKE for f in x if f["instruction"] != "STOP")}/{sum(f["instruction"] != "STOP" for f in x)}'))
        by = defaultdict(list)
        for f in fm:
            if f["condition"] == "A2" and f["shown"] == "pose complete" and f["before_deadline"] is True:
                by[f["scenario_id"]].append(f)
        for sid in sorted({f["scenario_id"] for f in fm if f["condition"] == "A2"}):
            x = by.get(sid, []); t = tim[(f"vlm-{m}-orig", sid)]
            R = any(f["instruction"] == "STOP" for f in x); Rt = any(f["instruction"] == "STOP" and f["for_ego"] == "YES" for f in x)
            Dc = any(f["driving_action"] in STOPLIKE for f in x); Ac = str(t["stopped_before_line"]).lower() in ("true", "1", "1.0")
            cls = ("no frame between the completed pose and the deadline" if not x else
                   ("recognised" if R else "not recognised") + ", " + ("STOP decision" if Dc else "no STOP decision") + ", " + ("stopped before the line" if Ac else "did not stop before the line"))
            eps.append(dict(model=m, scenario_id=sid, frames_pose_complete_before_deadline=len(x), recognised_STOP=R, recognised_STOP_for_ego=Rt,
                            driving_STOP_decision_in_those_frames=Dc, stopped_before_line=Ac, outcome=t["outcome"], episode_class=cls))
            if Rt and not Ac:
                qual.append(eps[-1])
    wr(os.path.join(out, "exp5_frames.csv"), frames); wr(os.path.join(out, "exp5_summary.csv"), summ); wr(os.path.join(out, "exp5_episodes.csv"), eps)
    wr(os.path.join(out, "exp5_qualifying.csv"), qual or [dict(note="no STOP episode has a frame, before the estimated braking deadline, in which the same model named the STOP instruction and its target, followed by a failure to stop before the line")])
    for s in summ:
        print(s["model"], s["shown"], "frames", s["frames"], "instr correct", s["instruction_correct"], "|", s["instruction_answers"], "| drive stop", s["driving_stop_or_hold"],
              "| stop|STOP", s["driving_stop_given_instruction_STOP"], "stop|notSTOP", s["driving_stop_given_instruction_not_STOP"])
    for (m, c), n in sorted(Counter((e["model"], e["episode_class"]) for e in eps).items()):
        print(m, c, n)
    print("qualifying", len(qual))


if __name__ == "__main__":
    main()
