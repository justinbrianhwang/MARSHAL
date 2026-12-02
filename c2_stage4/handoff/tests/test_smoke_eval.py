"""Adversarial regression tests for smoke_eval.py.

    $PY c2_stage4/handoff/tests/test_smoke_eval.py [--fixture c2_stage4/e4/handoff_smoke_904] [--report <md>]

Each test copies the real seed-904 smoke episodes (A and D4, PID, gs_stop and gs_absent; frames excluded) into a
temporary folder, applies one corruption, runs smoke_eval.main() as a subprocess and checks the exit code and the
reason. Exit code 0 only if every test behaves as expected.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS = HERE.parents[2]
EVAL = HERE.parent / "smoke_eval.py"
DESIGN = HERE.parent / "designs" / "smoke.json"
SKIP = shutil.ignore_patterns("frames", "frames_ego", "model_debug", "*.png", "*.jpg")
D_STOP, D_ABS = "D4/s4_observed_pid_gs_stop_C_s904", "D4/s4_observed_pid_gs_absent_C_s904"
A_STOP = "A/s4_privileged_pid_gs_stop_A_s904"


def lines(p):
    return p.read_text(encoding="utf-8").splitlines()


def write_lines(p, ls):
    p.write_text("\n".join(ls) + "\n", encoding="utf-8")


def ilog(root, ep):
    return root / ep / "c2_intervention" / "intervention_log.jsonl"


def tick_idx(ls, k=10):
    """Index of the k-th tick line (lines with "t")."""
    return [i for i, x in enumerate(ls) if '"t":' in x][k]


def edit_tick(root, ep, k, fn):
    p = ilog(root, ep)
    ls = lines(p)
    i = tick_idx(ls, k)
    r = json.loads(ls[i])
    fn(r)
    ls[i] = json.dumps(r)
    write_lines(p, ls)


def edit_tel(root, ep, k, fn):
    p = root / ep / "strict_telemetry.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d["telemetry"][k])
    p.write_text(json.dumps(d), encoding="utf-8")


def edit_meta(root, ep, fn):
    p = root / ep / "metadata.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d)
    p.write_text(json.dumps(d), encoding="utf-8")


def t05(r):
    r["t"] = round(r["t"] + 0.01, 3)


def t07(root):
    p = ilog(root, D_STOP)
    ls = lines(p)
    i, j = tick_idx(ls, 10), tick_idx(ls, 11)
    ls[i], ls[j] = ls[j], ls[i]
    write_lines(p, ls)


def t06(root):
    p = ilog(root, D_STOP)
    ls = lines(p)
    i = tick_idx(ls, 10)
    ls.insert(i, ls[i])
    write_lines(p, ls)


def t12(root):
    p = ilog(root, D_STOP)
    ls = lines(p)
    ls[tick_idx(ls, 10)] = '{"t": 0.55, "model_control": [0.6, 0.0'
    write_lines(p, ls)


def t14(root):
    return [root / "A", root / "D4", root / "D4"]


def t15(root):
    dst = root / "D4" / "s4_observed_pid_gs_stop_C_s905"
    shutil.copytree(root / D_STOP, dst)
    edit_meta(root, "D4/s4_observed_pid_gs_stop_C_s905", lambda d: d.update(seed=905, episode_id=dst.name))
    rowp = dst / "c2_row.json"
    row = json.loads(rowp.read_text(encoding="utf-8"))
    row["seed"] = 905
    rowp.write_text(json.dumps(row), encoding="utf-8")


def t17(root):
    def change(r):
        r["output_control"] = [0.0, 0.5, r["output_control"][2]]
    edit_tick(root, D_ABS, 50, change)
    t = json.loads(lines(ilog(root, D_ABS))[tick_idx(lines(ilog(root, D_ABS)), 50)])["t"]
    p = root / D_ABS / "strict_telemetry.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    for x in d["telemetry"]:                      # keep the telemetry consistent, so only the requirement fails
        if abs(x["sim_time"] - t) < 1e-6:
            x["raw_throttle"], x["raw_brake"] = 0.0, 0.5
    p.write_text(json.dumps(d), encoding="utf-8")


def t17b(root):
    edit_tick(root, D_ABS, 50, lambda r: r["directive"].update(constraint="SLOW"))


# a second real episode for the transplant tests; taken from the same e4/ folder as --fixture (set in main), so the
# tests run from any copy that has the recorded logs (they are not in Git)
REP_STOP_301 = WS / "c2_stage4" / "e4" / "rep" / "D4" / "s4_observed_pid_gs_stop_C_s301"


def t23(root):
    """Transplant the t = 0.5 s intervention tick and telemetry row from another real episode (rep D4, seed 301)."""
    src_l = [json.loads(x) for x in lines(REP_STOP_301 / "c2_intervention" / "intervention_log.jsonl") if '"t":' in x]
    src_t = json.loads((REP_STOP_301 / "strict_telemetry.json").read_text(encoding="utf-8"))["telemetry"]
    rl = next(r for r in src_l if abs(r["t"] - 0.5) < 1e-9)
    rt = next(x for x in src_t if abs(x["sim_time"] - 0.5) < 1e-9)
    p = ilog(root, D_STOP)
    ls = lines(p)
    i = next(k for k, x in enumerate(ls) if '"t":' in x and abs(json.loads(x)["t"] - 0.5) < 1e-9)
    ls[i] = json.dumps(rl)
    write_lines(p, ls)
    q = root / D_STOP / "strict_telemetry.json"
    d = json.loads(q.read_text(encoding="utf-8"))
    j = next(k for k, x in enumerate(d["telemetry"]) if abs(x["sim_time"] - 0.5) < 1e-9)
    d["telemetry"][j] = rt
    q.write_text(json.dumps(d), encoding="utf-8")


def t24(root):
    """Arm A changes control, and the design file given omits pass_through for A."""
    edit_tick(root, A_STOP, 10, lambda r: r.update(model_control=[0.1, 0.0, r["model_control"][2]]))
    d = json.loads(DESIGN.read_text(encoding="utf-8"))
    d["arms"]["A"].pop("pass_through", None)
    (root / "wrong_design.json").write_text(json.dumps(d), encoding="utf-8")
    return {"design": root / "wrong_design.json"}


def junction(link, target):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def t25(root):
    """An expected D4 episode is a junction to a folder outside the run directory."""
    outside = root / "outside"
    outside.mkdir()
    shutil.move(str(root / D_STOP), str(outside / "ep"))
    junction(root / D_STOP, outside / "ep")


def t26(root):
    """The D4 run directory itself is a junction."""
    shutil.move(str(root / "D4"), str(root / "D4_real"))
    junction(root / "D4", root / "D4_real")


def t27(root):
    """As T23, then rewrite the transplanted row's world_frame to fit the local sequence."""
    t23(root)
    q = root / D_STOP / "strict_telemetry.json"
    d = json.loads(q.read_text(encoding="utf-8"))
    tel = d["telemetry"]
    j = next(k for k, x in enumerate(tel) if abs(x["sim_time"] - 0.5) < 1e-9)
    tel[j]["world_frame"] = tel[j - 1]["world_frame"] + 1
    q.write_text(json.dumps(d), encoding="utf-8")


