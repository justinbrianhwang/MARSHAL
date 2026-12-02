"""Copy the shared files (PACKAGE_MANIFEST.csv) to a NEW AI_Share folder and verify every file by SHA-256 read-back.

    python c2_stage2/upload_package.py <AI_Share folder> <new folder name>

Refuses to run if the target folder already exists (never overwrites earlier artifacts). Writes
DRIVE_UPLOAD_VERIFICATION.csv (local) and copies it into the target. This verifies the local synchronized Drive folder
only; it is not a Google server-side check.
"""
import csv
import hashlib
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

S2 = Path(__file__).resolve().parent
WS = S2.parent
dest = Path(sys.argv[1]) / sys.argv[2]
if dest.exists():
    raise SystemExit(f"target exists, refusing to overwrite: {dest}")
rows = list(csv.DictReader(open(S2 / "PACKAGE_MANIFEST.csv", encoding="utf-8")))
extra = ["c2_stage2/PACKAGE_MANIFEST.csv", "c2_stage2/EXCLUDED_FILES.csv"]


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def copy(rel, want):
    src, dst = WS / rel, dest / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    got = sha(dst)
    want = want or sha(src)
    return dict(relative_path=rel, bytes=src.stat().st_size, sha256_local=want, sha256_drive_readback=got,
                match=got == want)


jobs = [(r["relative_path"], r["sha256"]) for r in rows] + [(e, None) for e in extra]
with ThreadPoolExecutor(16) as ex:
    out = list(ex.map(lambda j: copy(*j), jobs))
with open(S2 / "DRIVE_UPLOAD_VERIFICATION.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
shutil.copy2(S2 / "DRIVE_UPLOAD_VERIFICATION.csv", dest / "c2_stage2" / "DRIVE_UPLOAD_VERIFICATION.csv")
bad = [o for o in out if not o["match"]]
print("files:", len(out), "bytes:", sum(o["bytes"] for o in out), "mismatches:", len(bad))
for b in bad[:20]:
    print("  MISMATCH", b["relative_path"])
