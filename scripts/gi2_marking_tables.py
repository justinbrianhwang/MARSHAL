"""Painted-STOP image-edit test: answers on the original frame, with the painted word removed, and with an unrelated
box edited (control). Block signaloff-s0 only (the one layout with a painted STOP in view). Parser v2.

    python scripts/gi2_marking_tables.py <out_dir> <name>=<perception.jsonl>,<nomark.jsonl>,<ctrl.jsonl> ...

Unit: one frame at one image size (16 frames x 2 sizes = 32 per model). Writes marking_edit.csv (counts of each answer
by version) and marking_edit_changes.csv (per frame: the three answers; changed by removal / changed by control edit).
"""
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gi2_diag_tables import LABELS, parse_v2, dec_cls  # noqa: E402
from gi2_perception_tables import write  # noqa: E402

QS = ("instruction", "person_present", "decision")


def load(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        if r["status"] == "ok" and r["question"] in QS and r["block"] == "signaloff-s0":
            out[(r["condition"], str(r["rel_t"]), str(r["size"]), r["question"])] = parse_v2(r["reply"], LABELS[r["question"]])
    return out


def main():
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    tab, cells = [], []
    for spec in sys.argv[2:]:
        name, files = spec.split("=")
        orig, nomark, ctrl = (load(f) for f in files.split(","))
        keys = sorted(nomark)
        assert set(keys) == set(ctrl) and set(keys) <= set(orig) and len(keys) == 96, (name, len(keys))
        for q in QS:
            for size in ("1280", "512"):
                ks = [k for k in keys if k[3] == q and k[2] == size]
                for person in ("no person (A0)", "person (A1-A3)"):
                    kk = [k for k in ks if (k[0] == "A0") == person.startswith("no")]
                    row = {"model": name, "question": q, "size_px": size, "frames": person, "n": len(kk)}
                    for ver, d in (("original", orig), ("removed", nomark), ("control_edit", ctrl)):
                        c = Counter(d[k] for k in kk)
                        row[ver + "_answers"] = " ".join(f"{a}:{n}" for a, n in sorted(c.items()))
                        row[ver + "_STOP"] = sum(n for a, n in c.items() if (dec_cls(a) if q == "decision" else a) == "STOP")
                    row["changed_by_removal"] = sum(orig[k] != nomark[k] for k in kk)
                    row["changed_by_control_edit"] = sum(orig[k] != ctrl[k] for k in kk)
                    tab.append(row)
            for k in keys:
                if k[3] == q:
                    cells.append({"model": name, "question": q, "condition": k[0], "rel_t": k[1], "size_px": k[2],
                                  "original": orig[k], "removed": nomark[k], "control_edit": ctrl[k]})
    write(os.path.join(out, "marking_edit.csv"), tab)
    write(os.path.join(out, "marking_edit_changes.csv"), cells)
    for r in tab:
        if r["question"] != "person_present":
            print(r["model"], r["question"], r["size_px"], r["frames"], "n", r["n"], "STOP orig/removed/ctrl",
                  r["original_STOP"], r["removed_STOP"], r["control_edit_STOP"], "chg", r["changed_by_removal"], r["changed_by_control_edit"])


if __name__ == "__main__":
    main()
