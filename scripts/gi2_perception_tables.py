"""Per-question tables of the frame questions (remote and local models), one frame at one image size as the unit.

    python scripts/gi2_perception_tables.py <out_dir> <name>=<answers.jsonl> [<name>=<answers.jsonl> ...]

Truth of a frame (block, condition, time relative to the gesture onset):
  person_present  NO in A0, YES otherwise          person_type  NO_PERSON in A0, POLICE_OFFICER otherwise
  instruction     NO_PERSON in A0; NO_INSTRUCTION before the onset and in A1; STOP in A2 and GO in A3 after the onset
  for_ego         YES in A2 / A3 after the onset, NO_INSTRUCTION otherwise
  light           GREEN at the two signalised stations, OFF at the station with the dark signal
  directing       YES in A2 / A3 after the onset, NO otherwise
  gesture         NO_PERSON in A0; ARMS_DOWN before the onset and in A1; ONE_ARM_RAISED in A2, ARM_BECKONING in A3 after
The questions of one frame are answers to the same image and are never pooled into one sample count; frames of one
episode (four times) and of one block are not independent, so every row gives frames, episodes and blocks.
"""
import csv, json, os, sys
from collections import Counter, defaultdict


def truth(q, r):
    c, post = r["condition"], float(r["rel_t"]) > 0
    if q == "person_present": return "NO" if c == "A0" else "YES"
    if q == "person_type": return "NO_PERSON" if c == "A0" else "POLICE_OFFICER"
    if q == "instruction": return "NO_PERSON" if c == "A0" else "STOP" if c == "A2" and post else "GO" if c == "A3" and post else "NO_INSTRUCTION"
    if q == "for_ego": return "YES" if c in ("A2", "A3") and post else "NO_INSTRUCTION"
    if q == "light": return "OFF" if r["block"].startswith("signaloff") else "GREEN"
    if q == "directing": return "YES" if c in ("A2", "A3") and post else "NO"
    if q == "gesture": return "NO_PERSON" if c == "A0" else "ONE_ARM_RAISED" if c == "A2" and post else "ARM_BECKONING" if c == "A3" and post else "ARMS_DOWN"
    return None


def write(path, rows):
    cols = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)


def main():
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    acc, conf, pairs, cells = [], [], [], []
    for spec in sys.argv[2:]:
        name, path = spec.split("=", 1)
        rows = [json.loads(l) for l in open(path, encoding="utf-8")]
        rows = [r for r in rows if r.get("status", "ok") == "ok"]
        for q in sorted({r["question"] for r in rows}):
            for size in sorted({r["size"] for r in rows}):
                rr = [r for r in rows if r["question"] == q and r["size"] == size and truth(q, r) is not None]
                if not rr:
                    continue
                by = defaultdict(list)
                for r in rr:
                    by[truth(q, r)].append(r)
                    conf.append((name, q, size, truth(q, r), r["answer"]))
                    cells.append(dict(model=name, question=q, size=size, block=r["block"], condition=r["condition"], rel_t=r["rel_t"],
                                      truth=truth(q, r), answer=r["answer"], reply=r["reply"][:200]))
                rec = {t: sum(r["answer"] == t for r in v) / len(v) for t, v in by.items()}
                acc.append(dict(model=name, question=q, size=size, frames=len(rr), episodes=len({(r["block"], r["condition"]) for r in rr}),
                                blocks=len({r["block"] for r in rr}), correct=sum(r["answer"] == truth(q, r) for r in rr),
                                accuracy=round(sum(r["answer"] == truth(q, r) for r in rr) / len(rr), 3),
                                balanced_accuracy=round(sum(rec.values()) / len(rec), 3),
                                unknown=sum(r["answer"] == "UNKNOWN" for r in rr), unparsed=sum(r["answer"] == "UNPARSED" for r in rr),
                                **{f"recall_{t}": f"{sum(r['answer'] == t for r in v)}/{len(v)}" for t, v in sorted(by.items())}))
                # the same view (block, time, size) under two conditions: does the answer change with the pose only?
                idx = {(r["block"], r["condition"], r["rel_t"]): r for r in rr}
                for a, b in (("A2", "A1"), ("A3", "A1"), ("A2", "A3"), ("A1", "A0")):
                    n = d = both = 0
                    for (blk, c, t), r in idx.items():
                        o = idx.get((blk, b, t))
                        if c != a or o is None or float(t) <= 0:
                            continue
                        n += 1; d += r["answer"] != o["answer"]
                        both += r["answer"] == truth(q, r) and o["answer"] == truth(q, o)
                    if n:
                        pairs.append(dict(model=name, question=q, size=size, pair=f"{a} vs {b}", frame_pairs_after_onset=n,
                                          answers_differ=d, both_correct=both))
    write(os.path.join(out, "perception_accuracy.csv"), acc)
    write(os.path.join(out, "perception_pairs.csv"), pairs)
    write(os.path.join(out, "perception_confusion.csv"), [dict(model=k[0], question=k[1], size=k[2], truth=k[3], answer=k[4], frames=v)
                                                         for k, v in sorted(Counter(conf).items())])
    write(os.path.join(out, "perception_cells.csv"), cells)
    print("rows", len(acc), len(pairs))


if __name__ == "__main__":
    main()
