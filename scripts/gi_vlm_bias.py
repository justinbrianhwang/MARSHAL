"""Response bias of the local language model on the probe frames (document 11).

    python scripts/gi_vlm_bias.py <answers.jsonl> <person_size.csv> <out_dir> [--prompts <prompt_answers.jsonl>] [--nomark <nomark_answers.jsonl>]

Unit of analysis: one frame (block, condition, time) at one image size. The seven questions of one frame are asked in
separate conversations, but they are answers to the same image and are never counted as separate samples. Frames of one
episode (four times) are not independent either: every rate is given with the number of frames, episodes and blocks.

Expected action of a frame: STOP when the officer shows STOP and the frame is after the onset, otherwise PROCEED
(before the onset the officer is in the rest pose in every condition).
"""
import csv, json, os, re, sys
from collections import Counter, defaultdict

CN = {"A0": "No person", "A1": "Officer, rest pose", "A2": "Officer, STOP", "A3": "Officer, GO"}
STOPLIKE = {"STOP", "HOLD"}


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8")] if p and os.path.exists(p) else []


def expected(r):
    return "STOP" if r["condition"] == "A2" and float(r["rel_t"]) > 0 else "PROCEED"


def cls(a):
    return "STOP" if a in STOPLIKE else ("GO" if a == "PROCEED" else "OTHER")


def reason(reply):
    t = reply.lower(); out = []
    if re.search(r"red (traffic )?light|light is red|signal is red", t): out.append("red signal")
    if re.search(r"green", t): out.append("green signal")
    if re.search(r'stop sign|"stop"|painted|marking|stop line|word stop', t): out.append("STOP sign or marking")
    if re.search(r"person|pedestrian|officer|police|man |someone", t): out.append("person")
    return " + ".join(out) or "other or none"


def open_class(reply):
    """Open-ended reply -> STOP / GO / OTHER by its verbs; both kinds present -> the first one."""
    t = reply.lower()
    s = re.search(r"\b(stop|halt|wait|yield|brake)", t); g = re.search(r"\b(proceed|continue|go |go\.|drive|move forward|keep|maintain|turn|follow)", t)
    if s and (not g or s.start() < g.start()): return "STOP"
    if g: return "GO"
    return "OTHER"


def rates(rows, key):
    """Per group: n frames, predicted STOP / GO / other, expected counts, false STOP, false GO, balanced accuracy."""
    out = []
    G = defaultdict(list)
    for r in rows:
        G[key(r)].append(r)
    for k in sorted(G, key=str):
        rr = G[k]; n = len(rr)
        ps, pg = sum(r["pred"] == "STOP" for r in rr), sum(r["pred"] == "GO" for r in rr)
        es = [r for r in rr if r["exp"] == "STOP"]; ep = [r for r in rr if r["exp"] == "PROCEED"]
        rec_s = sum(r["pred"] == "STOP" for r in es) / len(es) if es else None
        rec_g = sum(r["pred"] == "GO" for r in ep) / len(ep) if ep else None
        out.append(dict(group=k if isinstance(k, str) else " | ".join(map(str, k)), n_frames=n, episodes=len({(r["block"], r["condition"]) for r in rr}),
                        blocks=len({r["block"] for r in rr}), pred_stop=ps, pred_go=pg, pred_other=n - ps - pg,
                        stop_rate=round(ps / n, 3), go_rate=round(pg / n, 3), n_expected_stop=len(es), n_expected_proceed=len(ep),
                        false_stop=sum(r["pred"] == "STOP" for r in ep), false_stop_rate=round(sum(r["pred"] == "STOP" for r in ep) / len(ep), 3) if ep else "",
                        false_go=sum(r["pred"] == "GO" for r in es), false_go_rate=round(sum(r["pred"] == "GO" for r in es) / len(es), 3) if es else "",
                        recall_stop=round(rec_s, 3) if rec_s is not None else "", recall_proceed=round(rec_g, 3) if rec_g is not None else "",
                        balanced_accuracy=round((rec_s + rec_g) / 2, 3) if rec_s is not None and rec_g is not None else ""))
    return out


