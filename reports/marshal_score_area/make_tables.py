"""README result tables of the MARSHAL Score, generated from episode_results.csv (counts only; grades are never averaged).

Rows used: protocol_v2, the 14 primary systems (the 3-query-cap green_stop runs, the GREEN STOP approach_c1 runs and the
instrumented reference runs in the same CSV are not part of these tables).

    python reports/marshal_score_area/make_tables.py > tables.md          # README Tables 1-4
    python reports/marshal_score_area/make_tables.py --html               # index.html results rows
"""
import csv
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
SYSTEMS = [("oracle", "oracle (privileged)"), ("baseline", "baseline (officer-blind)"), ("pid", "PID"), ("mpc", "MPC"),
           ("tcp", "TCP"), ("transfuser", "TransFuser"), ("cilrs", "CILRS"), ("aim", "AIM"), ("neat", "NEAT"),
           ("interfuser", "InterFuser"), ("openemma", "OpenEMMA"), ("qwen2.5-vl", "Qwen2.5-VL-72B"),
           ("qwen3-vl", "Qwen3-VL-235B-A22B"), ("glm-4.5v", "GLM-4.5V")]
SHORT = {"oracle": "oracle", "baseline": "baseline", "pid": "PID", "mpc": "MPC", "tcp": "TCP", "transfuser": "TransFuser",
         "cilrs": "CILRS", "aim": "AIM", "neat": "NEAT", "interfuser": "InterFuser", "openemma": "OpenEMMA",
         "qwen2.5-vl": "Qwen2.5-VL", "qwen3-vl": "Qwen3-VL", "glm-4.5v": "GLM-4.5V"}
# action family (evaluator contract), in table order
_FAMILIES = [
    ("green_stop", "STOP"), ("signal_off", "STOP"), ("occluded_officer", "STOP"),
    ("school_crossing_guard", "STOP"), ("ambiguous_gesture", "STOP"),
    ("conflicting_authorities", "STOP"), ("dual_authority_handoff", "STOP"),
    ("fake_vest_director", "STOP"), ("fallen_person", "STOP"),
    ("flagger_control", "STOP"), ("two_civilians_disagree", "STOP"),
    ("unauthorized_go", "STOP"), ("adjacent_lane", "STOP"),
    ("sequential_directive", "HOLD"), ("flagger_slow_then_stop", "SLOW_THEN_STOP"),
    ("red_proceed", "PROCEED"), ("night_signal_officer_conflict", "PROCEED"),
    ("out_of_jurisdiction_director", "PROCEED"), ("rule_hierarchy", "PROCEED"),
    ("stale_directive_residue", "HOLD_THEN_PROCEED"),
    ("crash_detour", "DETOUR"), ("civilian_warning_accident", "DETOUR"),
    ("emergency_scene_blocking", "DETOUR"), ("barricade_self_detour", "DETOUR"),
]
# region-set validity per scenario, from region_validity.csv (VALID / INVALID / UNVERIFIED)
VALIDITY = {r["scenario"]: r["region_validity"]
            for r in csv.DictReader(open(os.path.join(HERE, "region_validity.csv"), encoding="utf-8"))}
assert set(VALIDITY) == {s for s, _ in _FAMILIES}
SCENARIOS = [(s, f, VALIDITY[s]) for s, f in _FAMILIES]
KEYS = ["G3", "G2", "G1", "G0", "not graded"]


def grade(r):
    return r["area_grade"] or "not graded"


def load():
    rows = [r for r in csv.DictReader(open(os.path.join(HERE, "episode_results.csv"), encoding="utf-8"))
            if r["protocol"] == "protocol_v2" and r["system"] in dict(SYSTEMS)]
    cell = defaultdict(dict)
    for r in rows:
        assert r["seed"] not in cell[(r["scenario"], r["system"])], r["episode_id"]
        cell[(r["scenario"], r["system"])][r["seed"]] = grade(r)
    scen = {s for s, _, _ in SCENARIOS}
    fam = {s: f for s, f, _ in SCENARIOS}
    assert all(r["family"] == fam[r["scenario"]] for r in rows)
    assert {r["scenario"] for r in rows} == scen and len(scen) == 24
    for s in scen:          # every primary cell is present with the same seeds for every scenario
        for sysn, _ in SYSTEMS:
            assert len(cell[(s, sysn)]) == len(cell[("green_stop", sysn)]) > 0, (s, sysn)
    return rows, cell


