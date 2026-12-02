"""Freeze stage 2 (c2_stage2/: selection framework, recogniser gates, captures, privileged E, the invalid first E4
batch, the 78-run corrected E4 batch, reviews, report, package manifests): SHA-256 of every file, then read-only.
Stage 1 (c2/) stays under its own freeze (c2_stage2/freeze/FROZEN_STAGE1_SHA256.csv).

    python c2_stage3/freeze/freeze_stage2.py --readonly            -> set the read-only attribute on every file now
    python c2_stage3/freeze/freeze_stage2.py --part light          -> FROZEN_STAGE2_SHA256.csv (all files except raw
                                                                      camera frames and model input/debug images)
    python c2_stage3/freeze/freeze_stage2.py --part heavy --threads 2 -> FROZEN_STAGE2_FRAMES_SHA256.csv (those images)
    python c2_stage3/freeze/freeze_stage2.py --part light --verify -> re-hash and compare (exit 1 on any difference)
Two parts so that the small, analysis-relevant files are hashed first; the image folders (hundreds of GB) are hashed
with few threads because parallel random reads stall the disk the simulator loads from.
"""
import csv, hashlib, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
HEAVY = {"frames", "frames_ego", "vlm_inputs", "vlm_debug", "model_debug"}
PART = sys.argv[sys.argv.index("--part") + 1] if "--part" in sys.argv else "light"
THREADS = int(sys.argv[sys.argv.index("--threads") + 1]) if "--threads" in sys.argv else 4
OUT = Path(__file__).resolve().parent / ("FROZEN_STAGE2_SHA256.csv" if PART == "light" else "FROZEN_STAGE2_FRAMES_SHA256.csv")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def files():
    for d, _, fs in os.walk(WS / "c2_stage2"):
        if "__pycache__" in d:
            continue
        heavy = bool(HEAVY & set(Path(d).relative_to(WS).parts))
        if heavy != (PART == "heavy"):
            continue
        for f in fs:
            yield (Path(d) / f).relative_to(WS).as_posix()


def row(rel):
    p = WS / rel
    return dict(relative_path=rel, bytes=p.stat().st_size, sha256=sha(p))


if "--readonly" in sys.argv:
    subprocess.call(["attrib", "+R", str(WS / "c2_stage2" / "*"), "/S", "/D"], stdout=subprocess.DEVNULL)
    print("read-only attribute set")
    sys.exit(0)
if "--verify" in sys.argv:
    want = {r["relative_path"]: r["sha256"] for r in csv.DictReader(open(OUT, encoding="utf-8"))}
    with ThreadPoolExecutor(THREADS) as ex:
        got = {r["relative_path"]: r["sha256"] for r in ex.map(row, [k for k in want if (WS / k).exists()])}
    bad = [k for k in want if got.get(k) != want[k]]
    print("frozen files:", len(want), "changed or missing:", len(bad))
    for k in bad[:20]:
        print("  ", k)
    sys.exit(1 if bad else 0)
rels = sorted(set(files()))
with ThreadPoolExecutor(THREADS) as ex:
    rows = list(ex.map(row, rels))
with open(OUT, "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=["relative_path", "bytes", "sha256"])
    w.writeheader()
    w.writerows(rows)
print("frozen:", len(rows), "files", round(sum(r["bytes"] for r in rows) / 1e9, 2), "GB")
