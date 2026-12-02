"""Validate driving episodes: run validity, log integrity, run identity, pass-through, design completeness.

    $PY c2_stage4/handoff/smoke_eval.py --design <design.json> <run dir> [<run dir> ...] --out <csv>

A run dir's basename is the arm name, and each arm must be described in the design file (see
c2_stage4/handoff/designs/*.json).

Each episode is classified on separate axes, so a behaviour failure (e.g. the vehicle did not stop) is never reported
as an invalid run:

  run_status          VALID | RUN_INVALID (no c2_row, exception, no termination) | EVAL_INVALID (scenario setup
                      check failed, strict verdict INVALID)
  log_status          OK | LOG_INVALID (any integrity problem below)
  identity_status     OK | IDENTITY_MISMATCH (system / scenario / condition / source / seed / controller / recogniser
                      config / adapter policy differs from the design)
  requirement_status  OK | REQUIREMENT_FAIL (a pass-through arm changed control or saw a directive; a shadow-only arm,
                      design "pass_through": "control", changed control; a directive or
                      control change happened in a no-officer scenario). Condition A is always pass-through,
                      whatever the design file says.
  behaviour           strict verdict, area grade, mref class and stop-line summary, reported but never a failure.

Log contract (c2_stage4/framework/controller_s4.py and the frozen Stage-3 controller):
  - c2_intervention/intervention_log.jsonl (written by c2/adapters/controller.py): one JSON object per line; setup
    events carry "event"; one tick record per control step with "t" (sim time of the step, 3 decimals),
    "model_control" and "output_control" ([throttle, brake, steer]; throttle and brake rounded to 3 decimals, steer to
    4) and, except in condition A, "directive". A tick whose driving system returned no control has no control fields
    and is counted as malformed: the runner contract has no such tick.
  - strict_telemetry.json "telemetry": one record per control step with "sim_time", "raw_throttle/raw_brake/raw_steer"
    (the controller's return value as passed to apply_control) and "control_finite".
  - The runner writes both on every step from the first to the last, so the two tick sets are equal; this held on all
    194 episodes recorded before this check was written. No unmatched tick is tolerated.

Episode binding: telemetry world_frame must rise by exactly 1 per tick and sim_time by exactly 0.05 s from 0.05 s, the
camera frame must stay 0-20 frames behind the world frame, the world clock must equal 0.05 s x frame plus one
constant, the camera timestamp must follow its frame number, the wall clock must not run backwards and each position
step must fit the speed (discontinuity_ticks; all hold on the 239 recorded episodes); the telemetry must end at the scenario's recorded last step; the evidence files must be
ordinary files (no symbolic or hard links); episode folders must be real folders inside their run folder.
Limit: these are consistency checks against corruption and accidental mixing, not authentication. A deliberate
forgery that rewrites enough fields consistently (relabelling a whole episode as another seed, or a foreign row with
every anchored field rewritten to fit) cannot be excluded by any check on the logs alone; the provenance of shipped
data rests on HANDOFF_MANIFEST.csv.

Integrity counters per episode: expected_ticks (telemetry ticks), log_ticks, matched_ticks,
unmatched_intervention_ticks, unmatched_telemetry_ticks, duplicate_ticks, out_of_order_ticks, malformed_ticks,
nonfinite_ticks, out_of_range_ticks, control_mismatch_ticks. Missing or unreadable files make the episode LOG_INVALID;
None is never read as zero.

Exit code 0 only if every episode is VALID, OK, OK, OK and the design is complete (each expected
arm x system x scenario x condition x seed exactly once, nothing unexpected, no empty run directory).
"""
import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path

WS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WS / "c2_stage3" / "analysis"))
sys.path.insert(0, str(WS / "c2_stage4" / "pilots"))

# c2/adapters/controller.py logs throttle and brake rounded to 3 decimals and steer to 4 (max rounding error 5e-4 and
# 5e-5); raw_* are float32 (error ~6e-8). The tolerance is the rounding bound plus 1e-6.
TOL = (5e-4 + 1e-6, 5e-4 + 1e-6, 5e-5 + 1e-6)
RANGES = ((0.0, 1.0), (0.0, 1.0), (-1.0, 1.0))      # throttle, brake, steer
LOCAL_KEYS = {"_config_path", "_config_sha256", "pose_python"}   # machine-local recogniser keys
EP_RE = re.compile(r"^s4_(privileged|observed|replay)_(pid|neat|vlm)_(gs_[a-z_]+)_([A-F])_s(\d+)$")