def t32(root):
    """As T27, and also rewrite obs_image_frame and world_elapsed_s of the foreign row to fit the local sequence."""
    t27(root)
    q = root / D_STOP / "strict_telemetry.json"
    d = json.loads(q.read_text(encoding="utf-8"))
    tel = d["telemetry"]
    j = next(k for k, x in enumerate(tel) if abs(x["sim_time"] - 0.5) < 1e-9)
    prev = tel[j - 1]
    tel[j]["obs_image_frame"] = tel[j]["world_frame"] - (prev["world_frame"] - prev["obs_image_frame"])
    tel[j]["world_elapsed_s"] = prev["world_elapsed_s"] + 0.05
    q.write_text(json.dumps(d), encoding="utf-8")


def t28(root):
    """Remove the last intervention tick and the last telemetry row together."""
    p = ilog(root, D_STOP)
    ls = lines(p)
    k = max(i for i, x in enumerate(ls) if '"t":' in x)
    del ls[k]
    write_lines(p, ls)
    q = root / D_STOP / "strict_telemetry.json"
    d = json.loads(q.read_text(encoding="utf-8"))
    d["telemetry"].pop()
    q.write_text(json.dumps(d), encoding="utf-8")


def t29(root):
    """Add 100000 to every world_frame of one episode (increments of one preserved)."""
    q = root / D_STOP / "strict_telemetry.json"
    d = json.loads(q.read_text(encoding="utf-8"))
    for x in d["telemetry"]:
        x["world_frame"] += 100000
    q.write_text(json.dumps(d), encoding="utf-8")


