"""State-only replay of recorded recognition streams through alternative directive-decision rules.

    $PY c2_stage4/postaudit/p2/decision_replay.py --check <episode dir> [...]     # harness fidelity
    (library: load_stream, VARIANTS, run_variant)

Input per episode (nothing else is read): c2_intervention/recognition_log.jsonl (the `obs` records with class, source
track, capture time tau and delivery tick rho; accepted `alias_apply` records; the manager parameters in `config`; the
F3/F5 switches in `config_v7`) and the tick times of c2_intervention/intervention_log.jsonl. Every rule receives the
identical observation stream, in the identical delivery order, at the identical ticks. The output is the directive
constraint per tick. Control and vehicle motion are NOT recomputed (the stream was recorded along the live trajectory).

Decision rules (identifiers used in all P2 tables):
  B0   immediate: the constraint is the class of the most recently delivered observation if it is STOP / SLOW /
       DETOUR_*, otherwise none (no memory, no source, no threshold).
  B1   simple persistence (the reference rule asked for): STOP (or SLOW / DETOUR) is accepted after k_on consecutive
       readings of that class (any source); it is held through missing, lost, occluded and any non-PROCEED reading;
       it is released after k_off consecutive PROCEED readings (any source). A STOP reading while SLOW / DETOUR is
       active escalates after k_on readings. k_on, k_off are chosen on development streams (decision_dev.py).
  B1h  B1 in which only STOP is held indefinitely: SLOW / DETOUR expire `timeout` s after their last supporting
       reading (B1h:k_on,k_off,timeout; parameters chosen on development streams).
  B2   the frozen Stage-3 directive manager (manager_v3): per-source support thresholds, candidate / active / holding
       modes, out-of-order filter, identity-aware aliasing, exit and retarget releases.
  B3   B2 + F3 (precaution-only SLOW released by a threshold-confirmed PROCEED of a non-member)
  B4   B2 + F5 (candidate handover with conservative shadow)
  B5   B2 + F3 + F5 (the Stage-4 C4 / D4 configuration)
Ablations of B5 (component switched off by a manager parameter, same stream): see decision_ablation.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

WS = Path(__file__).resolve().parents[3]
for p in (WS / "c2_stage4" / "framework", WS / "c2_stage3" / "framework", WS / "c2_stage2" / "framework",
          WS / "c2" / "framework", WS / "c2" / "adapters"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import manager_v3 as mv3  # noqa: E402
from manager_s4 import DirectiveStateManagerS4  # noqa: E402

DIRECTIVES = ("STOP", "SLOW", "DETOUR_LEFT", "DETOUR_RIGHT")
PRECAUTION_SRC = ("net_precaution", "vlm_precaution")


def load_stream(ep):
    ep = Path(ep)
    R = [json.loads(x) for x in open(ep / "c2_intervention" / "recognition_log.jsonl", encoding="utf-8") if x.strip()]
    cfg = next(r for r in R if r.get("kind") == "config")
    v7 = next((r for r in R if r.get("kind") == "config_v7"), {})
    mp = dict(cfg["manager_params"])
    mp["theta"] = tuple(tuple(x) for x in mp["theta"])
    params = mv3.Params(**mp)
    flags = dict(f3=str(v7.get("precaution_proceed_release")) == "True",
                 f5=str(v7.get("candidate_handover")) == "True")
    obs = sorted((r for r in R if r.get("kind") == "obs"), key=lambda r: (r["rho"], r["q"]))
    aliases = sorted((r for r in R if r.get("kind") == "alias_apply" and r.get("accepted")), key=lambda r: r["t"])
    ticks, logged, speeds = [], [], []
    for x in open(ep / "c2_intervention" / "intervention_log.jsonl", encoding="utf-8"):
        r = json.loads(x)
        if "t" in r:
            ticks.append(r["t"])
            logged.append((r.get("directive") or {}).get("constraint"))
            speeds.append(r.get("v") or 0.0)
    return dict(ep=ep, params=params, flags=flags, obs=obs, aliases=aliases, ticks=ticks, logged=logged,
                speeds=speeds)


class ManagerRule:
    """B2-B5 and ablations: a directive manager fed exactly as the live channel feeds it."""

    def __init__(self, params, f3, f5, s4=True):
        self.pre, self.real = set(), set()
        self.f3 = f3
        self.m = DirectiveStateManagerS4(params, self.pre, self.real, f3=f3, f5=f5) if s4 else \
            mv3.DirectiveStateManager(params)

    def alias(self, a):
        self.m.alias(a["old"], a["new"], a["confidence"])

    def step(self, t, arrivals, speed):
        for r in arrivals:                    # provenance sets as the channel fills them when the reading is fused
            if r["cls"] == "SLOW" and r.get("gesture_src") in PRECAUTION_SRC:
                self.pre.add(r["source"])
            elif self.f3 and r["cls"] in DIRECTIVES and r["source"] is not None \
                    and r.get("gesture_src") not in PRECAUTION_SRC:
                self.real.add(r["source"])
        obs = [mv3.Observation(r["q"], r["source"], r["cls"], r["tau"], max(t, r["tau"])) for r in arrivals]
        self.m.step(t, obs, speed)
        return self.m.constraint()


class ImmediateRule:
    """B0."""

    def __init__(self):
        self.c = None

    def alias(self, a):
        pass

    def step(self, t, arrivals, speed):
        if arrivals:
            cls = arrivals[-1]["cls"]
            self.c = cls if cls in DIRECTIVES else None
        return self.c


class PersistenceRule:
    """B1: hold through missing readings; release after k_off consecutive PROCEED readings."""

    def __init__(self, k_on=2, k_off=2, slow_timeout=None):
        self.k_on, self.k_off, self.slow_timeout = k_on, k_off, slow_timeout
        self.c, self.run_cls, self.run_n, self.proceed_n = None, None, 0, 0
        self.last_support = None

    def alias(self, a):
        pass

    def step(self, t, arrivals, speed):
        for r in arrivals:
            cls = r["cls"]
            if cls == "PROCEED":
                self.proceed_n += 1
                self.run_cls, self.run_n = None, 0
                if self.c is not None and self.proceed_n >= self.k_off:
                    self.c = None
                continue
            if cls in DIRECTIVES:
                self.proceed_n = 0
                self.run_n = self.run_n + 1 if cls == self.run_cls else 1
                self.run_cls = cls
                rank = {None: 0, "SLOW": 1, "DETOUR_LEFT": 2, "DETOUR_RIGHT": 2, "STOP": 3}
                if self.run_n >= self.k_on and rank[cls] >= rank[self.c]:
                    self.c = cls
                if cls == self.c:
                    self.last_support = t
            # any other reading (NONE_SEEN, NO_AUTHORITY, UNOBSERVED, LOST_*, RETARGET) changes nothing
        if (self.slow_timeout is not None and self.c not in (None, "STOP") and self.last_support is not None
                and t - self.last_support > self.slow_timeout):
            self.c = None                     # B1h: only STOP is held indefinitely; SLOW / DETOUR expire
        return self.c


def make(name, s):
    p, base = s["params"], name.split(":")[0]
    if base == "B0":
        return ImmediateRule()
    if base == "B1":
        k_on, k_off = (int(x) for x in name.split(":")[1].split(",")) if ":" in name else (2, 2)
        return PersistenceRule(k_on, k_off)
    if base == "B1h":                         # B1h:k_on,k_off,timeout  (STOP held; SLOW / DETOUR expire)
        k_on, k_off, to = name.split(":")[1].split(",")
        return PersistenceRule(int(k_on), int(k_off), float(to))
    if base == "B2":
        return ManagerRule(p, False, False, s4=False)
    if base == "B3":
        return ManagerRule(p, True, False)
    if base == "B4":
        return ManagerRule(p, False, True)
    if base == "B5":
        return ManagerRule(p, True, True)
    if base == "B5T":                         # B5 with every class threshold set to k (threshold-matched to B1)
        k = float(name.split(":")[1])
        return ManagerRule(replace(p, theta=tuple((c, k) for c, _ in p.theta)), True, True)
    if base == "LIVE":
        return ManagerRule(p, s["flags"]["f3"], s["flags"]["f5"])
    if base.startswith("ABL_"):
        return ablation(base[4:], s)
    raise ValueError(name)


def ablation(component, s):
    """B5 with one component of the manager switched off through its own parameter (same stream)."""
    p = s["params"]
    if component == "persistence":         # no holding: a STOP needs fresh support within H_r, released on silence
        p = replace(p, duration_release=False, T_lost=0.0)
    elif component == "identity":          # no per-source identity: aliasing and per-source order off
        p = replace(p, identity_aware=False, per_source_order=False)
    elif component == "exit_release":
        p = replace(p, exit_release=False)
    elif component == "retarget_release":  # no target association: RETARGET never releases
        p = replace(p, retarget_release=False)
    elif component == "threshold":         # single reading suffices
        p = replace(p, theta=tuple((c, 1.0) for c, _ in p.theta))
    elif component == "f3":
        return ManagerRule(p, False, True)
    elif component == "f5":
        return ManagerRule(p, True, False)
    else:
        raise ValueError(component)
    return ManagerRule(p, True, True)


def run_variant(name, s):
    rule = make(name, s)
    out, i, ia = [], 0, 0
    obs, al = s["obs"], s["aliases"]
    for t, v in zip(s["ticks"], s["speeds"]):
        while ia < len(al) and al[ia]["t"] <= t + 1e-9:
            rule.alias(al[ia])
            ia += 1
        arr = []
        while i < len(obs) and obs[i]["rho"] <= t + 1e-9:
            arr.append(obs[i])
            i += 1
        out.append(rule.step(round(t, 4), arr, float(v)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", nargs="+", required=True, help="episode dirs: LIVE rule must reproduce logged states")
    a = ap.parse_args()
    bad = 0
    for ep in a.check:
        s = load_stream(ep)
        out = run_variant("LIVE", s)
        diff = [(t, lo, o) for t, lo, o in zip(s["ticks"], s["logged"], out) if lo != o]
        bad += bool(diff)
        print(f"{'OK ' if not diff else 'DIFF'} {Path(ep).name} ticks={len(out)} mismatches={len(diff)} {diff[:3]}")
    print(f"{len(a.check) - bad}/{len(a.check)} episodes reproduced tick-for-tick")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