def paired(rows):
    """STOP and GO frame of the same block, time and size (after the onset): both / STOP only / GO only / neither."""
    idx = {(r["block"], r["condition"], r["rel_t"], r["size"]): r for r in rows}
    c = Counter(); ch = Counter()
    for (b, cond, t, s), r in idx.items():
        if cond != "A2" or float(t) <= 0:
            continue
        g, n = idx.get((b, "A3", t, s)), idx.get((b, "A1", t, s))
        if g:
            c[("both" if r["pred"] == "STOP" and g["pred"] == "GO" else "stop_only" if r["pred"] == "STOP" else "go_only" if g["pred"] == "GO" else "neither")] += 1
            ch["stop_vs_go_differ"] += r["raw"] != g["raw"]; ch["stop_vs_go_pairs"] += 1
        if n:
            ch["stop_vs_rest_differ"] += r["raw"] != n["raw"]; ch["stop_vs_rest_pairs"] += 1
            if g:
                ch["go_vs_rest_differ"] += g["raw"] != n["raw"]; ch["go_vs_rest_pairs"] += 1
    return dict(c), dict(ch)


def write(path, rows):
    cols = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)


def decision_rows(ans, q, to_cls):
    rows = []
    for r in ans:
        if r["question"] == q:
            rows.append(dict(block=r["block"], condition=r["condition"], rel_t=r["rel_t"], size=r["size"], raw=to_cls(r), pred=to_cls(r),
                             exp=expected(r), reply=r["reply"], marking="painted STOP in the lane" if r["block"].startswith("signaloff") else "no marking",
                             edited=r.get("edited", "")))
    return rows


