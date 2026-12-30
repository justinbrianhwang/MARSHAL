"""Closed-loop queue of one remote camera-language model (gesture intervention, second round).

    python scripts/gi2_queue.py <qwen25|qwen3|glm46v> <port> <out_root> [--parts p1,p2,p3] [--dry]

Order of presentation (written to <out_root>/presentation_order_<model>.csv as it runs):
  p1  Stage 1 (A0-A3, 9 blocks) under both input conditions. Within a block the condition order is rotated by the
      block index, and which input condition runs first alternates from block to block.
  p2  held-out layout (12 scenes, published prompt); the red-signal conditions F3, F3n, F4, F5 of the three seed-0
      blocks under both input conditions, interleaved the same way.
  p3  the remaining 15 conditions of the extended selection (published prompt).
  p4  Stage 1 scenes of station signal_off with the junction paint hidden in the simulator (published prompt).
  p5  Stage 1 again, published prompt, first request only after the scene's signal is set (controller suffix -set).
One process per episode. An episode in which 3 or more queries failed at the interface is moved to _api_invalid and
run again (at most twice); it is never graded as a driving result. Stops when the ledger reaches the batch stop.
"""
import csv
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]
from marshal_bench.intervention import vlm_gi2 as G  # noqa: E402

GI = ROOT / "tmp" / "_gi"
SEL = "A4,B1n,B1,B2n,B3n,B3,C1n,C1s,C3n,C3s,D1,F3,F3n,F4,F5,G1,G1z,E1o2,E1c2".split(",")
RED = ["F3", "F3n", "F4", "F5"]


def rows(name):
    return [json.loads(l) for l in open(GI / name / "manifest.jsonl", encoding="utf-8")]


def blocks(rs, conds, both):
    out, bl = [], []
    for r in rs:
        if r["intervention"]["block"] not in bl:
            bl.append(r["intervention"]["block"])
    for b, block in enumerate(bl):
        cs = [c for c in conds if any(r["intervention"]["block"] == block and r["intervention"]["condition"] == c for r in rs)]
        cs = cs[b % len(cs):] + cs[:b % len(cs)]
        modes = (["orig", "vis"] if b % 2 == 0 else ["vis", "orig"]) if both else ["orig"]
        for m in modes:
            out += [(m, next(r["scenario_id"] for r in rs if r["intervention"]["block"] == block
                             and r["intervention"]["condition"] == c)) for c in cs]
    return out


def plan(parts):
    jobs = []
    if "p1" in parts:
        jobs += [("stage1", "p1", m, s) for m, s in blocks(rows("stage1"), ["A0", "A1", "A2", "A3"], True)]
    if "p2" in parts:
        jobs += [("stage5", "p2", m, s) for m, s in blocks(rows("stage5"), ["A0", "A1", "A2", "A3"], False)]
        jobs += [("stage3", "p2", m, s) for m, s in blocks(rows("stage3"), RED, True)]
    if "p3" in parts:
        jobs += [("stage3", "p3", m, s) for m, s in blocks(rows("stage3"), [c for c in SEL if c not in RED], False)]
    if "p5" in parts:       # Stage 1 again with the published prompt and no request before the scene's signal is set
        jobs += [("stage1", "p5", "set", s) for _, s in blocks(rows("stage1"), ["A0", "A1", "A2", "A3"], False)]
    if "p4" in parts:       # simulator-level marking control: Stage 1 scenes of station signal_off with the junction paint hidden
        rs = [r for r in rows("stage1") if r["intervention"]["block"].startswith("signaloff")]
        jobs += [("markoff", "p4", m, s) for m, s in blocks(rs, ["A0", "A1", "A2", "A3"], False)]
    return jobs


