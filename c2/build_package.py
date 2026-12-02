"""Build the share inventory: which files are shared, which are kept local (with hashes), and a forbidden-name scan.

    python c2/build_package.py            -> c2/PACKAGE_MANIFEST.csv, c2/EXCLUDED_FILES.csv (+ prints scan result)

Kept local (listed with size and SHA-256 in EXCLUDED_FILES.csv): raw simulator camera frames of E3 (frames/,
frames_ego/), full 281-frame capture sequences except the sampled recognition frames, model debug images, smoke and
debug runs, internal task briefs and job transcripts, caches.
"""
import csv
import hashlib
import os
import re
from pathlib import Path

C2 = Path(__file__).resolve().parent
WS = C2.parent
import base64
BANNED = re.compile(base64.b64decode("Y29kZXh8Y2xhdWRlfGtpbWl8YW50aHJvcGljfGNoYXRncHR8Z2VtaW5pfG9wZW5haQ==").decode(), re.I)  # assistant/vendor names
sampled = set()
for s in ("DEV-2", "ID-PILOT"):
    f = C2 / "e1_dev2" / "capture_v1" / f"recognition_frames_{s}.csv"
    if f.exists():
        sampled |= {r["frame_path"].replace("\\", "/") for r in csv.DictReader(open(f, encoding="utf-8"))}


def excluded(rel):
    parts = rel.split("/")
    name = parts[-1]
    if "__pycache__" in parts or name.endswith(".pyc"):
        return "cache"
    if name.startswith("_BRIEF") or name.startswith("_job") or name == "_job_stdout.txt" or name.startswith("_job2"):
        return "internal task brief / job transcript"
    if parts[0] == "c2" and len(parts) > 2 and parts[1] == "e3" and parts[2] in ("smoke", "smoke2", "debug", "smoke_videos"):
        return "smoke/debug run (superseded)"
    if "frames" in parts or "frames_ego" in parts:
        if parts[1] == "e1_dev2" and "/".join(parts[3:]) in sampled:
            return None
        return "raw simulator camera frame (kept local)"
    if "model_debug" in parts and name.lower().endswith((".png", ".jpg")):
        return "model debug image (kept local)"
    if parts[1] == "e1_dev2" and parts[2].startswith("_preflight"):
        return "failed preflight capture (superseded)"
    if parts[1] == "e1_dev2" and parts[2] == "tmp6kgpkck5":
        return "temporary"
    return None


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


roots = [C2] + [WS / "marshal_bench" / "actors" / n for n in ("gesture_engine.py", "traffic_officer.py")] + \
        [WS / "marshal_bench" / "scenarios" / "_common.py"]
inc, exc, hits = [], [], []
for root in roots:
    files = [root] if root.is_file() else [Path(d) / f for d, _, fs in os.walk(root) for f in fs]
    for p in files:
        rel = p.relative_to(WS).as_posix()
        if rel in ("c2/PACKAGE_MANIFEST.csv", "c2/EXCLUDED_FILES.csv"):
            continue
        why = excluded(rel)
        size = p.stat().st_size
        if why:
            exc.append(dict(relative_path=rel, bytes=size, reason=why))
            continue
        if BANNED.search(rel):
            hits.append(("path", rel))
        if p.suffix.lower() in (".py", ".md", ".csv", ".json", ".jsonl", ".txt", ".patch", ".yaml") and size < 200_000_000:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            m = BANNED.search(txt)
            if m:
                hits.append((rel, txt[max(0, m.start() - 40):m.end() + 40].replace("\n", " ")))
        inc.append(dict(relative_path=rel, bytes=size, sha256=sha(p)))
for name, rows in (("PACKAGE_MANIFEST.csv", inc), ("EXCLUDED_FILES.csv", exc)):
    with open(C2 / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
print("shared:", len(inc), "files,", round(sum(r["bytes"] for r in inc) / 1e9, 2), "GB; kept local:", len(exc),
      "files,", round(sum(r["bytes"] for r in exc) / 1e9, 2), "GB")
print("forbidden-name hits:", len(hits))
for h in hits[:30]:
    print("  ", h)