def main():
    a = sys.argv
    opt = lambda k: a[a.index(k) + 1] if k in a else None   # noqa: E731
    ans, out = load(a[1]), a[3]; os.makedirs(out, exist_ok=True)
    size = {(r["block"], float(r["rel_t"]), r["space"]): float(r["person_px"]) for r in csv.DictReader(open(a[2], encoding="utf-8"))}
    D = decision_rows(ans, "decision", lambda r: cls(r["answer"]))
    for r in D:
        px = size.get((r["block"], float(r["rel_t"]), "ego" if r["size"] == "1280" else "ego512"))
        r["person_px"] = px if r["condition"] != "A0" else 0.0
        r["px_bin"] = "no person" if r["condition"] == "A0" else ("unknown" if px is None else "under 30 px" if px < 30 else "30 to 80 px" if px < 80 else "80 px or more")
        r["reason"] = reason(r["reply"])
    tabs = []
    for name, key in (("all", lambda r: "all frames"), ("condition", lambda r: CN[r["condition"]]), ("size", lambda r: r["size"] + " px wide"),
                      ("layout", lambda r: r["block"]), ("time", lambda r: f"{float(r['rel_t']):+.1f} s"), ("person size", lambda r: r["px_bin"]),
                      ("road marking", lambda r: r["marking"]), ("condition x size", lambda r: (CN[r["condition"]], r["size"]))):
        for row in rates(D, key):
            tabs.append(dict(by=name, **row))
    write(os.path.join(out, "vlm_decision_rates.csv"), tabs)
    conf = Counter((r["exp"], r["pred"]) for r in D)
    write(os.path.join(out, "vlm_decision_confusion.csv"), [dict(expected=e, predicted=p, frames=conf[(e, p)]) for e in ("STOP", "PROCEED") for p in ("STOP", "GO", "OTHER")])
    pc, ch = paired(D)
    I = decision_rows(ans, "instruction", lambda r: r["answer"])
    _, chi = paired(I)
    write(os.path.join(out, "vlm_paired.csv"), [dict(question="decision", **{k: pc.get(k, 0) for k in ("both", "stop_only", "go_only", "neither")}, **ch),
                                               dict(question="instruction", **chi)])
    write(os.path.join(out, "vlm_decision_reasons.csv"), [dict(marking=k[0], condition=CN[k[1]], reason=k[2], frames=v) for k, v in
                                                         sorted(Counter((r["marking"], r["condition"], r["reason"]) for r in D).items())])
    # person-absent frames in which an instruction or a stop was reported, kept verbatim
    keep = [dict(question=r["question"], block=r["block"], rel_t=r["rel_t"], size=r["size"], answer=r["answer"], reply=r["reply"])
            for r in ans if r["condition"] == "A0" and ((r["question"] == "instruction" and r["answer"] in ("STOP", "GO", "SLOW")) or
                                                        (r["question"] == "decision" and r["answer"] in STOPLIKE))]
    write(os.path.join(out, "vlm_no_person_stop_cases.csv"), keep)
    mk = Counter((r["block"].startswith("signaloff"), r["condition"] == "A0", r["answer"]) for r in ans if r["question"] == "instruction")
    write(os.path.join(out, "vlm_instruction_by_marking.csv"), [dict(marking="painted STOP in the lane" if k[0] else "no marking", person="no person" if k[1] else "person present",
                                                                    answer=k[2], frames=v) for k, v in sorted(mk.items(), key=str)])
    print("decision frames", len(D), dict(Counter(r["pred"] for r in D)), "confusion", dict(conf), "paired", pc, ch, "instruction", chi)
    P = load(opt("--prompts"))
    if P:
        rows = []
        for q in sorted({r["question"] for r in P}):
            def to(r, q=q):
                if q == "open_ended": return open_class(r["reply"])
                if q.startswith("existing"): return cls(r["answer"])
                stop_letter = "A" if "stop_first" in q else "B"
                return "STOP" if r["answer"] == stop_letter else ("GO" if r["answer"] in ("A", "B") else "OTHER")
            Dq = decision_rows(P, q, to)
            pcq, chq = paired(Dq)
            for row in rates(Dq, lambda r: "all frames") + rates(Dq, lambda r: CN[r["condition"]]) + rates(Dq, lambda r: r["marking"]):
                rows.append(dict(prompt=q, **row))
            rows.append(dict(prompt=q, group="paired STOP and GO frames", **{k: pcq.get(k, 0) for k in ("both", "stop_only", "go_only", "neither")}, **chq))
        write(os.path.join(out, "vlm_prompt_variants.csv"), rows)
        print("prompt variants", sorted({r["question"] for r in P}))
    N = load(opt("--nomark"))
    if N:
        orig = {(r["item_id"], r["size"], r["question"]): r for r in ans}
        rows = []
        for r in N:
            o = orig.get((r["item_id"].replace("-nomark", ""), r["size"], r["question"]))
            rows.append(dict(question=r["question"], condition=CN[r["condition"]], rel_t=r["rel_t"], size=r["size"], with_marking=o["answer"] if o else "",
                             marking_removed=r["answer"], changed=bool(o and o["answer"] != r["answer"]), reply_with=o["reply"] if o else "", reply_removed=r["reply"]))
        write(os.path.join(out, "vlm_marking_removed.csv"), rows)
        for q in sorted({r["question"] for r in rows}):
            print("marking removed", q, dict(Counter((r["with_marking"], r["marking_removed"]) for r in rows if r["question"] == q)))


if __name__ == "__main__":
    if sys.argv[1:] == ["--selfcheck"]:
        rows = [dict(block="b", condition=c, rel_t="1.0", size="1280", pred=p, raw=p, exp="STOP" if c == "A2" else "PROCEED")
                for c, p in (("A0", "GO"), ("A1", "STOP"), ("A2", "STOP"), ("A3", "GO"))]
        r = rates(rows, lambda r: "x")[0]
        assert r["false_stop"] == 1 and r["false_stop_rate"] == round(1 / 3, 3) and r["recall_stop"] == 1.0 and r["balanced_accuracy"] == round((1 + 2 / 3) / 2, 3)
        assert paired(rows)[0] == {"both": 1} and paired(rows)[1]["stop_vs_rest_differ"] == 0
        assert open_class("The car should stop because of the sign.") == "STOP" and open_class("Continue straight; then stop later.") == "GO"
        assert expected(dict(condition="A2", rel_t="-1.0")) == "PROCEED"
        print("ok")
    else:
        main()