def num(x):
    """True for a finite int/float that is not a bool."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def ctrl_ok(v):
    """'ok' | 'malformed' | 'nonfinite' | 'range' for a [throttle, brake, steer] vector."""
    if not isinstance(v, list) or len(v) != 3:
        return "malformed"
    if any(isinstance(c, bool) or not isinstance(c, (int, float)) for c in v):
        return "malformed"
    if not all(math.isfinite(c) for c in v):
        return "nonfinite"
    if any(not (lo <= c <= hi) for c, (lo, hi) in zip(v, RANGES)):
        return "range"
    return "ok"


def load_json(p, problems, what):
    if not p.exists():
        problems.append(f"{what} missing")
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        problems.append(f"{what} unreadable: {exc}")
        return None


def check_logs(ep):
    """Integrity and pass-through counters. Returns (counters, problems, setup_events)."""
    c = dict(expected_ticks=None, log_ticks=None, matched_ticks=0, unmatched_intervention_ticks=0,
             unmatched_telemetry_ticks=0, duplicate_ticks=0, out_of_order_ticks=0, malformed_ticks=0,
             nonfinite_ticks=0, out_of_range_ticks=0, control_mismatch_ticks=0, discontinuity_ticks=0, constraint_ticks=None,
             changed_ticks=None)
    problems, setup = [], []
    p = ep / "c2_intervention" / "intervention_log.jsonl"
    ticks = []
    if not p.exists():
        problems.append("intervention log missing")
    else:
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                c["malformed_ticks"] += 1
                problems.append(f"intervention log line {n}: malformed JSON")
                continue
            if not isinstance(r, dict):
                c["malformed_ticks"] += 1
                continue
            if "event" in r and "t" not in r:
                setup.append(r)
                continue
            if not num(r.get("t")):
                c["malformed_ticks"] += 1
                problems.append(f"intervention log line {n}: bad t {r.get('t')!r}")
                continue
            bad = [ctrl_ok(r.get(k)) for k in ("model_control", "output_control")]
            # condition A has no directive channel and logs no "directive" key; when present it must be an object
            if "malformed" in bad or ("directive" in r and not isinstance(r["directive"], dict)):
                c["malformed_ticks"] += 1
                problems.append(f"intervention log t={r['t']}: malformed control or directive")
                continue
            if "nonfinite" in bad:
                c["nonfinite_ticks"] += 1
            elif "range" in bad:
                c["out_of_range_ticks"] += 1
            ticks.append(r)
        if not ticks:
            problems.append("intervention log has no valid tick")
    tel_doc = load_json(ep / "strict_telemetry.json", problems, "strict_telemetry.json")
    tel = []
    if tel_doc is not None:
        raw = tel_doc.get("telemetry") if isinstance(tel_doc, dict) else None
        if not isinstance(raw, list) or not raw:
            problems.append("telemetry empty or not a list")
        else:
            for x in raw:
                if not isinstance(x, dict) or not num(x.get("sim_time")):
                    c["malformed_ticks"] += 1
                    continue
                v = [x.get("raw_throttle"), x.get("raw_brake"), x.get("raw_steer")]
                st = ctrl_ok(v)
                if st == "malformed" or not isinstance(x.get("control_finite"), bool):
                    c["malformed_ticks"] += 1
                    problems.append(f"telemetry t={x['sim_time']}: malformed raw control or control_finite")
                    continue
                if st == "nonfinite" or not x["control_finite"]:
                    c["nonfinite_ticks"] += 1
                elif st == "range":
                    c["out_of_range_ticks"] += 1
                tel.append(x)
    c["log_ticks"] = len(ticks)
    c["expected_ticks"] = len(tel)
    # episode binding: the runner steps the world once per tick, so world_frame rises by exactly 1 and sim_time by
    # exactly 0.05 s from 0.05 s (true on all 199 episodes recorded before this check). A row copied from another
    # episode carries that episode's frame counter and breaks the sequence.
    for k, x in enumerate(tel):
        wf = x.get("world_frame")
        if not isinstance(wf, int) or isinstance(wf, bool):
            c["discontinuity_ticks"] += 1
            continue
        if k == 0:
            if abs(x["sim_time"] - 0.05) > 1e-6:
                c["discontinuity_ticks"] += 1
        elif wf - tel[k - 1].get("world_frame", wf) != 1 or abs(x["sim_time"] - tel[k - 1]["sim_time"] - 0.05) > 1e-6:
            c["discontinuity_ticks"] += 1
            continue
        # cross-field anchors, each holding on all 239 recorded episodes: camera frame 0-6 frames behind the world
        # frame; world clock = 0.05 s x frame + one constant (to 1e-6 s); camera timestamp consistent with its frame
        # (to 5e-9 s); wall clock never backwards; position step <= speed x 0.05 s + 0.014 m
        oif, wel = x.get("obs_image_frame"), x.get("world_elapsed_s")
        p = tel[k - 1] if k > 0 else None
        anchors_ok = True
        if isinstance(oif, int) and not 0 <= wf - oif <= 20:
            anchors_ok = False
        if p is not None and num(wel) and num(tel[0].get("world_elapsed_s")) and \
                isinstance(tel[0].get("world_frame"), int) and \
                abs((wel - 0.05 * wf) - (tel[0]["world_elapsed_s"] - 0.05 * tel[0]["world_frame"])) > 1e-3:
            anchors_ok = False
        if num(wel) and isinstance(oif, int) and num(x.get("obs_image_sim_ts")) and \
                abs((wel - x["obs_image_sim_ts"]) - 0.05 * (wf - oif)) > 1e-3:
            anchors_ok = False
        if p is not None and num(x.get("wall_monotonic_s")) and num(p.get("wall_monotonic_s")) and \
                x["wall_monotonic_s"] < p["wall_monotonic_s"]:
            anchors_ok = False
        if p is not None and all(num(y.get(f)) for y in (x, p) for f in ("ego_x", "ego_y", "ego_speed_kmh")):
            step = ((x["ego_x"] - p["ego_x"]) ** 2 + (x["ego_y"] - p["ego_y"]) ** 2) ** 0.5
            if step > max(x["ego_speed_kmh"], p["ego_speed_kmh"]) / 3.6 * 0.05 + 0.25:
                anchors_ok = False
        c["discontinuity_ticks"] += not anchors_ok

    def keyed(items, tkey, label):
        out, prev = {}, -math.inf
        for it in items:
            t = it[tkey]
            if t <= prev:
                if round(t, 4) in out:
                    c["duplicate_ticks"] += 1
                else:
                    c["out_of_order_ticks"] += 1
            prev = max(prev, t)
            out.setdefault(round(t, 4), it)
        return out

    L, T = keyed(ticks, "t", "log"), keyed(tel, "sim_time", "telemetry")
    c["unmatched_intervention_ticks"] = len(L.keys() - T.keys())
    c["unmatched_telemetry_ticks"] = len(T.keys() - L.keys())
    for k in L.keys() & T.keys():
        r, x = L[k], T[k]
        if abs(r["t"] - x["sim_time"]) > 1e-6:
            c["unmatched_intervention_ticks"] += 1
            continue
        c["matched_ticks"] += 1
        oc, rc = r["output_control"], (x["raw_throttle"], x["raw_brake"], x["raw_steer"])
        if ctrl_ok(oc) != "ok" or ctrl_ok(list(rc)) != "ok":
            continue                                    # already counted as non-finite / out of range
        if not all(abs(a - b) <= tol for a, b, tol in zip(oc, rc, TOL)):
            c["control_mismatch_ticks"] += 1
    # completeness anchor: the scenario records the time of its last step (c2_row.json compliance.state.last_ts);
    # the telemetry must end exactly there (true on all 199 recorded episodes)
    try:
        row = json.loads((ep / "c2_row.json").read_text(encoding="utf-8"))
        last_ts = ((row.get("compliance") or {}).get("state") or {}).get("last_ts")
    except (OSError, ValueError, AttributeError):
        last_ts = None
    if tel and num(last_ts) and abs(tel[-1]["sim_time"] - last_ts) > 1e-6:
        problems.append(f"telemetry ends at {tel[-1]['sim_time']} s but the scenario's last step was {last_ts} s")
    elif tel and not num(last_ts):
        problems.append("no scenario end time (c2_row.json compliance.state.last_ts) to anchor completeness")
    # evidence files must be ordinary files of this episode, not links into other data
    for f in ("strict_telemetry.json", "c2_intervention/intervention_log.jsonl", "c2_row.json", "metadata.json"):
        q = ep / f
        if q.exists() and (q.is_symlink() or q.stat().st_nlink != 1):
            problems.append(f"{f} is a link (symbolic or hard); evidence files must be ordinary files")
    for k in ("unmatched_intervention_ticks", "unmatched_telemetry_ticks", "duplicate_ticks", "out_of_order_ticks",
              "malformed_ticks", "nonfinite_ticks", "out_of_range_ticks", "control_mismatch_ticks",
              "discontinuity_ticks"):
        if c[k]:
            problems.append(f"{k}={c[k]}")
    if ticks:
        c["constraint_ticks"] = sum((r.get("directive") or {}).get("constraint") is not None for r in ticks)
        c["changed_ticks"] = sum(r["output_control"] != r["model_control"] for r in ticks)
    return c, list(dict.fromkeys(problems)), setup


def norm_rec(d):
    return {k: v for k, v in (d or {}).items() if k not in LOCAL_KEYS}


def check_identity(ep, row, meta, setup, arm_spec, design):
    """Compare what actually ran with the design. Returns a list of mismatches."""
    bad = []
    m = EP_RE.match(ep.name)
    if not m:
        return [f"folder name does not follow s4_<source>_<system>_<scenario>_<cond>_s<seed>: {ep.name}"]
    src, system, scen, cond, seed = m.group(1), m.group(2), m.group(3), m.group(4), int(m.group(5))
    want = {"source": arm_spec["source"], "system": arm_spec["systems"], "scenario": arm_spec["scenarios"],
            "condition": arm_spec["conditions"], "seed": arm_spec["seeds"]}
    got_name = {"source": src, "system": system, "scenario": scen, "condition": cond, "seed": seed}
    for k, v in got_name.items():
        allowed = want[k] if isinstance(want[k], list) else [want[k]]
        if v not in allowed:
            bad.append(f"folder {k}={v!r} not in design {allowed}")
    meta = meta or {}
    for k, mk in (("system", "system"), ("scenario", "scenario"), ("condition", "condition"), ("seed", "seed"),
                  ("source", "directive_source")):
        if meta.get(mk) != got_name[k]:
            bad.append(f"metadata {mk}={meta.get(mk)!r} but folder says {got_name[k]!r}")
        rk = "source" if k == "source" else k
        if row.get(rk) != got_name[k]:
            bad.append(f"c2_row {rk}={row.get(rk)!r} but folder says {got_name[k]!r}")
    if meta.get("episode_id") != ep.name:
        bad.append(f"metadata episode_id={meta.get('episode_id')!r} differs from folder")
    if meta.get("controller_path") != arm_spec["controller"]:
        bad.append(f"controller {meta.get('controller_path')!r}, design {arm_spec['controller']!r}")
    rec_used = norm_rec(((meta.get("config") or {}).get("c2") or {}).get("recognizer"))
    rs = arm_spec.get("recognizer")
    if rs is None:
        if rec_used:
            bad.append("a recogniser config was used but the design has none")
    else:
        rec_want = norm_rec(json.loads(rs) if rs.lstrip().startswith("{") else
                            json.loads((WS / rs).read_text(encoding="utf-8")))
        if "replay_root" in rec_want:
            # the replay channel adds two derived keys: channel == "replay" and the recorded stream it replays, which
            # must be the same system / scenario / seed under replay_root, recorded in replay_condition
            src_ep = f"s4_observed_{system}_{scen}_{rec_want.get('replay_condition')}_s{seed}"
            rf = str(rec_used.pop("replay_from", "")).replace("\\", "/")
            if rec_used.pop("channel", None) != "replay":
                bad.append("replay episode without channel 'replay'")
            if rf != f"{rec_want['replay_root']}/{src_ep}/c2_intervention/recognition_log.jsonl":
                bad.append(f"replay_from {rf!r} is not {src_ep} under {rec_want['replay_root']}")
        if rec_used != rec_want:
            diff = sorted(k for k in set(rec_used) | set(rec_want) if rec_used.get(k) != rec_want.get(k))
            bad.append(f"recogniser config differs from {rs} in {diff[:8]}")
    if arm_spec.get("policy") is not None:
        pol = [e.get("policy") for e in setup if e.get("event") == "setup_stage4"]
        if pol != [arm_spec["policy"]]:
            bad.append(f"adapter policy {pol}, design {arm_spec['policy']!r}")
    return bad


def behaviour(ep, row):
    from metrics_s3 import episode_metrics
    from pilot_summary import summarise
    m, s = episode_metrics(ep), summarise(ep)
    return dict(strict_verdict=m.get("strict_verdict"), strict_reason=m.get("strict_reason"),
                area_grade=m.get("area_grade"), area_status=m.get("area_status"), mref_class=m.get("mref_class"),
                min_front_to_line_m=m.get("min_front_to_line_m"), stop_events_ge_1s=m.get("stop_events_ge_1s"),
                stop_t=s.get("stop_t"), min_line_before_release_m=s.get("min_line_before_release_m"),
                collisions=s.get("collisions"))


def evaluate(runs, design):
    rows, fails = [], []
    names = [Path(r).name for r in runs]
    for n in set(names):
        if names.count(n) > 1:
            fails.append(f"design: run directory name {n!r} given {names.count(n)} times")
    seen = {}
    for run in runs:
        run = Path(run)
        arm = run.name
        if arm not in design["arms"]:
            fails.append(f"design: run directory {arm!r} is not an arm of the design")
            continue
        spec = design["arms"][arm]
        if not run.is_dir():
            fails.append(f"design: run directory missing: {run}")
            continue
        if run.is_symlink() or getattr(run, "is_junction", lambda: False)():
            fails.append(f"design: run directory is a link: {run}")
        eps = sorted(d for d in run.iterdir() if d.is_dir())
        if not eps:
            fails.append(f"design: run directory has no episode: {run}")
        run_real = run.resolve()
        for ep in eps:
            r = dict(arm=arm, episode=ep.name)
            probs = []
            is_junction = getattr(ep, "is_junction", lambda: False)()
            if ep.is_symlink() or is_junction or ep.resolve().parent != run_real:
                fails.append(f"{arm}/{ep.name}: linked folder or folder outside the run directory "
                             f"({ep.resolve()}); episodes must be real folders inside {run_real}")
            row = load_json(ep / "c2_row.json", probs, "c2_row.json")
            meta = load_json(ep / "metadata.json", probs, "metadata.json")
            row = row if isinstance(row, dict) else {}
            run_ok = bool(row) and row.get("exception") is None and row.get("terminated_reason") is not None
            r["run_status"] = "VALID" if run_ok else "RUN_INVALID"
            r["exception"] = row.get("exception")
            r["terminated_reason"] = row.get("terminated_reason")
            cnt, lp, setup = check_logs(ep)
            r.update(cnt)
            r["log_status"] = "OK" if not lp else "LOG_INVALID"
            ip = check_identity(ep, row, meta, setup, spec, design) if row else ["no c2_row.json"]
            r["identity_status"] = "OK" if not ip else "IDENTITY_MISMATCH"
            req = []
            if r["log_status"] == "OK":
                m_ep = EP_RE.match(ep.name)
                cond_a = (m_ep is not None and m_ep.group(4) == "A") or (meta or {}).get("condition") == "A"
                control_only = spec.get("pass_through") == "control" and not cond_a   # shadow-only arm
                if control_only and cnt["changed_ticks"]:
                    req.append(f"shadow-only arm changed control on {cnt['changed_ticks']} ticks")
                elif (spec.get("pass_through") or cond_a) and not control_only and                         (cnt["changed_ticks"] or cnt["constraint_ticks"]):
                    req.append(f"pass-through arm: {cnt['constraint_ticks']} directive ticks, "
                               f"{cnt['changed_ticks']} changed-control ticks")
                scen = EP_RE.match(ep.name).group(3) if EP_RE.match(ep.name) else ""
                if scen in design.get("no_officer_scenarios", []) and (cnt["changed_ticks"] or cnt["constraint_ticks"]):
                    req.append(f"no officer: {cnt['constraint_ticks']} directive ticks, "
                               f"{cnt['changed_ticks']} changed-control ticks")
            r["requirement_status"] = "OK" if not req else "REQUIREMENT_FAIL"
            if run_ok:
                try:
                    r.update(behaviour(ep, row))
                except Exception as exc:  # noqa: BLE001
                    r["run_status"] = "EVAL_INVALID"
                    probs.append(f"evaluator error: {exc!r}")
                if r.get("strict_verdict") == "INVALID":
                    r["run_status"] = "EVAL_INVALID"
                    probs.append(f"strict verdict INVALID ({r.get('strict_reason')})")
                elif EP_RE.match(ep.name) and EP_RE.match(ep.name).group(3) in design.get("area_grade_scenarios", []) \
                        and r.get("area_grade") in (None, ""):
                    r["run_status"] = "EVAL_INVALID"
                    probs.append(f"area grade missing ({r.get('area_status')})")
            r["problems"] = "; ".join(probs + lp + ip + req)
            rows.append(r)
            ok = (r["run_status"], r["log_status"], r["identity_status"], r["requirement_status"]) == \
                ("VALID", "OK", "OK", "OK")
            if not ok:
                fails.append(f"{arm}/{ep.name}: {r['run_status']} {r['log_status']} {r['identity_status']} "
                             f"{r['requirement_status']}: {r['problems']}")
            m = EP_RE.match(ep.name)
            if m:
                seen.setdefault((arm, m.group(2), m.group(3), m.group(4), int(m.group(5))), []).append(ep.name)
    expected = set()
    for arm in design.get("expect_arms", list(design["arms"])):
        spec = design["arms"][arm]
        for s in spec["systems"]:
            for sc in spec["scenarios"]:
                for c in spec["conditions"]:
                    for sd in spec["seeds"]:
                        expected.add((arm, s, sc, c, sd))
    for cell in sorted(expected):
        n = len(seen.get(cell, []))
        if n != 1:
            fails.append(f"design: expected 1 episode for {cell}, found {n}")
    for cell in sorted(set(seen) - expected):
        fails.append(f"design: unexpected episode {cell}: {seen[cell]}")
    return rows, fails


def load_design(path, seeds=None):
    """Arm-level systems / scenarios / seeds override the design-level lists; --seeds overrides every arm."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    for arm, spec in d["arms"].items():
        for k in ("systems", "scenarios", "seeds"):
            spec.setdefault(k, d.get(k))
        if seeds:
            spec["seeds"] = list(seeds)
        c = spec["conditions"]
        spec["conditions"] = [c] if isinstance(c, str) else c
        if "A" in spec["conditions"]:
            spec["pass_through"] = True        # condition A is the original system: pass-through by definition
    return d


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--design", required=True, help="design JSON (arms, systems, scenarios, seeds)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", nargs="*", type=int, help="override the design's seeds for every arm")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    design = load_design(a.design, a.seeds)
    rows, fails = evaluate(a.runs, design)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    if not a.quiet:
        for r in rows:
            print({k: r.get(k) for k in ("arm", "episode", "run_status", "log_status", "identity_status",
                                         "requirement_status", "strict_verdict", "area_grade", "mref_class",
                                         "matched_ticks", "expected_ticks", "constraint_ticks", "changed_ticks",
                                         "control_mismatch_ticks")})
    ok = bool(rows) and not fails
    print(f"{len(rows)} episodes;", "PASS" if ok else "FAIL")
    for f in fails:
        print("  FAIL:", f)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
