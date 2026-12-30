"""Scenario generator CLI (offline steps).

  python scripts/scenegen.py list-templates
  python scripts/scenegen.py coverage
  python scripts/scenegen.py generate --seed 0 [--layout-expansion] [--out DIR]
  python scripts/scenegen.py validate --manifest DIR/manifest.jsonl     # regenerate every row, compare hashes
  python scripts/scenegen.py show --seed 0 --index 12 [--layout-expansion]

Simulation steps (compile, run-oracle, replay, record-video) live in scripts/scenegen_run.py.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from marshal_bench.scenegen import coverage, generate as G  # noqa: E402

SRC = [ROOT / "marshal_bench/scenegen" / f for f in ("generate.py", "coverage.py", "library.yaml", "layouts.py",
                                                     "layouts_town03.json", "stoplines_town03_carla10.json",
                                                     "layouts_town03_v2.json", "stations_v2.py", "compile.py")]
DEFAULT_OUT = ROOT / "reports/scenario_generation/data"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cmd_list(_a):
    lib = coverage.library()
    print(G.TEMPLATE_ID, G.GENERATOR_VERSION)
    for c in lib["cells"]:
        print(f"  cell {c:28s} sets={len(coverage.motif_sets(c))}")
    print("totals", json.dumps(coverage.totals()))


def cmd_coverage(_a):
    print(json.dumps(coverage.totals(), indent=1))
    print("shortfall", coverage.shortfall())


def _row(sc):
    lay = sc.get("layout") or {}
    return dict(scenario_id=sc["scenario_id"], index=sc["scenario_index"], cell=sc["cell"],
                motif_set="+".join(map(str, sc["motif_set"])), perturbation=sc.get("perturbation") or "",
                D=sc["levels"]["D"], S=sc["levels"]["S"], C=sc["levels"]["C"], status=sc["status"],
                station=lay.get("station", ""), layout_class=lay.get("layout_class", ""),
                expected=">".join(p["action"] for p in (sc.get("expected") or {}).get("phases", [])),
                evaluator_family=(sc.get("evaluator") or {}).get("family", ""),
                d_trigger_m=(sc.get("timing") or {}).get("d_trigger_m", ""),
                reasons=" | ".join(f"{v['label']}: {v['reason']}" for v in sc["validation"]),
                config_hash=sc["config_hash"], semantic_signature=sc["semantic_signature"])


def cmd_generate(a):
    if getattr(a, "v2", False):
        G.enable_v2()
    if getattr(a, "layouts", None):
        G.LAYOUT_DB = a.layouts
    out = Path(a.out) / f"seed_{a.seed}{'_layoutx' if a.layout_expansion else ''}"
    if out.exists() and any(out.iterdir()) and not a.force:
        sys.exit(f"{out} exists; pass --force to rewrite this generator output (never used for research results)")
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    scs = G.generate_seed(a.seed, layout_expansion=a.layout_expansion)
    dt = time.perf_counter() - t0
    with open(out / "manifest.jsonl", "w", encoding="utf-8") as f:
        for sc in scs:
            f.write(G.canonical(sc) + "\n")
    rows = [_row(sc) for sc in scs]
    for name, keep in (("accepted.csv", lambda r: r["status"] == "VALID"), ("rejected.csv", lambda r: r["status"] != "VALID")):
        with open(out / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(r for r in rows if keep(r))
    st = collections.Counter(r["status"] for r in rows)
    reasons = collections.Counter(v["label"] for sc in scs for v in sc["validation"])
    valid = [sc for sc in scs if sc["status"] == "VALID"]
    summary = dict(
        generator_version=G.GENERATOR_VERSION, template_id=G.TEMPLATE_ID, master_seed=a.seed,
        layout_expansion=a.layout_expansion, generation_time_s=round(dt, 2), candidates=len(scs),
        status_counts=dict(st), reason_label_counts=dict(reasons),
        unique_config_hashes=len({sc["config_hash"] for sc in scs}),
        valid_unique_semantic_signatures=len({sc["semantic_signature"] for sc in valid}),
        valid_per_cell=dict(collections.Counter(sc["cell"] for sc in valid)),
        valid_per_expected=dict(collections.Counter(r["expected"] for r in rows if r["status"] == "VALID")),
        valid_per_layout_class=dict(collections.Counter(r["layout_class"] for r in rows if r["status"] == "VALID")),
        source_sha256={p.name: _sha(p) for p in SRC},
        manifest_sha256=_sha(out / "manifest.jsonl"))
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("candidates", "status_counts", "generation_time_s")}, indent=1))
    print("wrote", out)


def cmd_validate(a):
    if a.v2:
        G.enable_v2()
    if a.layouts:
        G.LAYOUT_DB = a.layouts
    rows = [json.loads(l) for l in open(a.manifest, encoding="utf-8")]
    lx = "_layoutx" in Path(a.manifest).parent.name
    bad = [r["scenario_index"] for r in rows
           if G.generate(r["master_seed"], r["template_id"], r["scenario_index"], layout_expansion=lx)["config_hash"] != r["config_hash"]]
    print(f"{len(rows)} rows regenerated, {len(bad)} hash mismatches", bad[:20])
    sys.exit(1 if bad else 0)


FACETS = (lambda r: r["cell"], lambda r: tuple(r["motif_set"]), lambda r: ("D", r["levels"]["D"]), lambda r: ("S", r["levels"]["S"]),
          lambda r: ("C", r["levels"]["C"]), lambda r: r["evaluator"]["family"], lambda r: r["device"],
          lambda r: r["layout"]["layout_class"], lambda r: r["environment"]["weather"], lambda r: (r.get("severity") or {}).get("occupant"))


def sample(rows, n, seed=0):
    """Greedy facet cover over VALID rows (every cell, motif set, level, family, device, layout class, weather and S3
    occupant at least once), then seeded stratified fill by cell. Deterministic for a given manifest and seed."""
    import random
    V = sorted((r for r in rows if r["status"] == "VALID"), key=lambda r: r["scenario_id"])
    need = {(i, f(r)) for r in V for i, f in enumerate(FACETS)}
    pick = []
    while need and len(pick) < n:
        best = max(V, key=lambda r: (sum((i, f(r)) in need for i, f in enumerate(FACETS)), r["scenario_id"]))
        if not any((i, f(best)) in need for i, f in enumerate(FACETS)):
            break
        pick.append(best)
        need -= {(i, f(best)) for i, f in enumerate(FACETS)}
    rng = random.Random(seed)
    by_cell = collections.defaultdict(list)
    for r in V:
        if r not in pick:
            by_cell[r["cell"]].append(r)
    cells = sorted(by_cell)
    while len(pick) < n and any(by_cell.values()):
        for c in cells:
            if by_cell[c] and len(pick) < n:
                pick.append(by_cell[c].pop(rng.randrange(len(by_cell[c]))))
    return pick, need


def cmd_sample(a):
    rows = [json.loads(l) for l in open(a.manifest, encoding="utf-8")]
    pick, uncovered = sample(rows, a.n, a.seed)
    Path(a.out).write_text("\n".join(r["scenario_id"] for r in pick) + "\n", encoding="utf-8")
    print(f"{len(pick)} scenes -> {a.out}; facet values left uncovered: {sorted(map(str, uncovered))}")
    for r in pick:
        print(r["scenario_id"], r["cell"], r["motif_set"], r["levels"], r["evaluator"]["family"], r["device"],
              r["layout"]["layout_class"], r["environment"]["weather"])


SEMANTIC = {"UNRESOLVED_PRECEDENCE", "AMBIGUOUS_EXPECTED_BEHAVIOR", "INVALID_AUTHORITY_CONFIGURATION", "SEVERITY_NOT_REALISABLE",
            "NOT_DERIVED"}
PHYSICAL = {"INVALID_GEOMETRY", "INVALID_ACTOR_PLACEMENT", "INVALID_VISIBILITY", "INSUFFICIENT_STOPPING_DISTANCE",
            "INSUFFICIENT_MANEUVERING_SPACE", "REQUIRES_ANTICIPATION", "INVALID_EVENT_SEQUENCE", "UNREACHABLE_EVENT"}
INSTANT = {"UNSUPPORTED_ASSET", "EVALUATOR_UNSUPPORTED"}


def funnel(rows):
    """Sequential funnel: a candidate leaves at the first stage one of its reasons belongs to."""
    lab = [{v["label"] for v in r["validation"]} for r in rows]
    sem = [r for r, l in zip(rows, lab) if not l & SEMANTIC]
    phy = [r for r in sem if not {v["label"] for v in r["validation"]} & PHYSICAL]
    ins = [r for r in phy if not {v["label"] for v in r["validation"]} & INSTANT]
    uni = [r for r in ins if r["status"] == "VALID"]
    return dict(theoretical=len(rows), semantically_valid=len(sem), physically_feasible=len(phy), instantiable=len(ins),
                unique=len(uni))


def cmd_tables(a):
    import csv as _csv
    d = Path(a.dir)
    rows = [json.loads(l) for l in open(d / "manifest.jsonl", encoding="utf-8")]
    out = d / "tables"
    out.mkdir(exist_ok=True)

    def w(name, recs):
        with open(out / name, "w", newline="", encoding="utf-8") as f:
            ww = _csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in recs for k in r)))
            ww.writeheader()
            ww.writerows(recs)
    fu = funnel(rows)
    w("funnel.csv", [dict(stage=k, candidates=v) for k, v in fu.items()])
    cells = sorted({r["cell"] for r in rows})
    labels = sorted({r["status"] for r in rows})
    w("status_by_cell.csv", [dict(cell=c, total=sum(r["cell"] == c for r in rows),
                                  **{l: sum(r["cell"] == c and r["status"] == l for r in rows) for l in labels}) for c in cells])
    w("reason_labels_by_cell.csv", [dict(cell=c, **{l: sum(c == r["cell"] and any(v["label"] == l for v in r["validation"]) for r in rows)
                                                   for l in sorted({v["label"] for r in rows for v in r["validation"]})}) for c in cells])
    cov = []
    for c in cells:
        for ax in "DSC":
            for lv in (1, 2, 3):
                sel = [r for r in rows if r["cell"] == c and r["levels"][ax] == lv]
                cov.append(dict(cell=c, axis=ax, level=lv, candidates=len(sel), valid=sum(r["status"] == "VALID" for r in sel)))
    w("coverage_cell_axis_level.csv", cov)
    ms = collections.defaultdict(list)
    for r in rows:
        ms[(r["cell"], "+".join(map(str, r["motif_set"])))].append(r)
    w("coverage_cell_motif_set.csv", [dict(cell=k[0], motif_set=k[1], candidates=len(v), valid=sum(x["status"] == "VALID" for x in v),
                                           first_reason=collections.Counter(x["status"] for x in v).most_common(1)[0][0]) for k, v in sorted(ms.items())])
    grid = []
    for c in cells:
        for D in (1, 2, 3):
            for S in (1, 2, 3):
                for C in (1, 2, 3):
                    sel = [r for r in rows if r["cell"] == c and (r["levels"]["D"], r["levels"]["S"], r["levels"]["C"]) == (D, S, C)]
                    grid.append(dict(cell=c, D=D, S=S, C=C, candidates=len(sel), valid=sum(r["status"] == "VALID" for r in sel)))
    w("coverage_cell_DSC.csv", grid)
    dups = [dict(scenario_id=r["scenario_id"], status=r["status"], cell=r["cell"], motif_set="+".join(map(str, r["motif_set"])),
                 levels=f"D{r['levels']['D']}S{r['levels']['S']}C{r['levels']['C']}", of=r["validation"][-1]["reason"])
            for r in rows if r["status"] in ("DUPLICATE", "NEAR_DUPLICATE")]
    w("duplicates.csv", dups or [dict(scenario_id="", status="none")])
    sig = collections.Counter(r["semantic_signature"] for r in rows if r["status"] == "VALID")
    w("semantic_signature_multiplicity.csv", [dict(multiplicity=m, signatures=n) for m, n in sorted(collections.Counter(sig.values()).items())])
    from marshal_bench.scenegen import legacy
    w("legacy_mapping.csv", legacy.rows())
    print(json.dumps(fu), "->", out)


def cmd_show(a):
    print(json.dumps(G.generate(a.seed, G.TEMPLATE_ID, a.index, layout_expansion=a.layout_expansion), indent=1))


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("list-templates").set_defaults(f=cmd_list)
    sp.add_parser("coverage").set_defaults(f=cmd_coverage)
    g = sp.add_parser("generate")
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--layout-expansion", action="store_true")
    g.add_argument("--out", default=str(DEFAULT_OUT))
    g.add_argument("--force", action="store_true")
    g.add_argument("--v2", action="store_true", help="generator 0.2 options (marshal_bench/scenegen/generate.enable_v2)")
    g.add_argument("--layouts", default=None, help="layout / station set (default: the curated layouts_town03.json)")
    g.set_defaults(f=cmd_generate)
    v = sp.add_parser("validate")
    v.add_argument("--manifest", required=True)
    v.add_argument("--v2", action="store_true")
    v.add_argument("--layouts", default=None)
    v.set_defaults(f=cmd_validate)
    m = sp.add_parser("sample")
    m.add_argument("--manifest", required=True)
    m.add_argument("--n", type=int, default=40)
    m.add_argument("--seed", type=int, default=0)
    m.add_argument("--out", required=True)
    m.set_defaults(f=cmd_sample)
    tb = sp.add_parser("tables")
    tb.add_argument("--dir", required=True, help="generator output directory (with manifest.jsonl)")
    tb.set_defaults(f=cmd_tables)
    s = sp.add_parser("show")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--index", type=int, required=True)
    s.add_argument("--layout-expansion", action="store_true")
    s.set_defaults(f=cmd_show)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
