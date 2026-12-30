"""Index every recorded episode directory under tmp/ that holds a scene_trace.jsonl.

Output: reports/marshal_icml_benchmark/_work/agents/trace_index.csv (run_set, controller, episode, path, bytes).
A directory that holds a trace is not descended further; image folders are skipped.
"""
import csv
import os
import sys

OUT = "reports/marshal_icml_benchmark/_work/agents/trace_index.csv"
SKIP = ("frames", "model_inputs", "__pycache__", "figs", "figures", "_pdf", "docgen")   # name prefixes
SKIP_EXACT = ("media",)


def walk(d, rows):
    try:
        it = list(os.scandir(d))
    except OSError:
        return
    names = {e.name for e in it}
    if "scene_trace.jsonl" in names:
        p = d.replace("\\", "/")
        parts = p.split("/")
        size = os.path.getsize(os.path.join(d, "scene_trace.jsonl"))
        rows.append(("/".join(parts[1:-2]), parts[-2], parts[-1], p, size,
                     int("result.json" in names), int("events.json" in names)))
        return
    for e in it:
        if e.is_dir(follow_symlinks=False) and not e.name.startswith(SKIP) and e.name not in SKIP_EXACT:
            walk(e.path, rows)


if __name__ == "__main__":
    rows = []
    for root in sys.argv[1:] or ["tmp"]:
        walk(root, rows)
    rows.sort()
    out = OUT if not os.environ.get("AUDIT_INDEX_OUT") else os.environ["AUDIT_INDEX_OUT"]
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["run_set", "controller", "episode", "path", "trace_bytes", "has_result", "has_events"])
        w.writerows(rows)
    print(len(rows), "episodes;", round(sum(r[4] for r in rows) / 1e9, 2), "GB of traces")
