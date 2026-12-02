"""Freeze the stage-1 C2 package (E1 DEV-2/ID-PILOT, E2 round 2, the 234-run E3 and its pilot): SHA-256 of every
file under c2/ plus the three modified benchmark files, then mark them read-only (Windows attribute).

    python c2_stage2/freeze/freeze_stage1.py            -> FROZEN_STAGE1_SHA256.csv
    python c2_stage2/freeze/freeze_stage1.py --verify   -> re-hash and compare (exit 1 on any difference)
"""
import csv, hashlib, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "FROZEN_STAGE1_SHA256.csv"
EXTRA = ["marshal_bench/actors/gesture_engine.py", "marshal_bench/actors/traffic_officer.py",
         "marshal_bench/scenarios/_common.py"]


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def files():
    for d, _, fs in os.walk(WS / "c2"):
        if "__pycache__" in d:
            continue
        for f in fs:
            yield (Path(d) / f).relative_to(WS).as_posix()
    yield from EXTRA


def row(rel):
    p = WS / rel
    return dict(relative_path=rel, bytes=p.stat().st_size, sha256=sha(p))


if "--verify" in sys.argv:
    want = {r["relative_path"]: r["sha256"] for r in csv.DictReader(open(OUT, encoding="utf-8"))}
    with ThreadPoolExecutor(12) as ex:
        got = {r["relative_path"]: r["sha256"] for r in ex.map(row, [k for k in want if (WS / k).exists()])}
    bad = [k for k in want if got.get(k) != want[k]]
    print("frozen files:", len(want), "changed or missing:", len(bad))
    for k in bad[:20]:
        print("  ", k)
    sys.exit(1 if bad else 0)
rels = sorted(set(files()))
with ThreadPoolExecutor(12) as ex:
    rows = list(ex.map(row, rels))
with open(OUT, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=["relative_path", "bytes", "sha256"])
    w.writeheader()
    w.writerows(rows)
print("frozen:", len(rows), "files", round(sum(r["bytes"] for r in rows) / 1e9, 2), "GB")
# read-only attribute (reversible with attrib -R); prevents accidental overwrite of stage-1 artifacts
subprocess.call(["attrib", "+R", str(WS / "c2" / "*"), "/S", "/D"], stdout=subprocess.DEVNULL)
for e in EXTRA:
    subprocess.call(["attrib", "+R", str(WS / e)], stdout=subprocess.DEVNULL)
print("read-only attribute set")
