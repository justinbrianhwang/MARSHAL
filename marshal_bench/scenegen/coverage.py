"""Coverage grid arithmetic of the scenario-generation plan (motif sets per cell, combinations per set).

A motif set fills a cell when every motif in it fills the cell; a set of three or more motifs exists only if every
pair inside it can exist (plan s.5). Each set expands into 27 level combinations (difficulty x severity x complexity)
or, in the reduced option, a 3 x 3 Latin square of nine.
"""
from __future__ import annotations

import itertools
import os
from functools import lru_cache
from typing import Dict, List, Tuple

import yaml

LIB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library.yaml")
LEVELS = (1, 2, 3)


@lru_cache(maxsize=1)
def library() -> dict:
    with open(LIB_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def motif_sets(cell: str, lib: dict | None = None) -> List[Tuple[int, ...]]:
    """All motif sets of a cell: singles, plus every clique (size >= 2) of the cell's pair graph."""
    c = (lib or library())["cells"][cell]
    motifs = sorted(c["motifs"])
    pairs = {tuple(sorted(p)) for p in c.get("pairs", [])}
    singles_only = set(c.get("singles_only", []))
    out = [(m,) for m in motifs]
    pool = [m for m in motifs if m not in singles_only]
    for k in range(2, len(pool) + 1):
        for combo in itertools.combinations(pool, k):
            if all(tuple(sorted(p)) in pairs for p in itertools.combinations(combo, 2)):
                out.append(combo)
    if c.get("requires_precedence"):          # "Two at once" is pairs and larger only: a single cannot disagree with itself
        out = [s for s in out if len(s) >= 2]
    return out


def latin_square() -> List[Tuple[int, int, int]]:
    """Nine (D, S, C) combinations: every D x S pair once, C = 1 + (D + S) mod 3 (cyclic Latin square)."""
    return [(d, s, 1 + (d + s) % 3) for d in LEVELS for s in LEVELS]


def full_factorial() -> List[Tuple[int, int, int]]:
    return [(d, s, c) for d in LEVELS for s in LEVELS for c in LEVELS]


def plan_counts(lib: dict | None = None, include_two_at_once: bool = False) -> Dict[str, dict]:
    lib = lib or library()
    rows = {}
    for cell in lib["grid"]["cells"]:
        sets = motif_sets(cell, lib)
        conditional = bool(lib["cells"][cell].get("requires_precedence"))
        counted = sets if (include_two_at_once or not conditional) else []
        rows[cell] = dict(sets=len(counted), sets_if_all_rankings_decided=len(sets), conditional=conditional,
                          combinations=27 * len(counted), latin=9 * len(counted),
                          by_size={k: sum(1 for s in sets if len(s) == k) for k in sorted({len(s) for s in sets})},
                          set_list=["+".join(map(str, s)) for s in sets])
    return rows


def totals(lib: dict | None = None) -> dict:
    base = plan_counts(lib)
    full = plan_counts(lib, include_two_at_once=True)
    n = sum(r["sets"] for r in base.values())
    n_all = sum(r["sets"] for r in full.values())
    return dict(sets=n, combinations=27 * n, latin_square=9 * n, sets_with_two_at_once=n_all,
                combinations_with_two_at_once=27 * n_all, episodes_14_systems_one_seed=27 * n * 14)


def shortfall(lib: dict | None = None) -> int:
    """Scenes still needed for >= target valid scenes in every cell (plan s.2 'by this arithmetic')."""
    lib = lib or library()
    tgt = lib["grid"]["target_valid_per_cell"]
    return sum(max(0, tgt - v[0]) for v in lib["grid"]["existing"].values())


if __name__ == "__main__":
    t = totals()
    assert (t["sets"], t["combinations"], t["latin_square"]) == (64, 1728, 576), t
    assert (t["sets_with_two_at_once"], t["combinations_with_two_at_once"]) == (75, 2025), t
    assert t["episodes_14_systems_one_seed"] == 24192, t
    assert shortfall() == 24
    for cell, r in plan_counts(include_two_at_once=True).items():
        print(f"{cell:22s} sets={r['sets_if_all_rankings_decided']:3d} {r['by_size']} {r['set_list']}")
    print(t)