def api_errors(ctl, ep, since=""):
    """Requests and failed requests of one episode run; since = start time of the attempt (earlier attempts and the
    same scene in another stage are not counted)."""
    n = e = 0
    if os.path.exists(G.LEDGER):
        for l in open(G.LEDGER, encoding="utf-8"):
            try:
                r = json.loads(l)
            except ValueError:      # a record damaged by a concurrent write
                continue
            if r["kind"] == "closed_loop" and r["meta"].get("controller") == ctl and r["meta"].get("episode") == ep and r["ts"].replace("T", " ") >= since:
                n += 1
                e += r["status"] != "ok"
    return n, e


def episode_ok(ep):
    """The episode ran to its end: no exception in the runner (a simulator time-out leaves a result file with one)."""
    row = json.load(open(ep / "result.json", encoding="utf-8"))["row"]
    return not row.get("exception") and row.get("terminated_reason") != "error"


def main():
    mkey, port, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    parts = (sys.argv[sys.argv.index("--parts") + 1] if "--parts" in sys.argv else "p1,p2,p3").split(",")
    jobs = plan(parts)
    if "--dry" in sys.argv:
        print(len(jobs), jobs[:10])
        return
    out.mkdir(parents=True, exist_ok=True)
    helper = ROOT / "tmp" / "_gi2" / "carla_n.py"
    order = out / f"presentation_order_{mkey}.csv"
    for i, (stage, part, mode, sid) in enumerate(jobs):
        ctl = f"vlm-{mkey}-{mode}"
        root = out / stage
        ep = root / ctl / f"gen_{sid}"
        if "--half" in sys.argv and (i >= len(jobs) // 2) != (sys.argv[sys.argv.index("--half") + 1] == "2"):
            continue                      # two queues of one model on two simulators: each takes one half of the plan
        try:                              # ... and neither starts an episode the other has claimed
            (root / ctl).mkdir(parents=True, exist_ok=True)
            os.close(os.open(str(root / ctl / f"{ep.name}.claim"), os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            if not (ep / "result.json").exists():
                continue
        if (ep / "result.json").exists():
            if episode_ok(ep):
                continue
            dst = root / "_run_failed" / ctl / f"{ep.name}_earlier"       # an earlier run of this episode broke off
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(ep), str(dst))
        for attempt in range(3):
            if G.spent() >= G.BATCH_STOP_USD:
                print("BUDGET_STOP", round(G.spent(), 4), flush=True)
                return
            t0 = time.strftime("%F %T")
            log = out / "logs" / f"{ctl}_{sid}_{attempt}.log"
            log.parent.mkdir(exist_ok=True)
            rc = subprocess.run([sys.executable, str(ROOT / "scripts" / "gi2_run.py"), "run", "--manifest",
                                 str(GI / ("stage1" if stage == "markoff" else stage) / "manifest.jsonl"), "--out-root", str(root), "--controller", ctl, "--ids", sid,
                                 "--frames", "ego", "--port", port], stdout=open(log, "w"), stderr=subprocess.STDOUT,
                                env=dict(os.environ, GI2_MARKING_OFF="1" if stage == "markoff" else "0")).returncode
            n, e = api_errors(ctl, ep.name, t0)
            ok = rc == 0 and (ep / "result.json").exists() and episode_ok(ep)
            status = "ok" if ok and e < 3 else "api_invalid" if ok else "run_failed"
            with open(order, "a", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow([i, part, stage, ctl, sid, attempt, t0, time.strftime("%F %T"), rc, n, e, status])
            print(i, len(jobs), ctl, sid, status, "queries", n, "errors", e, "usd", round(G.spent(), 4), flush=True)
            if status == "ok":
                break
            if ep.exists():
                dst = root / ("_api_invalid" if status == "api_invalid" else "_run_failed") / ctl / f"{ep.name}_attempt{attempt}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(ep), str(dst))
            if status == "run_failed" and helper.exists():
                subprocess.run([sys.executable, str(helper), "stop", port])
                time.sleep(10)
                subprocess.run([sys.executable, str(helper), "start", port])
    print("QUEUE_DONE", mkey, time.strftime("%F %T"), flush=True)


if __name__ == "__main__":
    main()
