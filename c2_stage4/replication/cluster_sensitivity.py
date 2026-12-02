"""POST-HOC sensitivity analysis (added 2026-12-02 after an independent review; not in ANALYSIS_PLAN.md).

The planned tests treat the 27 stop-scenario pairs as independent. The design is crossed: 3 systems x 3 stop scenarios
x 3 seeds, the seeds reused across systems and scenarios. This script repeats the minimum-line-distance comparison
at coarser units, so that the conclusion does not rest on the independence of the 27 pairs:
  cell level  : 9 system x scenario cells, each the mean of its 3 seed differences -> exact sign test, Wilcoxon
  seed level  : 3 seeds, each the mean over its 9 cells -> exact sign test (smallest possible p with 3 units is 0.25)
  cluster bootstrap: 95% interval of the median pair difference, resampling the 9 cells (with their seeds) 10,000 times
    python c2_stage4/replication/cluster_sensitivity.py -> CLUSTER_SENSITIVITY.csv
"""
import collections
import csv
from pathlib import Path

import numpy as np
from scipy import stats

HERE = Path(__file__).resolve().parent
rows = list(csv.DictReader(open(HERE / "REP_PAIRS.csv", encoding="utf-8")))
out = []
for comp in ("D4-S3", "D4-N4", "D4-C4", "C4-N4", "S3-N4"):
    P = [r for r in rows if r["comparison"] == comp and r["d_line"] not in ("", "None")]
    cell = collections.defaultdict(list)
    seed = collections.defaultdict(list)
    for r in P:
        cell[(r["system"], r["scenario"])].append(float(r["d_line"]))
        seed[r["seed"]].append(float(r["d_line"]))
    cm = np.array([np.mean(v) for v in cell.values()])
    sm = np.array([np.mean(v) for v in seed.values()])
    rng = np.random.default_rng(0)
    keys = list(cell)
    boot = [np.median(np.concatenate([cell[keys[i]] for i in rng.integers(0, len(keys), len(keys))]))
            for _ in range(10000)]

    def sign_p(x):
        x = x[x != 0]
        return float(stats.binomtest(int((x > 0).sum()), len(x), 0.5).pvalue) if len(x) else None
    out.append(dict(comparison=comp, n_pairs=len(P), n_cells=len(cm), cells_pos=int((cm > 0).sum()),
                    cells_neg=int((cm < 0).sum()), cell_sign_p=round(sign_p(cm), 4),
                    cell_wilcoxon_p=round(float(stats.wilcoxon(cm).pvalue), 4) if len(cm) > 1 else None,
                    n_seeds=len(sm), seeds_pos=int((sm > 0).sum()), seed_sign_p=round(sign_p(sm), 4),
                    median_pair_diff=round(float(np.median([float(r["d_line"]) for r in P])), 3),
                    cluster_boot_lo=round(float(np.percentile(boot, 2.5)), 3),
                    cluster_boot_hi=round(float(np.percentile(boot, 97.5)), 3)))
with open(HERE / "CLUSTER_SENSITIVITY.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
for r in out:
    print(r)
