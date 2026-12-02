"""Prespecified H2 sample sizes (computed BEFORE any H2 collection; no H2 data is opened or produced here).

    python c2_stage2/h2/h2_sample_size.py   -> h2/H2_SAMPLE_SIZE.csv, h2/H2_SAMPLE_SIZE.md

Unit = one independent episode (one station x seed); observations within an episode are not counted as independent.
Tests (one-sided alpha = 0.05, power >= 0.80, exact binomial, no normal approximation):
  P  proportion criterion "rate >= c": smallest n such that, if the true episode-level rate is c + delta,
     P(one-sided 95 % Clopper-Pearson lower bound >= c) >= 0.80.
  Z  rare-event criterion (R3, R4, R2b, S1, S4): smallest n and allowance k such that <= k events out of n bounds
     the rate below u (exact one-sided 95 %) and P(<= k events) >= 0.80 if the true rate is u/4.
  M  paired closed-loop comparison (selection E vs the better single mechanism, binary ideal outcome, same seed):
     exact one-sided McNemar test on discordant pairs; smallest n reaching power 0.80 for the assumed discordant
     probabilities (p_E_only, p_single_only).
"""
import csv
from math import comb, lgamma, exp, log
from pathlib import Path

OUT = Path(__file__).resolve().parent
ALPHA, POWER = 0.05, 0.80


def binom_pmf(k, n, p):
    if p <= 0:
        return 1.0 if k == 0 else 0.0
    if p >= 1:
        return 1.0 if k == n else 0.0
    return exp(lgamma(n + 1) - lgamma(k + 1) - lgamma(n - k + 1) + k * log(p) + (n - k) * log(1 - p))


def binom_sf(k, n, p):          # P(X >= k)
    return sum(binom_pmf(i, n, p) for i in range(k, n + 1))


def min_successes(n, c):
    """smallest k with one-sided exact lower bound >= c, i.e. P(X >= k | p = c) <= alpha."""
    for k in range(n + 1):
        if binom_sf(k, n, c) <= ALPHA:
            return k
    return None


def n_proportion(c, delta, nmax=2000):
    p1 = min(c + delta, 0.999)
    for n in range(5, nmax):
        k = min_successes(n, c)
        if k is not None and binom_sf(k, n, p1) >= POWER:
            return n, k
    return None, None


def n_zero(u, nmax=3000):
    """smallest n (and allowance k) with: k events of n => exact one-sided 95 % upper bound < u, and
    P(<= k events | true rate u/4) >= 0.80."""
    for n in range(1, nmax):
        k = max((j for j in range(n + 1) if 1 - binom_sf(j + 1, n, u) <= ALPHA), default=None)  # P(X<=j|u)<=a
        if k is not None and 1 - binom_sf(k + 1, n, u / 4) >= POWER:
            return n, k, round(1 - binom_sf(k + 1, n, u / 4), 3)
    return None, None, None


def n_mcnemar(p10, p01, nmax=2000):
    pd = p10 + p01
    q = p10 / pd
    crit = {}
    for n in range(5, nmax):
        pw = 0.0
        for d in range(n + 1):
            if d not in crit:
                crit[d] = next((k for k in range(d + 1) if binom_sf(k, d, 0.5) <= ALPHA), None) if d else None
            if crit[d] is None:
                continue
            pw += binom_pmf(d, n, pd) * binom_sf(crit[d], d, q)
        if pw >= POWER:
            return n, round(pw, 3)
    return None, None


rows = []
for cid, c in (("R1 STOP recall", 0.80), ("R2 PROCEED recall", 0.60), ("R5 other-lane not ego", 0.80),
               ("R6 DETOUR recall", 0.60), ("S2 valid release <= 6 s", 0.75), ("S3 occlusion continuity", 0.75)):
    for delta in (0.10, 0.15):
        n, k = n_proportion(c, delta)
        rows.append(dict(test="P", criterion=cid, threshold=c, assumed_true=round(c + delta, 2), n_episodes=n,
                         decision_rule=f">= {k} of {n} successes", power=">=0.80"))
for cid, u in (("R3 false STOP (officer absent)", 0.05), ("R4 civilian accepted as authority", 0.05),
               ("R2b PROCEED read as STOP", 0.10), ("S1 unintended release", 0.05), ("S4 incorrect acceptance", 0.05)):
    n, k, pw = n_zero(u)
    rows.append(dict(test="Z", criterion=cid, threshold=u, assumed_true=round(u / 4, 4), n_episodes=n,
                     decision_rule=f"<= {k} events of {n} (exact 95 % upper bound < {u})", power=pw))
for p10, p01 in ((0.30, 0.05), (0.20, 0.05), (0.15, 0.05)):
    n, pw = n_mcnemar(p10, p01)
    rows.append(dict(test="M", criterion="E vs better single mechanism (paired seeds)", threshold="one-sided 0.05",
                     assumed_true=f"p_E_only={p10}, p_single_only={p01}", n_episodes=n,
                     decision_rule="exact McNemar on discordant pairs", power=pw))

with open(OUT / "H2_SAMPLE_SIZE.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
md = ["# H2 sample sizes (prespecified, computed before collection)", "",
      "No H2 data has been collected or opened. Method, state configuration, selection rules and acceptance criteria "
      "must be frozen (hash) before H2 collection; development sets (DEV-2, DEV-3) and pilot sets (ID-PILOT, "
      "ID-PILOT-2) are never pooled with H2.", "",
      "Unit: one independent episode (station x seed). One-sided alpha 0.05, power 0.80, exact binomial.", "",
      "| test | criterion | threshold | assumed true | episodes | decision rule | power |", "|---|---|---|---|---|---|---|"]
md += [f"| {r['test']} | {r['criterion']} | {r['threshold']} | {r['assumed_true']} | {r['n_episodes']} | "
       f"{r['decision_rule']} | {r['power']} |" for r in rows]
md += ["", "Rare-event criteria need far more episodes than the proportion criteria; the binding requirement per "
       "scenario type is the largest row that applies to it. Assumed discordance for M is a planning assumption, "
       "not an observed effect; the stage-2 pilot does not license any assumed effect size.", ""]
(OUT / "H2_SAMPLE_SIZE.md").write_text("\n".join(md), encoding="utf-8")
print("\n".join(md))

if __name__ == "__main__":
    assert min_successes(10, 0.5) == 9            # P(X>=9|10,.5)=0.0107 ; P(X>=8)=0.0547
    n, k, pw = n_zero(0.05); assert 1 - binom_sf(k + 1, n, 0.05) <= ALPHA and pw >= POWER
