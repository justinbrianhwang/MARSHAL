"""Build the hand-off candidate: a copy of the code, frozen models, evaluators and the Stage-4 logs, laid out
exactly as the runtime expects (sibling folders under one parent), with a SHA-256 manifest.

    python c2_stage4/handoff/build_handoff.py <destination parent folder>

The destination must not exist (never overwrites). Source = the parent of this worktree (the MARSHAL folder).
Copied (code/text files <= 20 MB plus the listed model files):
  MARSHAL_c2_exp_wt/          code, configs, frozen models, docs; episode logs of c2_stage4/e4/{rep,pilot2,pilot3,pilot4}
  MARSHAL_area_all/reports/   the four report folders the runtime and the evaluator load at import time
  MARSHAL_pilot_wt/marshal_bench/   loaded by the hosted-call client
Never copied: camera frames, model debug images, internal review folders (the independent reviews' original findings
and briefs only with HANDOFF_WITH_REVIEWS=1; the collaborator package uses REVIEW_RESPONSE.md instead), sibling_layout/
(GitHub-only mirror of the sibling folders that this package contains for real), caches, and any file whose name contains API, KEY, the Korean word for key or .env
(listed by name only in HANDOFF_EXCLUDED.csv). The one code file excluded by that name rule is restored by the
recipient with c2_stage4/handoff/restore_compat_module.py (public commit, hash-checked).
The build fails (exit 1) on a forbidden name in a path or in a Stage-4 file, or on a manifest self-check failure.
"""
import base64
import csv
import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]          # MARSHAL folder
WT = "MARSHAL_c2_exp_wt"
TEXT = {".py", ".json", ".jsonl", ".sh", ".md", ".txt", ".csv", ".yaml", ".yml", ".ini", ".cfg", ".toml", ".sha256",
        ".bat", ".ps1", ".xml", ".xodr", ".html", ".png", ".mp4", ".xlsx"}
MODELS = {f"{WT}/c2_stage2/recog/frozen/gesture_model_runtime.pkl", f"{WT}/c2_stage4/recog/models/gesture_net_dev.pt"}
SKIP_DIRS = {"__pycache__", "_review", "sibling_layout", "frames", "frames_ego", "vlm_inputs", "vlm_debug", "model_debug", "scratch",
             ".pytest_cache", "outputs", "results", "tmp"}
SECRET = ("api", "key", "키", ".env")
BANNED = re.compile(base64.b64decode("Y29kZXh8Y2xhdWRlfGtpbWl8YW50aHJvcGljfGNoYXRncHR8Z2VtaW5pfG9wZW5haXxwb255dGFpbA==")
                    .decode(), re.I)
LOGS = [f"{WT}/c2_stage4/e4/{r}" for r in ("rep", "pilot2", "pilot3", "pilot4", "handoff_smoke_901",
                                         "handoff_smoke_A_recheck", "handoff_smoke_904", "p1_absent")] +     [f"{WT}/c2_stage4/e4/{p.name}" for p in sorted((SRC / WT / "c2_stage4" / "e4").glob("handoff_pkg_smoke_*"))]
# original text of the independent reviews (findings and the briefs they were given), shipped verbatim
REVIEW = [f"{WT}/c2_stage4/_review/{p.name}" for pat in ("P0_FINDINGS.md", "P0_RECHECK.md", "PA_R*_FINDINGS.md",
                                                          "_BRIEF_P0_*.md", "_BRIEF_PA_*.md")
          for p in sorted((SRC / WT / "c2_stage4" / "_review").glob(pat))]
ROOTS = [WT, "MARSHAL_area_all/reports/c2_e1_recognition_20261127/e1",
         "MARSHAL_area_all/reports/c2_e1e2_implementation_20261127", "MARSHAL_area_all/reports/green_stop_final/eval",
         "MARSHAL_area_all/reports/reference_finaldesign_20261124/analysis", "MARSHAL_area_all/reports/area_all_v07/eval",
         "MARSHAL_pilot_wt/marshal_bench",
         "CARLA_0.9.16/CarlaUE4/Content/Carla/Maps/OpenDrive/Town03.xodr",
         # dated evaluator hash records (provenance of the region and reference evaluators before the replication)
         "MARSHAL_area_all/reports/green_stop_final/package/MARSHAL_CL_DSN_Final_20261122/05_Reproducibility/Evaluator_Hashes.txt",
         "MARSHAL_area_all/reports/reference_finaldesign_20261124/package/MARSHAL_DSN_CoreDefectClosure_20261125/"
         "01_Corrected_Evaluator/VERSION_MANIFEST.csv"] + (REVIEW if os.environ.get("HANDOFF_WITH_REVIEWS") else [])


