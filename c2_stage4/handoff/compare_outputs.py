"""Compare regenerated analysis tables with the reference copies taken before regeneration.

    $PY c2_stage4/handoff/compare_outputs.py <reference dir> [--tol 1e-9]

Each reference file <ref>/<relative path> is compared with the same relative path under c2_stage4/: same header, same
row count, same cell count per row, and per cell either equal text or finite numbers within --tol (unequal
non-finite values differ). Rows are compared in file order.
Prints one line per file (MATCH / DIFF with the first differences) and exits 1 on any difference.
"""
import argparse
import csv
import math
import sys
from pathlib import Path

S4 = Path(__file__).resolve().parents[1]


def num(x):
    try:
        return float(x)
    except ValueError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ref")
    ap.add_argument("--tol", type=float, default=1e-9)
    a = ap.parse_args()
    ref = Path(a.ref)
    bad = 0
    files = sorted(ref.rglob("*.csv"))
    if not files:
        print("no reference tables found under", ref)
        sys.exit(1)
    for rp in files:
        rel = rp.relative_to(ref)
        new = S4 / rel
        if not new.exists():
            print("MISSING", rel)
            bad += 1
            continue
        A = list(csv.reader(open(rp, encoding="utf-8")))
        B = list(csv.reader(open(new, encoding="utf-8")))
        diffs = []
        if A[:1] != B[:1]:
            diffs.append("header differs")
        if len(A) != len(B):
            diffs.append(f"rows {len(A) - 1} vs {len(B) - 1}")
        for i, (ra, rb) in enumerate(zip(A[1:], B[1:]), 1):
            if len(ra) != len(rb):
                diffs.append(f"row {i}: {len(ra)} vs {len(rb)} cells")
                continue
            for j, (x, y) in enumerate(zip(ra, rb)):
                if x == y:
                    continue
                fx, fy = num(x), num(y)
                if fx is None or fy is None or not math.isfinite(fx) or not math.isfinite(fy) or abs(fx - fy) > a.tol:
                    diffs.append(f"row {i} col {A[0][j] if j < len(A[0]) else j}: {x!r} vs {y!r}")
        print("MATCH" if not diffs else "DIFF ", rel, f"({len(A) - 1} rows)", "; ".join(diffs[:3]))
        bad += bool(diffs)
    print("all tables match" if not bad else f"{bad} tables differ")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