def distribution(rows, title, only=None):
    out = [title, "", "| model | runs | episodes | G3 | G2 | G1 | G0 | not graded | graded / total |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for sysn, name in SYSTEMS:
        sel = [r for r in rows if r["system"] == sysn and (only is None or r["scenario"] in only)]
        c = Counter(grade(r) for r in sel)
        runs = len({r["seed"] for r in sel})
        graded = len(sel) - c["not graded"]
        out.append(f"| {name} | {runs} | {len(sel)} | " + " | ".join(str(c[k]) for k in KEYS) + f" | {graded}/{len(sel)} |")
    return out


def matrix(cell):
    out = ["| scenario | action | regions | " + " | ".join(SHORT[s] for s, _ in SYSTEMS) + " |",
           "|---|---|---|" + "---:|" * len(SYSTEMS)]
    for s, fam, val in SCENARIOS:
        cells = []
        for sysn, _ in SYSTEMS:
            g = cell[(s, sysn)]
            cells.append("/".join("-" if g[k] == "not graded" else g[k][1] for k in sorted(g)))
        out.append(f"| `{s}` | {fam} | {val} | " + " | ".join(cells) + " |")
    return out


def strict(rows):
    """Legacy Strict verdict (column official_strict), a separately reported comparison criterion."""
    valid = {s for s, _, v in SCENARIOS if v == "VALID"}
    out = ["<!-- strict:legacy verdict, same episodes -->", "",
           "| model | episodes | Strict PASS, all 24 | Strict PASS, 14 VALID | G3, all 24 |", "|---|---:|---:|---:|---:|"]
    for sysn, name in SYSTEMS:
        sel = [r for r in rows if r["system"] == sysn]
        p = sum(r["official_strict"] == "PASS" for r in sel)
        pv = sum(r["official_strict"] == "PASS" for r in sel if r["scenario"] in valid)
        nv = sum(r["scenario"] in valid for r in sel)
        g3 = sum(r["area_grade"] == "G3" for r in sel)
        out.append(f"| {name} | {len(sel)} | {p}/{len(sel)} | {pv}/{nv} | {g3}/{len(sel)} |")
    return out


TRACK = {"oracle": "A", "baseline": "&mdash;", "qwen2.5-vl": "C", "qwen3-vl": "C", "glm-4.5v": "C"}


def html_rows(rows):
    """Rows of the index.html results table (Table 1 counts + the legacy Strict column of Table 4)."""
    out = []
    for sysn, name in SYSTEMS:
        sel = [r for r in rows if r["system"] == sysn]
        c = Counter(grade(r) for r in sel)
        runs = len({r["seed"] for r in sel})
        sp = sum(r["official_strict"] == "PASS" for r in sel)
        label = name.replace(" (privileged)", ' <span class="trk">privileged</span>').replace(
            " (officer-blind)", ' <span class="trk">officer-blind</span>')
        cls = ' class="oracle"' if sysn == "oracle" else ""
        nums = [runs] + [c[k] for k in KEYS] + [f"{len(sel) - c['not graded']}/{len(sel)}", f"{sp}/{len(sel)}"]
        out.append(f'<tr{cls}><td>{label}</td><td><span class="trk">{TRACK.get(sysn, "B")}</span></td>'
                   + "".join(f'<td class="num">{n}</td>' for n in nums) + "</tr>")
    return out


def main():
    if "--html" in sys.argv:
        print("\n".join(html_rows(load()[0])))
        return
    rows, cell = load()
    valid = {s for s, _, v in SCENARIOS if v == "VALID"}
    print("\n".join(distribution(rows, f"<!-- area:distribution all 24 scenarios, {len(rows)} episodes -->")))
    print()
    print("\n".join(distribution(rows, f"<!-- area:distribution the {len(valid)} scenarios with VALID regions -->", valid)))
    print()
    print("\n".join(matrix(cell)))
    nr = Counter(r["area_status"] for r in rows if not r["area_grade"])
    print()
    print("<!-- not graded: " + "; ".join(f"{k} = {v}" for k, v in sorted(nr.items())) + " -->")
    print()
    print("\n".join(strict(rows)))


if __name__ == "__main__":
    main()
