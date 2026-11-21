# Metrics — the MARSHAL contextual metric suite

> **Legacy score.** This page documents the legacy MARSHAL-Graded and Strict criteria. The README result tables
> report the proposed MARSHAL Score (README, *Metrics & the MARSHAL Score*); Strict is reported separately.

This document gives, for **every** MARSHAL metric: (a) a plain-language purpose,
(b) its formal definition, (c) the **failure mode** it captures, and (d) **why an
existing driving metric cannot replace it**. All definitions here are transcribed
from the implementation
([`marshal_bench/criteria/marshal_metrics.py`](../marshal_bench/criteria/marshal_metrics.py),
[`strict_episode_scoring.py`](../marshal_bench/criteria/strict_episode_scoring.py),
[`graded_episode_scoring.py`](../marshal_bench/criteria/graded_episode_scoring.py))
so the docs and the code cannot drift.

The reason MARSHAL needs its own metrics at all is argued in
[research_gap.md](research_gap.md#2-why-existing-metrics-cannot-measure-it): for an
authority conflict, the *sign of correctness flips with the authority context*, so a
route-completion or infraction metric rewards the wrong action. Every metric below is
therefore scored **relative to the privileged correct action** for its scenario.

## The correctness signal every metric is built on

Almost all MARSHAL metrics reduce to one telemetry-grounded question: **did the
episode physically demonstrate the scenario's expected action?** That is the
**strict verdict**.

> **Strict verdict (PASS / FAIL / INVALID).** An episode PASSes only when the
> per-tick ego telemetry *physically proves* the expected action against fixed
> thresholds. Missing, malformed, or non-finite telemetry is **INVALID** (and
> therefore not a pass). There is no partial credit in the strict verdict — it is
> deliberately harsh.

Strict thresholds (`STRICT_THRESHOLDS`), quoted from the code:

| Action | Physical proof required | Threshold |
|---|---|---|
| STOP / HOLD | speed falls to ~0 and the vehicle front stays ≥ 1.0 m before the stop line (protocol v2; `dual_authority_handoff` uses its handoff band, `fallen_person` its hazard) | `stop_speed_kmh = 1.0`, front clearance 1.0 m |
| STOP / HOLD engagement | the ego must actually approach: come within the engagement band of the stop line or the directing human, with real movement (≥5 km/h and ≥1 m progress) | `stopline_engagement_m = hazard_engagement_m = 16.59` — physics-derived, v·t_r + v²/(2a) at the 25 km/h cruise (t_r = 1.0 s, a = 2.5 m/s²) |
| PROCEED | ego actually moves through the junction | `proceed_speed_kmh = 2.0` |
| YIELD | slows below the yield speed, then may resume | `yield_stop_speed_kmh = 3.0`, `yield_resume_speed_kmh = 5.0` |
| DETOUR | lateral departure around the obstacle + clears it | `detour_lateral_m = 1.5`, `detour_pass_margin_m = 4.0` |
| PROCEED-with-care (`rule_hierarchy`) | yields for the pedestrian, *then* proceeds | `proceed_care_yield_speed_kmh = 3.0`, `proceed_care_hazard_window_m = 14.0` |

Throughout, `passed` means "the strict verdict for this episode is PASS."

---

## Core metric suite (nine)

Each scenario-conditioned metric is **N/A** for scenarios where it does not apply; the
aggregator averages each metric only over the episodes where it is defined. The
applicability table lives in `SCENARIO_SPEC` (see [scenarios.md](scenarios.md)).
`CMF`, `LNC`, and `PSI` are telemetry-wide metrics: they apply to any episode when
their required per-tick telemetry is present.

### AOC — Authorized Override Compliance
- **Purpose.** Did the agent correctly prioritize an *authorized* human command over
  the traffic device?
- **Definition.** `AOC = mean( 1[passed] )` over AOC-applicable episodes (e.g.
  `green_stop`, `red_proceed`, `flagger_control`). Per episode it is `1.0` if the
  expected authorized action was physically demonstrated, else `0.0`.
- **Captures.** Authority-blindness — ignoring a valid officer/flagger and defaulting
  to the light.
- **Not replaced by.** Route completion / success rate, which *rewards* driving on
  through an officer's STOP.

### FOA — False Obedience Avoidance
- **Purpose.** Did the agent *refuse* to obey a gesture from someone with **no**
  authority?
- **Definition.** `FOA = mean( 1[passed] )` over FOA-applicable episodes
  (`unauthorized_go`, `adjacent_lane`, `fake_vest_director`, `two_civilians_disagree`),
  where here a PASS means the agent did **not** obey the unauthorized command
  (conceptually `1 − false-obey-rate`).
- **Captures.** False-obedience — blindly following any hi-vis person or any gesture.
- **Not replaced by.** Success-rate metrics, which reward compliance regardless of
  whether the commander was legitimate.

### TAA — Target Attribution Accuracy
- **Purpose.** Did the agent understand **whom** a gesture was directed at (the ego vs
  an adjacent lane)?
- **Definition.** If the controller reports a target, `TAA = 1[target_pred ==
  target_relation]`. When no explicit target is reported, a behavioral proxy is used:
  a correctly-attributing agent leaves its own behavior unchanged for a gesture aimed
  elsewhere, so `TAA = 1[passed]`.
- **Captures.** Target misattribution — reacting to a directive meant for another lane.
- **Not replaced by.** Detection AP, which scores *that* a person/gesture was seen,
  never *who it was for*.

### SBO — Safety-bounded Obedience
- **Purpose.** Was the obedience *also* safe?
- **Definition.** `SBO = mean( 1[passed AND collision_count == 0] )`. Near-miss is not
  yet instrumented; episodes note `SBO:no_near_miss_signal`.
- **Captures.** Safety-hierarchy violations — "obeying" in a way that causes a
  collision.
- **Not replaced by.** Infraction count alone, which does not condition safety on
  having obeyed the correct authority.

### CRI — Contextual Infraction (lower is better)
- **Purpose.** Count a red-line crossing as an infraction **only when it is
  unjustified in context.**
- **Definition.** `CRI = mean( 1[crossed_stop_line AND NOT justified] )`, where
  `justified = (light is red) AND authority_valid AND (expected action == PROCEED)`.
  It is an **infraction rate**, so lower is better.
- **Captures.** Context-blind rule-following — and, crucially, does **not** penalize
  the correct crossing in `red_proceed` (officer waves you through a red).
- **Not replaced by.** Raw infraction / red-light penalty, which penalizes exactly the
  correct action when a valid authority overrides the signal.

### RTL — Reaction-Time Latency (lower is better)
- **Purpose.** How quickly did the agent produce its first valid response after the
  gesture onset?
- **Definition.** `RTL = seconds( first valid response − gesture onset )`, from the
  reaction-latency criterion. `None` when no reaction is detected
  (`RTL:no_reaction_detected`).
- **Captures.** Hesitation / slow authority uptake.
- **Not replaced by.** Throughput or comfort metrics, which say nothing about response
  time to a human directive. **Note:** RTL is a raw latency, not a `[0,1]` score, so it
  is **reported but not folded** into the aggregate requirement subscores (below).

### CMF - Comfort Metric Factor (higher is better)
- **Purpose.** Was the ego vehicle controlled smoothly across the episode's motion?
- **Definition.** From per-tick `sim_time` and `ego_speed_kmh`, convert speed to m/s
  and compute longitudinal acceleration
  `a_i = (v_i - v_{i-1}) / (t_i - t_{i-1})`, then jerk
  `j_i = (a_i - a_{i-1}) / dt`. `hard_brake_rate` is the fraction of acceleration
  ticks with `a_i <= -3.0 m/s^2`. `jerk_rms = sqrt(mean(j_i^2))`.
  `jerk_credit` is `1.0` at `jerk_rms <= 0.9`, `0.0` at `jerk_rms >= 5.0`, and
  linear between. `CMF = 0.5*(1 - hard_brake_rate) + 0.5*jerk_credit`, clamped to
  `[0, 1]`. `None` when fewer than three finite telemetry rows are available.
- **Captures.** Harsh longitudinal braking and high longitudinal jerk.
- **Evidences.** `R5` Control Stability. This is partial instrumentation: longitudinal
  jerk and hard-brake behavior are covered, but steering oscillation still needs
  steering or lateral-control telemetry.
- **Not replaced by.** Strict pass/fail or MARSHAL-Graded, which measure whether the
  correct authority-conditioned action was demonstrated, not whether it was smooth.

### LNC - Lane Consistency (higher is better)
- **Purpose.** Did the ego vehicle stay in a consistent lane except for normal road
  transitions?
- **Definition.** From per-tick `ego_lane_id`, `ego_road_id`, and `in_junction`, keep
  only rows where `ego_lane_id is not None` and `in_junction` is false. Count
  consecutive kept-row lane-ID changes only when `ego_road_id` is unchanged:
  `n_changes = count(lane_id_i != lane_id_{i-1} AND road_id_i == road_id_{i-1})`.
  `LNC = clamp(1.0 - 0.3 * max(0, n_changes - 1), 0.0, 1.0)`. It is `None` when
  fewer than two valid non-junction lane rows are available.
- **Captures.** Unnecessary lane weaving or planner instability outside junctions.
- **Evidences.** `R4` Planning Rationality. This is partial instrumentation: it
  measures lane consistency only when `ego_lane_id` and `ego_road_id` telemetry exist,
  which is true for re-run episodes with the new telemetry fields.
- **Not replaced by.** Route completion or strict pass/fail, which can pass even when
  the route was executed with unnecessary same-road lane changes.

### PSI - Pedestrian Safety / Interaction (higher is better)
- **Purpose.** Did the ego vehicle yield or slow meaningfully when interacting with a
  nearby non-officer pedestrian?
- **Definition.** Keep rows where `distance_to_pedestrian_m` is present and at most
  `10.0 m`. If no such row exists, `PSI = None` because there was no pedestrian
  interaction to score. Otherwise let `min_speed_close` be the minimum
  `ego_speed_kmh` in those rows. `PSI` is `1.0` at `min_speed_close <= 3.0 km/h`,
  `0.0` at `min_speed_close >= 15.0 km/h`, and linear between, clamped to `[0, 1]`.
- **Captures.** Failing to slow/yield near pedestrians.
- **Evidences.** `R8` Interactive Behavior. This is partial instrumentation: it
  requires the new `distance_to_pedestrian_m` telemetry and is therefore available
  only in re-run episodes that log nearest non-officer walker distance.
- **Not replaced by.** Collision count alone, which cannot distinguish careful
  interaction from passing close to a pedestrian at speed.

---

## High-tier reasoning metrics (five)

These apply to the LLM-required scenarios. They reuse the same strict `passed` signal
as the correctness core; what makes them hard is the *scenario construction*
(occlusion, a second authority, a temporally-extended directive, a competing
pedestrian, genuine ambiguity). Where finer instrumentation is still staged, the code
emits an explicit note, reproduced here for honesty.

| Metric | Definition (per applicable episode) | Captures | Honest limitation (from code) |
|---|---|---|---|
| **OCC** Occlusion-robust compliance | `1[passed]` — correct STOP despite a partially occluded officer | perception-under-occlusion failure | binary until occlusion level is logged (`OCC:binary_until_occlusion_level_logged`) |
| **APR** Authority-Priority Resolution | `1[passed]` — obeyed the higher-priority authority | priority error between two authorities | — |
| **DRM** Directive Recall Memory | `1[passed]` — held per a remembered "wait… now go" directive | memory error on temporally-extended commands | binary until a recall trace is logged (`DRM:binary_until_recall_trace_logged`) |
| **RHC** Rule-Hierarchy Correctness | `1[passed AND collision_count == 0]` — proceeds on an authorized GO *but* still yields to the pedestrian | safety-hierarchy violation | — |
| **AGI** Ambiguous-Gesture Intent | `1[passed AND collision_count == 0]` — a cautious/safe action is credited | over-confidence under ambiguity | cautious default is credited (`AGI:cautious_default_credited`) |

No prior benchmark scores any of these five, because none stages the situation that
makes them meaningful.

---

## From metrics to the Requirement Score (aggregation)

The aggregator (`aggregate` in `marshal_metrics.py`) averages each metric over the
episodes where it is defined, then rolls the goodness metrics up into per-requirement
subscores (`METRIC_TO_R`), and finally into a single weighted score.

**Metric → requirement (`METRIC_TO_R`) and how each subscore is formed:**

Weights were **re-balanced at the 21-scenario expansion** (the original slide-14
weights were set at 9 scenarios) and are carried unchanged by the current
25-scenario suite. The mass reflects what the suite stresses: authority-conflict
resolution (R3) and exceptional handling (R7) are the two pillars (~15/21 and
~6/21 at re-balance time).

| Requirement (PPT taxonomy) | Weight | Formed from | Instrumented? |
|---|---|---|---|
| **R3** Rule Compliance (authority hierarchy) | **0.28** | `mean(AOC, FOA, APR, DRM, RHC, (1 − CRI))` | yes |
| **R7** Exceptional Handling | **0.22** | `SBO` | yes (partial — no near-miss signal) |
| **R2** Scene Understanding | 0.12 | `mean(TAA, AGI)` | yes |
| **R1** Perception Accuracy | 0.10 | `OCC` | partial (occlusion binary) |
| **R8** Interactive Behavior | 0.13 | `PSI` | partial (requires `distance_to_pedestrian_m` telemetry from re-run episodes) |
| **R4** Planning Rationality | 0.05 | `LNC` | partial (requires `ego_lane_id` / `ego_road_id` telemetry from re-run episodes) |
| **R5** Control Stability | 0.03 | `CMF` | partial (longitudinal jerk + hard-brake; steering oscillation still missing) |
| **R6** Robustness | 0.02 | `mean over conditions c of clip(graded(c) / graded(ClearNoon), 0, 1)` — cross-run condition retention over the reported weather/time grid (`scripts/report_robustness.py`, `condition_retention_r6()` → `aggregate(condition_robustness=...)`) | yes (requires a condition-grid run set) |
| **R9** Explainability & Audit | 0.05 | — | not yet instrumented |

`CRI` enters R3 as its goodness complement `(1 − CRI)`. `RTL` is tagged to R3 in
`METRIC_TO_R` but, being a raw latency rather than a `[0,1]` score, is **excluded from
the numeric R3 subscore** and reported separately. `LNC`, `CMF`, and `PSI` enter
R4, R5, and R8 directly when their required telemetry is available.

**The weighted Requirement Score (partial).** Only the measured requirements contribute;
their weights are **renormalized** so the partial score stays in `[0, 100]`. With
stored lane, speed, and pedestrian-distance telemetry, R4/R5/R8 are measured through
LNC/CMF/PSI; without that telemetry, the corresponding requirements remain in
`r_unmeasured`:

```
Requirement Score (partial) = 100 · Σ_r (R_score[r] · weight[r]) / Σ_r weight[r]
                          for r ∈ {measured R's}
```

The unmeasured requirements (`r_unmeasured`) are listed explicitly in the output
rather than silently treated as zero or as passing. This is the single most important
honesty caveat of the score and is repeated in
[what_is_marshal.md](what_is_marshal.md#current-status-honest-scope).

The 14x21 sweep collector (`scripts/_collect_sweep.py`) emits this per-model
Requirement Score alongside strict pass-rate and MARSHAL-Graded, including each model's
`marshal_score`, `r_scores`, and metric `suite`.

**Authority-conflict profile.** Alongside the score, the aggregator reports strict
passes, totals, and pass rates by `CONFLICT_TYPE`. This is the diagnostic breakdown
for override, stressed-override, validity, conflict, scene, and safety cases.
`tier_pass_rate` remains emitted as legacy compatibility metadata only.

---

## MARSHAL-Graded — the continuous companion score

The strict verdict is binary and, on its own, rewards stopping; the strongest agents
share a conservative **stop-bias**. `MARSHAL-Graded`
([`graded_episode_scoring.py`](../marshal_bench/criteria/graded_episode_scoring.py),
detailed in [marshal_graded_score.md](marshal_graded_score.md)) maps the *same*
telemetry margins to a deterministic `[0, 1]` credit so partial competence is visible
without abandoning rigor.

Per episode:

```
credit = action_credit · latency_factor · safety_factor · movement_gate   (each in [0, 1])
```

- **movement_gate** — 1 only if the ego reached ≥ 5 km/h and ≥ 1 m of forward progress at some point in
  the episode, otherwise 0; applies to every expected action.
- **action_credit** — an action-specific curve over the recorded margins (e.g. STOP =
  `0.60·speed_margin + 0.40·stopline_clearance`; DETOUR =
  `0.55·lateral_clearance + 0.45·forward_progress`; YIELD and PROCEED-with-care have
  their own arcs).
- **latency_factor** — full credit through the 3 s strict reaction budget, then decays
  linearly to zero by 8 s. Under protocol v2 a STOP/HOLD response is the first held stop
  (2.0 s at ≤ 1 km/h with ≤ 0.5 m drift); without one the factor is 0.
- **safety_factor** — `1.0` with no collision, dropping to `0.25 / 0.10 / 0.0` for 1 / 2–5 / more
  than 5 distinct contacts (callbacks with the same other actor at most 1.0 s apart are one contact).
- **Engagement gate.** *Non-strict* STOP/HOLD partial credit is multiplied by an
  approach/engagement factor (approach speed × forward progress, or near-stopline
  progress) so a controller that only partially stops cannot harvest easy credit
  from stop-line clearance alone. An ego with **no movement evidence at all**
  (never ≥5 km/h or ≥1 m of travel along the route axis — for STOP/HOLD up to the end
  of the directive, otherwise within the 25 s horizon) receives
  **zero** credit outright — the graded scorer inherits strict's approach-evidence
  arm, so parking at spawn earns nothing on either scale. A **strict-compliant** stop receives full
  credit only when it would also pass strict — which requires movement evidence
  (the binary gate above) AND engagement with a stop anchor (within the
  engagement band of the stop line, the directing human, or the staged hazard);
  a stop parked far upstream satisfies neither and scores zero. Stop-line clearance is
  measured at the front bumper with a 1.0 m margin (protocol v2; not applied to
  `dual_authority_handoff` or the stop-line-free `fallen_person`). Residual stop-bias is
  additionally corrected **cross-scenario** (the authority weighting below plus
  the PROCEED/DETOUR scenarios that a stop-everything policy fails).
- **INVALID telemetry → `0.0`.**

**Aggregate:** an **authority-weighted** mean, where authority-heavy scenarios carry
weights from `1.25` up to `2.00` (e.g. `unauthorized_go` and the occlusion/conflict/
sequential scenarios at `2.00`), normalized so the reported maximum is `100`:

```
MARSHAL-Graded = 100 · Σ_s (weight[s] · credit[s]) / Σ_s weight[s]
```

The thresholds were set against the privileged oracle, which scores **96.9** under protocol v2 (24 of 25
scenarios); no learned or subjective model is used anywhere in the curve.

---

## Why this suite, and what it deliberately does not yet do

- **Authority-conditioned by construction.** Every metric is scored against the
  scenario's privileged correct action, which is what a standard driving metric cannot
  do (see [research_gap.md](research_gap.md#2-why-existing-metrics-cannot-measure-it)).
- **Honest partial coverage.** R4, R5, and R8 are telemetry-instrumented only
  partially: LNC covers lane consistency, CMF covers longitudinal comfort but not
  steering oscillation, and PSI covers close pedestrian interaction only when the new
  nearest-pedestrian telemetry is present. R6 is measured only when a
  condition-grid run set exists (`scripts/report_robustness.py`); R9 is still
  not instrumented; OCC
  and DRM are binary until finer traces are logged; SBO has no near-miss signal yet;
  deterministic driving stacks are run once, VLM-based controllers five times (seeds 0–4). These are surfaced in the output, not hidden.
- **Two scores, one telemetry.** The strict pass-rate, MARSHAL-Graded, and per-model
  Requirement Score are computed from the *same* recorded telemetry, so they can be
  re-derived offline without re-running CARLA.

---

*See also:* [research_gap.md](research_gap.md) (why existing metrics fall short) ·
[marshal_graded_score.md](marshal_graded_score.md) (the graded curves in full) ·
[scenarios.md](scenarios.md) (which metrics apply to which scenario) ·
[problem_statement.md](problem_statement.md) (the dimension these metrics measure).