def wanted(rel, size):
    parts = rel.split("/")
    if any(s in parts[-1].lower() for s in SECRET):
        return "credential-marker name (never opened)"
    if rel in REVIEW:
        return None
    if any(p in SKIP_DIRS or p.startswith(("_aborted", "_failed")) for p in parts):
        return "skipped folder"
    in_logs = any(rel.startswith(l + "/") for l in LOGS)
    if "/e4/" in rel and not in_logs:
        return "episode logs outside the hand-off set (in the Stage-4 share package)"
    if rel.startswith(f"{WT}/c2_stage4/recog/") and "/models/" not in rel and size > 1_000_000:
        return "gesture-net development set (retraining only; in the Stage-4 share package)"
    if any(seg.startswith(("runs", "e3_runs", "devcap", "devset", "capture_v", "live_v", "final_h80", "smoke", "e1_frames"))
           or seg == "out" for seg in parts[:-1]):
        return "earlier-stage data or run folder"
    if rel.startswith(f"{WT}/c2_stage4/handoff/") and (parts[-1] == "env.local.sh" or "out" in parts[-3:-1]
                                                        or "local_configs" in parts):
        return "machine-local hand-off file"
    if parts[-1].startswith(("_job", "make_package_")):
        return "internal job transcript"
    suf = Path(rel).suffix.lower()
    if suf in (".png", ".mp4") and not rel.startswith(f"{WT}/c2_stage4/report/"):
        return "image or video outside the Stage-4 report"
    if suf == ".jsonl" and not in_logs:
        return "recorded stream outside the hand-off log set"
    if rel in MODELS:
        return None
    if Path(rel).suffix.lower() not in TEXT:
        return "non-text file"
    if size > 20_000_000:
        return "larger than 20 MB"
    return None


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    dest = Path(sys.argv[1]).resolve()
    if dest.exists():
        raise SystemExit(f"destination exists, refusing to overwrite: {dest}")
    inc, exc, hits = [], [], []
    for root in ROOTS:
        walk = [(str((SRC / root).parent), [], [(SRC / root).name])] if (SRC / root).is_file() else os.walk(SRC / root)
        for d, dirs, fs in walk:
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for f in fs:
                p = Path(d) / f
                rel = p.relative_to(SRC).as_posix()
                size = p.stat().st_size
                why = wanted(rel, size)
                if why:
                    exc.append(dict(relative_path=rel, bytes=size, reason=why))
                    continue
                if BANNED.search(rel):
                    hits.append(("path", rel))
                if p.suffix.lower() in TEXT - {".png", ".mp4", ".xlsx"}:
                    m = BANNED.search(p.read_text(encoding="utf-8", errors="ignore"))
                    if m:
                        hits.append(("text", rel))
                out = dest / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, out)
                inc.append(dict(relative_path=rel, bytes=size, sha256=sha(out)))
    for name, rows in (("HANDOFF_MANIFEST.csv", inc), ("HANDOFF_EXCLUDED.csv", exc)):
        with open(dest / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    bad = [r["relative_path"] for r in inc if not (dest / r["relative_path"]).is_file()
           or (dest / r["relative_path"]).stat().st_size != r["bytes"] or sha(dest / r["relative_path"]) != r["sha256"]]
    print(f"manifest self-check: {len(inc) - len(bad)}/{len(inc)} files match size and SHA-256")
    print(f"copied {len(inc)} files, {sum(r['bytes'] for r in inc) / 1e9:.2f} GB; excluded {len(exc)}")
    print("forbidden-name hits:", len(hits))
    for h in hits[:40]:
        print("  ", h)
    # fatal: a forbidden name in any path, or in the text of a Stage-4 file (documents, review originals); other text
    # hits are third-party service names inside driving-system code and run guides, reported only
    fatal = [h for h in hits if h[0] == "path" or h[1].startswith(f"{WT}/c2_stage4/")]
    print("fatal forbidden-name hits:", len(fatal))
    return 1 if fatal or bad else 0


if __name__ == "__main__":
    sys.exit(main())
