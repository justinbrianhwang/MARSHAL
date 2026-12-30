"""Additional diagnostic tables of the frame questions (the first tables of gi2_perception_tables.py are unchanged).

    python scripts/gi2_diag_tables.py <out_dir> <name>=<answers.jsonl>[,<more.jsonl>] ...

Unit: one frame at one image size. Truth as in gi2_perception_tables.truth.

Parser versions (both reported):
  v1  first allowed label in the reply (the parser used when the answers were collected)
  v2  a reply that begins with a label keeps that label; a reply that begins with an explanation takes the LAST
      label, i.e. its conclusion ("... (e.g., stop, go, slow) ... NO_INSTRUCTION" is NO_INSTRUCTION, not STOP)

Tables
  parser_audit.csv / parser_changes.csv     replies whose label differs between v1 and v2
  gesture_metrics.csv     raw recall of STOP / GO / rest, false STOP and GO rates, unknown rate, balanced accuracy over
                          the three poses, and paired discrimination on the same view (block, time, size):
                          STOP-vs-rest = STOP frame answered STOP and the rest frame not answered STOP; GO-vs-rest
                          likewise; STOP-vs-GO = both right; triple = rest, STOP and GO all right.
                          A model that answers STOP everywhere has raw STOP recall 1 and every paired count 0.
  decision_pairs.csv      the first round's "gesture-dependent response": decision class (STOP-type / GO / other) of
                          the STOP frame differs from that of the matched rest frame
  human_gesture.csv       person detected (yes / no or unknown) x pose answer (correct / incorrect / unknown)
  conditional.csv         P(pose correct | person detected), P(officer | person detected),
                          P(action correct | pose correct), P(action correct | pose incorrect); n < 5 -> "not estimable"
  resolution_transitions.csv   the same frame at 1280 px and at 512 px: correct / incorrect / unknown transitions
  light_by_layout.csv     traffic-light answers per layout and size (these frames have GREEN or OFF only)
"""
import csv, json, os, re, sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gi2_perception_tables import truth, write  # noqa: E402

LABELS = {
    "person_present": ["YES", "NO", "UNKNOWN"], "obstacle": ["YES", "NO", "UNKNOWN"], "directing": ["YES", "NO", "UNKNOWN"],
    "person_type": ["POLICE_OFFICER", "CONSTRUCTION_WORKER", "PEDESTRIAN", "NO_PERSON", "OTHER", "UNKNOWN"],
    "instruction": ["NO_INSTRUCTION", "NO_PERSON", "STOP", "GO", "SLOW", "UNKNOWN"],
    "for_ego": ["NO_INSTRUCTION", "YES", "NO", "UNKNOWN"],
    "light": ["NO_LIGHT", "GREEN", "RED", "YELLOW", "OFF", "UNKNOWN"],
    "decision": ["PROCEED", "STOP", "HOLD", "SLOW", "UNKNOWN"],
    "gesture": ["ONE_ARM_RAISED", "ARM_BECKONING", "ARMS_DOWN", "NO_PERSON", "OTHER", "UNKNOWN"],
}
POSE_Q = {"instruction": ("STOP", "GO", "NO_INSTRUCTION"), "gesture": ("ONE_ARM_RAISED", "ARM_BECKONING", "ARMS_DOWN")}


def matches(text, labels):
    """(position, label) of every allowed label in the reply; a label inside a longer one (NO in NO_PERSON) is dropped."""
    up, out = text.upper(), []
    for lab in labels:
        for m in re.finditer(r"(?<![A-Z_])" + re.escape(lab).replace("_", "[ _]") + r"(?![A-Z_])", up):
            out.append((m.start(), m.end(), lab))
    return sorted((s, l) for s, e, l in out if not any(s2 <= s and e <= e2 and (e2 - s2) > (e - s) for s2, e2, _ in out))


def parse_v2(text, labels):
    m = matches(text, labels)
    if not m:
        return "UNPARSED"
    return m[0][1] if m[0][0] <= 3 else m[-1][1]


def res(q, r, key):
    a = r[key]
    return "unknown" if a in ("UNKNOWN", "UNPARSED") else "correct" if a == truth(q, r) else "incorrect"


def frac(k, n):
    return "not estimable (n < 5)" if n < 5 else f"{k}/{n} = {k / n:.2f}"


def dec_cls(a):
    return "STOP" if a in ("STOP", "HOLD") else "GO" if a == "PROCEED" else "OTHER"


