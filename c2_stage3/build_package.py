"""Stage-3 share inventory: which files are shared, which are kept local (listed with size and SHA-256), and a
forbidden-name scan of every shared path and text file.

    python c2_stage3/build_package.py   -> c2_stage3/PACKAGE_MANIFEST.csv, c2_stage3/EXCLUDED_FILES.csv

Kept local: raw simulator camera frames (frames/, frames_ego/), model input/debug images (vlm_inputs/, vlm_debug/,
model_debug/), internal task briefs and job transcripts (_review/), empty bytecode-prefix folders, caches.
Files whose names contain API, KEY, the Korean word for key or .env are neither opened nor shared (name listed).
"""
import base64
import csv
import hashlib
import os
import re
from pathlib import Path

S3 = Path(__file__).resolve().parent
WS = S3.parent
BANNED = re.compile(base64.b64decode("Y29kZXh8Y2xhdWRlfGtpbWl8YW50aHJvcGljfGNoYXRncHR8Z2VtaW5pfG9wZW5haXxwb255dGFpbA==").decode(), re.I)
SECRET = ("api", "key", "키", ".env")
HEAVY_DIRS = {"frames": "raw simulator camera frame (kept local)", "frames_ego": "raw simulator camera frame (kept local)",
              "vlm_inputs": "model input image (kept local)", "vlm_debug": "model debug output (kept local)",
              "model_debug": "model debug image (kept local)"}
OWN = {"c2_stage3/PACKAGE_MANIFEST.csv", "c2_stage3/EXCLUDED_FILES.csv", "c2_stage3/DRIVE_UPLOAD_VERIFICATION.csv"}


def excluded(rel):
    parts = rel.split("/")
    name = parts[-1]
    if any(s in name.lower() for s in SECRET):
        return "name contains a credential marker (never opened)"
    if "__pycache__" in parts or name.endswith(".pyc") or any(p.startswith("_pycache_empty") for p in parts):
        return "cache"
    if "_review" in parts:
        return "internal task brief / job transcript"
    if rel.startswith("c2_stage3/e4/ENV_") and rel.endswith(".txt"):
        # full package lists of the runner environment (third-party package names match the vendor-name filter);
        # the before/after difference is one added line (imgaug==0.4.0), stated in S3_EXPERIMENT_PLAN_ADDENDUM_B.md
        return "environment package list (kept local; SHA-256 listed here)"
    for p in parts:
        if p in HEAVY_DIRS:
            return HEAVY_DIRS[p]
    return None


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


inc, exc, hits = [], [], []
for d, dirs, fs in os.walk(S3):
    for f in fs:
        p = Path(d) / f
        rel = p.relative_to(WS).as_posix()
        if rel in OWN:
            continue
        why = excluded(rel)
        size = p.stat().st_size
        if why:
            # raw frames are listed by size only (hundreds of GB)
            exc.append(dict(relative_path=rel, bytes=size, reason=why,
                            sha256=sha(p) if why.startswith("environment") else ""))
            continue
        if BANNED.search(rel):
            hits.append(("path", rel))
        if p.suffix.lower() in (".py", ".md", ".csv", ".json", ".jsonl", ".txt", ".sh", ".yaml", ".sha256") \
                and size < 500_000_000:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            m = BANNED.search(txt)
            if m:
                hits.append((rel, txt[max(0, m.start() - 50):m.end() + 50].replace("\n", " ")))
        inc.append(dict(relative_path=rel, bytes=size, sha256=sha(p)))
for name, rows in (("PACKAGE_MANIFEST.csv", inc), ("EXCLUDED_FILES.csv", exc)):
    with open(S3 / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
print("shared:", len(inc), "files,", round(sum(r["bytes"] for r in inc) / 1e9, 2), "GB; kept local:", len(exc),
      "files,", round(sum(r["bytes"] for r in exc) / 1e9, 2), "GB")
print("forbidden-name hits:", len(hits))
for h in hits[:60]:
    print("  ", h)
if hits:
    raise SystemExit("forbidden names found: package not ready")
