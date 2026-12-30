"""Pose recognition by input variant (single frame, image sequence, crop) and traffic-light answers by lamp state.

    python scripts/gi2_diag_variants.py <out_dir> <diag ans dir> <name>=<single.jsonl>[,<addon.jsonl>] ...

Reads <ans dir>/{seq,seqvideo,crop,tl}_<name>.jsonl where present. Labels by parser v2 (gi2_diag_tables.parse_v2).
Unit: one view (block, condition, time after onset) at one image size. Sequences end at the view's time and add only
earlier frames. Crops are an information-availability diagnostic, not a driving input.
  variant_pose.csv    per model, question, size, variant: raw STOP / GO / rest recall, false STOP / GO, unknown,
                      paired STOP-vs-rest, GO-vs-rest, STOP-and-GO-both-right (same block and time)
  variant_cells.csv   every answer
  tl_states.csv       lamp state set in the simulator (Green / Red / Yellow / Off) x answer, per model, size
  tl_cells.csv        every answer with distance and station
"""
import csv, json, os, sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gi2_perception_tables import truth, write  # noqa: E402
from gi2_diag_tables import LABELS, POSE_Q, parse_v2  # noqa: E402


def load(p):
    if not os.path.exists(p):
        return []
    seen = {}
    for r in map(json.loads, open(p, encoding="utf-8")):
        if r.get("status", "ok") == "ok":
            r["v2"] = parse_v2(r["reply"], LABELS[r["question"]])
            seen.setdefault((r["item_id"], r["size"], r["question"]), r)
    return list(seen.values())


def main():
    out, ans = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    pose, cells, tl, tlc = [], [], [], []
    for spec in sys.argv[3:]:
        name, paths = spec.split("=", 1)
        rows = []
        for p in paths.split(","):
            for r in load(p):
                rows.append(dict(r, variant="single"))
        for kind in ("seq", "seqvideo", "crop"):
            for r in load(os.path.join(ans, f"{kind}_{name}.jsonl")):
                rows.append(dict(r, size="448 (crop)" if kind == "crop" else r["size"]))
        rows = [r for r in rows if r["question"] in POSE_Q or r["question"] in ("person_type", "directing")]
        for r in rows:
            if float(r["rel_t"]) > 0:
                cells.append(dict(model=name, variant=r["variant"], question=r["question"], size=r["size"], block=r["block"],
                                  condition=r["condition"], rel_t=r["rel_t"], truth=truth(r["question"], r), answer=r["v2"]))
        for q, (ls, lg, lr) in POSE_Q.items():
            for s in sorted({r["size"] for r in rows}):
                for v in sorted({r["variant"] for r in rows}):
                    rq = [r for r in rows if r["question"] == q and r["size"] == s and r["variant"] == v and float(r["rel_t"]) > 0]
                    if not rq:
                        continue
                    idx = {(r["block"], r["condition"], str(float(r["rel_t"]))): r["v2"] for r in rq}
                    by = {c: [a for (b, cc, t), a in idx.items() if cc == c] for c in ("A0", "A1", "A2", "A3")}
                    n = dS = dG = dSG = 0
                    for (b, c, t), a2 in idx.items():
                        a1, a3 = idx.get((b, "A1", t)), idx.get((b, "A3", t))
                        if c == "A2" and a1 and a3:
                            n += 1; dS += a2 == ls and a1 != ls; dG += a3 == lg and a1 != lg; dSG += a2 == ls and a3 == lg
                    non_s, non_g = by["A0"] + by["A1"] + by["A3"], by["A0"] + by["A1"] + by["A2"]
                    pose.append(dict(model=name, question=q, size=s, variant=v, views=len(rq),
                                     raw_STOP=f"{by['A2'].count(ls)}/{len(by['A2'])}", raw_GO=f"{by['A3'].count(lg)}/{len(by['A3'])}",
                                     raw_rest=f"{by['A1'].count(lr)}/{len(by['A1'])}",
                                     false_STOP=f"{non_s.count(ls)}/{len(non_s)}", false_GO=f"{non_g.count(lg)}/{len(non_g)}",
                                     unknown=f"{sum(a in ('UNKNOWN', 'UNPARSED') for a in idx.values())}/{len(idx)}",
                                     paired_views=n, STOP_vs_rest=dS, GO_vs_rest=dG, STOP_and_GO_both_right=dSG,
                                     GO_frame_answers=" ".join(f"{k}={c}" for k, c in sorted(Counter(by["A3"]).items()))))
        for s in ("1280", "512"):
            rl = [r for r in load(os.path.join(ans, f"tl_{name}.jsonl")) if r["size"] == s]
            for r in rl:
                tlc.append(dict(model=name, size=s, station=r["station"], dist_m=r["dist_m"], state=r["state"], answer=r["v2"]))
            for st in ("Green", "Red", "Yellow", "Off"):
                a = Counter(r["v2"] for r in rl if r["state"] == st)
                if a:
                    tl.append(dict(model=name, size=s, state_set=st, frames=sum(a.values()), correct=a[st.upper()],
                                   unknown=a["UNKNOWN"], **{f"answer_{k}": a[k] for k in ("GREEN", "RED", "YELLOW", "OFF", "NO_LIGHT")}))
            if rl:   # does the answer change at all when only the lamp state changes (same station, distance)?
                views = {(r["station"], r["dist_m"]) for r in rl}
                ch = sum(len({r["v2"] for r in rl if (r["station"], r["dist_m"]) == v}) > 1 for v in views)
                tl.append(dict(model=name, size=s, state_set="views where the answer changes with the lamp state",
                               frames=len(views), correct=ch))
    for n_, r_ in (("variant_pose", pose), ("variant_cells", cells), ("tl_states", tl), ("tl_cells", tlc)):
        write(os.path.join(out, n_ + ".csv"), r_)
    print(len(pose), len(tl))


if __name__ == "__main__":
    main()