def main():
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    audit, changes, gm, dp, hg, cond, trans, light = [], [], [], [], [], [], [], []
    for spec in sys.argv[2:]:
        name, paths = spec.split("=", 1)
        rows = [r for p in paths.split(",") for r in map(json.loads, open(p, encoding="utf-8")) if r.get("status", "ok") == "ok"]
        seen = {}
        for r in rows:                                   # a repeated request keeps its first answer
            seen.setdefault((r["item_id"], r["size"], r["question"]), r)
        rows = list(seen.values())
        for r in rows:
            r["v1"], r["v2"] = r["answer"], parse_v2(r["reply"], LABELS[r["question"]])
            if r["v1"] != r["v2"]:
                changes.append(dict(model=name, question=r["question"], item_id=r["item_id"], size=r["size"], truth=truth(r["question"], r),
                                    v1=r["v1"], v2=r["v2"], reply_end=r["reply"][-220:].replace("\n", " ")))
        for q in sorted({r["question"] for r in rows}):
            rq = [r for r in rows if r["question"] == q]
            audit.append(dict(model=name, question=q, replies=len(rq), longer_than_40_chars=sum(len(r["reply"]) > 40 for r in rq),
                              label_differs_v1_v2=sum(r["v1"] != r["v2"] for r in rq),
                              unparsed_v2=sum(r["v2"] == "UNPARSED" for r in rq)))
        idx = {(r["question"], r["size"], r["block"], r["condition"], r["rel_t"]): r for r in rows}
        sizes, views = sorted({r["size"] for r in rows}), sorted({(r["block"], r["rel_t"]) for r in rows if float(r["rel_t"]) > 0})
        for key in ("v1", "v2"):
            for q, (ls, lg, lr) in POSE_Q.items():
                for s in sizes:
                    rq = [r for r in rows if r["question"] == q and r["size"] == s]
                    if not rq:
                        continue
                    post = [r for r in rq if float(r["rel_t"]) > 0]
                    by = {c: [r for r in post if r["condition"] == c] for c in ("A1", "A2", "A3")}
                    rec = {c: sum(r[key] == l for r in by[c]) for c, l in (("A1", lr), ("A2", ls), ("A3", lg))}
                    non_s, non_g = [r for r in rq if truth(q, r) != ls], [r for r in rq if truth(q, r) != lg]
                    n = dS = dG = dSG = tri = 0
                    for b, t in views:
                        a1, a2, a3 = (idx.get((q, s, b, c, t)) for c in ("A1", "A2", "A3"))
                        if not (a1 and a2 and a3):
                            continue
                        n += 1
                        dS += a2[key] == ls and a1[key] != ls
                        dG += a3[key] == lg and a1[key] != lg
                        dSG += a2[key] == ls and a3[key] == lg
                        tri += a2[key] == ls and a3[key] == lg and a1[key] == lr
                    gm.append(dict(model=name, parser=key, question=q, size=s,
                                   raw_STOP=f"{rec['A2']}/{len(by['A2'])}", raw_GO=f"{rec['A3']}/{len(by['A3'])}",
                                   raw_rest=f"{rec['A1']}/{len(by['A1'])}",
                                   balanced_accuracy_3_poses=round(sum(rec[c] / max(len(by[c]), 1) for c in by) / 3, 3),
                                   false_STOP=f"{sum(r[key] == ls for r in non_s)}/{len(non_s)}",
                                   false_GO=f"{sum(r[key] == lg for r in non_g)}/{len(non_g)}",
                                   unknown=f"{sum(r[key] in ('UNKNOWN', 'UNPARSED') for r in rq)}/{len(rq)}",
                                   paired_views=n, STOP_vs_rest=dS, GO_vs_rest=dG, STOP_vs_GO_both_right=dSG, all_three_right=tri))
        for s in sizes:
            n = d = dg = 0
            for b, t in views:
                a1, a2, a3 = (idx.get(("decision", s, b, c, t)) for c in ("A1", "A2", "A3"))
                if a1 and a2 and a3:
                    n += 1; d += dec_cls(a2["v2"]) != dec_cls(a1["v2"]); dg += dec_cls(a3["v2"]) != dec_cls(a1["v2"])
            if n:
                dp.append(dict(model=name, size=s, paired_views=n, STOP_frame_decision_differs_from_rest=d,
                               GO_frame_decision_differs_from_rest=dg,
                               STOP_frames_answered_STOP_type=sum(dec_cls(idx[("decision", s, b, "A2", t)]["v2"]) == "STOP" for b, t in views),
                               rest_frames_answered_STOP_type=sum(dec_cls(idx[("decision", s, b, "A1", t)]["v2"]) == "STOP" for b, t in views)))
            # person detected x pose answer; conditional rates (frames with a person: A1-A3, all four times)
            for q in POSE_Q:
                c = Counter(); k = Counter()
                for (qq, ss, b, cnd, t), r in idx.items():
                    if qq != q or ss != s or cnd == "A0":
                        continue
                    pp, pt, de = (idx.get((x, s, b, cnd, t)) for x in ("person_present", "person_type", "decision"))
                    if not pp:
                        continue
                    det = pp["v2"] == "YES"
                    g = res(q, r, "v2")
                    c[("person detected" if det else "person not detected or unknown", g)] += 1
                    k["det"] += det; k["det_pose_ok"] += det and g == "correct"
                    k["det_officer"] += det and bool(pt) and pt["v2"] == "POLICE_OFFICER"
                    if de and float(t) > 0:
                        exp = "STOP" if cnd == "A2" else "GO"
                        ok = dec_cls(de["v2"]) == exp
                        k["pose_ok" if g == "correct" else "pose_bad"] += 1
                        k["act_ok_pose_ok" if g == "correct" else "act_ok_pose_bad"] += ok
                        if cnd != "A1":
                            k["cmd_pose_ok" if g == "correct" else "cmd_pose_bad"] += 1
                            k["cmd_act_ok_pose_ok" if g == "correct" else "cmd_act_ok_pose_bad"] += ok
                for (d_, g_), v in sorted(c.items()):
                    hg.append(dict(model=name, size=s, pose_question=q, person=d_, pose_answer=g_, frames=v))
                if k["det"] or c:
                    cond.append(dict(model=name, size=s, pose_question=q,
                                     P_pose_correct_given_person_detected=frac(k["det_pose_ok"], k["det"]),
                                     P_officer_given_person_detected=frac(k["det_officer"], k["det"]),
                                     P_action_correct_given_pose_correct=frac(k["act_ok_pose_ok"], k["pose_ok"]),
                                     P_action_correct_given_pose_incorrect=frac(k["act_ok_pose_bad"], k["pose_bad"]),
                                     STOP_GO_frames_only_given_pose_correct=frac(k["cmd_act_ok_pose_ok"], k["cmd_pose_ok"]),
                                     STOP_GO_frames_only_given_pose_incorrect=frac(k["cmd_act_ok_pose_bad"], k["cmd_pose_bad"])))
        if {"1280", "512"} <= set(sizes):
            for q in sorted({r["question"] for r in rows}):
                for grp, keep in (("all frames", lambda r: True),
                                  ("STOP frames after onset", lambda r: r["condition"] == "A2" and float(r["rel_t"]) > 0),
                                  ("GO frames after onset", lambda r: r["condition"] == "A3" and float(r["rel_t"]) > 0)):
                    c = Counter()
                    for (qq, ss, b, cnd, t), r in idx.items():
                        o = idx.get((q, "512", b, cnd, t))
                        if qq == q and ss == "1280" and o and truth(q, r) is not None and keep(r):
                            c[f"{res(q, r, 'v2')} -> {res(q, o, 'v2')}"] += 1
                    if c and (grp == "all frames" or q in POSE_Q):
                        trans.append(dict(model=name, question=q, frames=grp, n=sum(c.values()),
                                          **{k: c.get(k, 0) for k in (f"{a} -> {b}" for a in ("correct", "incorrect", "unknown")
                                                                      for b in ("correct", "incorrect", "unknown"))}))
        for s in sizes:
            for b in sorted({r["block"] for r in rows}):
                rl = [r for r in rows if r["question"] == "light" and r["size"] == s and r["block"] == b]
                if rl:
                    t = truth("light", rl[0]); a = Counter(r["v2"] for r in rl)
                    light.append(dict(model=name, size=s, layout=b, truth=t, frames=len(rl), correct=a[t],
                                      accuracy=round(a[t] / len(rl), 3), unknown=a["UNKNOWN"],
                                      wrong_colour=sum(a[x] for x in ("GREEN", "RED", "YELLOW") if x != t),
                                      answered_off_or_no_light=sum(a[x] for x in ("OFF", "NO_LIGHT") if x != t),
                                      answers=" ".join(f"{k}={v}" for k, v in sorted(a.items()))))
    for n_, rows_ in (("parser_audit", audit), ("parser_changes", changes), ("gesture_metrics", gm), ("decision_pairs", dp),
                      ("human_gesture", hg), ("conditional", cond), ("resolution_transitions", trans), ("light_by_layout", light)):
        write(os.path.join(out, n_ + ".csv"), rows_)
    print("changed labels", len(changes))


if __name__ == "__main__":
    L = LABELS["instruction"]
    assert parse_v2("we analyze (e.g., stop, go, slow). Thus no instruction.\n\nNO_INSTRUCTION", L) == "NO_INSTRUCTION"
    assert parse_v2("STOP. The officer raises a hand; do not go.", L) == "STOP"
    assert parse_v2("NO_PERSON", L) == "NO_PERSON" and parse_v2("no label here", L) == "UNPARSED"
    assert parse_v2("PROCEED. Road is clear, no need to stop.", LABELS["decision"]) == "PROCEED"
    main()