def t30(root):
    """Replace the telemetry file with a hard link to an identical file outside the run folder."""
    import os
    q = root / D_STOP / "strict_telemetry.json"
    outside = root / "outside_tel.json"
    shutil.copy2(q, outside)
    q.unlink()
    os.link(outside, q)


def t31(root):
    """KNOWN LIMIT: relabel every identity field of all episodes from seed 904 to 905 (content unchanged)."""
    for arm in ("A", "D4"):
        for ep in list((root / arm).iterdir()):
            new = ep.with_name(ep.name.replace("_s904", "_s905"))
            ep.rename(new)
            for f, keys in (("c2_row.json", ("seed",)), ("metadata.json", ("seed", "episode_id"))):
                fp = new / f
                d = json.loads(fp.read_text(encoding="utf-8"))
                d["seed"] = 905
                if "episode_id" in keys:
                    d["episode_id"] = new.name
                fp.write_text(json.dumps(d), encoding="utf-8")
    return {"design": DESIGN, "seed": "905"}


def nan_out(r):
    r["output_control"][0] = float("nan")


TESTS = [
    ("T01", "complete, unmodified logs", None, 0, "PASS"),
    ("T02", "intervention log missing", lambda R: ilog(R, D_STOP).unlink(), 1, "intervention log missing"),
    ("T03", "telemetry missing", lambda R: (R / D_STOP / "strict_telemetry.json").unlink(), 1,
     "strict_telemetry.json missing"),
    ("T04", "intervention log with setup events only (no tick)",
     lambda R: write_lines(ilog(R, D_STOP), [x for x in lines(ilog(R, D_STOP)) if '"t":' not in x]), 1,
     "intervention log has no valid tick"),
    ("T04b", "intervention log empty file", lambda R: ilog(R, D_STOP).write_text("", encoding="utf-8"), 1,
     "intervention log has no valid tick"),
    ("T05", "one tick time shifted (no telemetry counterpart)", lambda R: edit_tick(R, D_STOP, 10, t05), 1,
     "unmatched_intervention_ticks"),
    ("T06", "duplicated tick", t06, 1, "duplicate_ticks"),
    ("T07", "two ticks out of order", t07, 1, "out_of_order_ticks"),
    ("T08", "NaN in output_control", lambda R: edit_tick(R, D_STOP, 10, nan_out), 1, "nonfinite_ticks"),
    ("T09", "Infinity in telemetry raw_brake",
     lambda R: edit_tel(R, D_STOP, 10, lambda x: x.update(raw_brake=float("inf"))), 1, "nonfinite_ticks"),
    ("T09b", "control_finite false in telemetry",
     lambda R: edit_tel(R, D_STOP, 10, lambda x: x.update(control_finite=False)), 1, "nonfinite_ticks"),
    ("T09c", "control_finite missing in telemetry",
     lambda R: edit_tel(R, D_STOP, 10, lambda x: x.pop("control_finite")), 1, "malformed"),
    ("T10", "output_control with 2 components",
     lambda R: edit_tick(R, D_STOP, 10, lambda r: r["output_control"].pop()), 1, "malformed"),
    ("T10b", "string control component",
     lambda R: edit_tick(R, D_STOP, 10, lambda r: r["model_control"].__setitem__(1, "0")), 1, "malformed"),
    ("T10c", "boolean control component in telemetry",
     lambda R: edit_tel(R, D_STOP, 10, lambda x: x.update(raw_brake=True)), 1, "malformed"),
    ("T10d", "brake out of range",
     lambda R: edit_tel(R, D_STOP, 10, lambda x: x.update(raw_brake=1.5)), 1, "out_of_range_ticks"),
    ("T11", "sent control differs from logged output (throttle +0.01)",
     lambda R: edit_tel(R, D_STOP, 10, lambda x: x.update(raw_throttle=x["raw_throttle"] + 0.01)), 1,
     "control_mismatch_ticks"),
    ("T11b", "steer differs by 2e-4 (above the 4-decimal rounding bound)",
     lambda R: edit_tel(R, D_STOP, 10, lambda x: x.update(raw_steer=x["raw_steer"] + 2e-4)), 1,
     "control_mismatch_ticks"),
    ("T12", "malformed JSON line", t12, 1, "malformed JSON"),
    ("T13", "required episode missing", lambda R: shutil.rmtree(R / D_STOP), 1, "found 0"),
    ("T14", "duplicate episodes (run directory given twice)", t14, 1, "given 2 times"),
    ("T15", "unexpected extra episode (seed 905)", t15, 1, "unexpected episode"),
    ("T16", "metadata condition D instead of C", lambda R: edit_meta(R, D_STOP, lambda d: d.update(condition="D")), 1,
     "metadata condition"),
    ("T16b", "metadata source privileged instead of observed",
     lambda R: edit_meta(R, D_STOP, lambda d: d.update(directive_source="privileged")), 1, "metadata directive_source"),
    ("T16c", "system neat in metadata", lambda R: edit_meta(R, D_STOP, lambda d: d.update(system="neat")), 1,
     "metadata system"),
    ("T16d", "different recogniser config (one threshold changed)",
     lambda R: edit_meta(R, D_STOP, lambda d: d["config"]["c2"]["recognizer"].update(
         {next(k for k in d["config"]["c2"]["recognizer"] if not k.startswith("_") and k != "pose_python"): "X"})), 1,
     "recogniser config differs"),
    ("T16e", "adapter policy stage3 instead of feasibility",
     lambda R: write_lines(ilog(R, D_STOP), [x.replace('"policy": "feasibility"', '"policy": "stage3"')
                                             for x in lines(ilog(R, D_STOP))]), 1, "adapter policy"),
    ("T16f", "controller path changed",
     lambda R: edit_meta(R, D_STOP, lambda d: d.update(controller_path="x:Y")), 1, "controller"),
    ("T17", "control changed with no officer (log and telemetry consistent)", t17, 1, "no officer"),
    ("T17b", "directive constraint with no officer", t17b, 1, "no officer"),
    ("T17c", "pass-through arm A changes control",
     lambda R: edit_tick(R, A_STOP, 10, lambda r: r.update(model_control=[0.1, 0.0, r["model_control"][2]])), 1,
     "pass-through arm"),
    ("T18", "behaviour failure in a valid run (A drives through STOP, G0): must PASS", None, 0, "PASS"),
    ("T19", "episode exception recorded",
     lambda R: (R / D_STOP / "c2_row.json").write_text(json.dumps(dict(
         json.loads((R / D_STOP / "c2_row.json").read_text(encoding="utf-8")), exception="RuntimeError()")),
         encoding="utf-8"), 1, "RUN_INVALID"),
    ("T20", "c2_row.json missing", lambda R: (R / D_STOP / "c2_row.json").unlink(), 1, "c2_row.json missing"),
    ("T21", "empty run directory", lambda R: [shutil.rmtree(d) for d in (R / "D4").iterdir()] and None, 1,
     "has no episode"),
    ("T22", "metadata.json missing", lambda R: (R / D_STOP / "metadata.json").unlink(), 1, "metadata.json missing"),
    ("T23", "tick and telemetry row transplanted from another real episode", t23, 1, "discontinuity_ticks"),
    ("T24", "arm A changes control and the design file omits pass_through", t24, 1, "pass-through arm"),
    ("T25", "episode folder is a junction to a folder outside the run directory", t25, 1, "outside the run directory"),
    ("T26", "run directory is a junction", t26, 1, "run directory is a link"),
    ("T27", "transplanted row with world_frame rewritten to fit", t27, 1, "discontinuity_ticks"),
    ("T28", "last tick removed from both log and telemetry", t28, 1, "scenario's last step"),
    ("T29", "every world_frame of an episode offset by 100000", t29, 1, "discontinuity_ticks"),
    ("T30", "telemetry file is a hard link to a file outside the run", t30, 1, "is a link"),
    ("T32", "foreign row with world_frame, obs_image_frame and world_elapsed_s rewritten to fit", t32, 1,
     "discontinuity_ticks"),
    ("T31", "KNOWN LIMIT (documented): every identity field relabelled to another seed passes", t31, 0, "PASS"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", default=str(WS / "c2_stage4" / "e4" / "handoff_smoke_904"),
                    help="the seed-904 smoke episodes; the replication logs are read from <fixture>/../rep")
    ap.add_argument("--report", default="")
    ap.add_argument("--legacy", default="", help="run the corruptions against an earlier smoke_eval.py (old CLI) "
                    "to record which of them it accepted; expectations are not checked")
    a = ap.parse_args()
    fixture = Path(a.fixture)
    global REP_STOP_301
    REP_STOP_301 = fixture.parent / "rep" / "D4" / "s4_observed_pid_gs_stop_C_s301"
    base = Path(tempfile.mkdtemp(prefix="smoke_eval_tests_"))
    clean = base / "clean"
    for arm in ("A", "D4"):
        shutil.copytree(fixture / arm, clean / arm, ignore=SKIP)
    out, n_ok = [], 0
    for tid, desc, corrupt, want_rc, want_text in TESTS:
        root = base / tid
        shutil.copytree(clean, root)
        runs, design, seed_arg = None, DESIGN, "904"
        if corrupt is not None:
            res = corrupt(root)
            runs = res if isinstance(res, list) else None
            design = res["design"] if isinstance(res, dict) else DESIGN
            seed_arg = res.get("seed", "904") if isinstance(res, dict) else "904"
        runs = runs or [root / "A", root / "D4"]
        if a.legacy:
            cmd = [sys.executable, a.legacy, *map(str, runs), "--out", str(root / "out.csv"), "--expect-arms", "A",
                   "D4", "--expect-scenarios", "gs_stop", "gs_absent", "--expect-seed", "904"]
        else:
            cmd = [sys.executable, str(EVAL), *map(str, runs), "--design", str(design), "--seeds", seed_arg,
                   "--out", str(root / "out.csv"), "--quiet"]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        text = p.stdout + p.stderr
        extra = True
        if tid == "T18" and not a.legacy:           # the valid behaviour failure must be reported as such, not as invalid
            import csv
            rows = {r["episode"]: r for r in csv.DictReader(open(root / "out.csv", encoding="utf-8"))}
            r = rows["s4_privileged_pid_gs_stop_A_s904"]
            extra = r["run_status"] == "VALID" and r["strict_verdict"] == "FAIL" and r["area_grade"] == "G0"
        ok = p.returncode == want_rc and (want_text in text or bool(a.legacy)) and extra
        n_ok += ok
        first = next((ln.strip() for ln in text.splitlines() if "FAIL:" in ln or "Error" in ln),
                     text.strip().splitlines()[-1] if text.strip() else "")
        out.append((tid, desc, want_rc, p.returncode, "ok" if ok else "UNEXPECTED", first[:220]))
        print(f"{tid:5s} {'ok ' if ok else 'BAD'} rc={p.returncode} (want {want_rc}) {desc}")
    shutil.rmtree(base, ignore_errors=True)
    print(f"{n_ok}/{len(TESTS)} tests behaved as expected")
    if a.report:
        md = ["| test | corruption | expected exit | observed exit | result | first reported reason |",
              "|---|---|---|---|---|---|"]
        md += [f"| {t} | {d} | {w} | {o} | {r} | `{f.replace('|', '/')}` |" for t, d, w, o, r, f in out]
        Path(a.report).write_text("\n".join(md) + f"\n\n{n_ok}/{len(TESTS)} as expected.\n", encoding="utf-8")
    return 0 if n_ok == len(TESTS) else 1


if __name__ == "__main__":
    sys.exit(main())
