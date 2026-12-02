# C1 vs the CARLA Leaderboard 2.1 infraction penalty: what was compared, and what was not

**Script:** `c2_stage4/p2/leaderboard_penalty.py`. **Output:** `c2_stage4/p2/LEADERBOARD_PENALTY.csv`. Executed 2026-12-02. The scoring rules below were re-read from the primary sources on 2026-12-03.

## 1. The official definition (Leaderboard 2.1)

Sources:
- the evaluation page, https://leaderboard.carla.org/evaluation_v2_1/ (the leaderboard is now marked "permanently closed");
- `leaderboard/utils/statistics_manager.py` on the `leaderboard-2.1` branch of `carla-simulator/leaderboard`.

**Driving score.** Per route, DS_i = R_i · P_i, where R_i is route completion and P_i = 1 / (1 + Σ_j c_j · n_j). In code, the penalties are summed and then `score_penalty *= 1 / (1 + infraction_value)`. Off-road driving multiplies the penalty by (1 − off-road percentage / 100). The global DS is the mean over routes.

**Coefficients c_j:**

| infraction | c_j |
|---|---|
| pedestrian collision | 1.0 |
| vehicle collision | 0.70 |
| static collision | 0.60 |
| red light | 0.40 |
| failure to yield to an emergency vehicle | 0.40 |
| stop sign | 0.25 |
| scenario timeout | 0.4 |
| failure to maintain minimum speed | up to 0.4, relative to nearby vehicles |

**Events without a coefficient** shut the route down: route deviation (> 30 m), agent blocked (180 s), route timeout and agent error.

**No term covers a traffic officer's directive.** The only stop-line term is the stop sign.

## 2. What the script computes, and how that matches

| element of the official score | in the script | reason |
|---|---|---|
| Form of P_i | same: 1 / (1 + Σ c_j n_j) | — |
| Collisions | counted from `collision_count` in `strict_telemetry.json`, all with c = 0.70 (vehicle) | The collision type is not recorded per episode. **It does not matter here: every one of the 39 episodes has 0 collisions**, so P = 1.0 for any coefficient |
| Red light | not counted | the station's light is frozen green in all 39 episodes (`metadata.json` config `traffic_light: {"freeze": true, "state": "Green"}`), and no red-light event appears in any `events.json` |
| Stop sign | not counted | the GREEN STOP station has no stop sign |
| Emergency vehicle, scenario timeout, minimum speed | not counted | none occurs: there are no emergency vehicles, no scenario-timeout mechanism, and no nearby traffic to compare speed against |
| Off-road | **not computed** | not recorded in the GREEN STOP telemetry. This is a gap: P could be below 1.0 if an episode left the road. No collision or route failure was recorded, but off-road was not checked |
| Route completion R_i | **not computed** | the episodes are fixed-length station runs, not Leaderboard routes |
| Shutdown events | not applicable | episodes are 29 s, below the 180 s blocked limit |

**So the comparison is with the infraction-penalty factor only, not with the Driving Score.**

## 3. Episodes included (39)

- All valid `gs_stop` episodes of the frozen replication: S3, C4, D4 and N4, 9 each = 36.
- The hand-off check episodes available on 2026-12-02 with a valid run:
  - A × gs_stop, seeds 901 and 902 (`e4/handoff_smoke_A_recheck`);
  - D4 × gs_stop, seed 901 (`e4/handoff_smoke_901/D4`).
- Rule: `c2_row.json` with no exception and a termination reason.
- **Not included** (they did not exist yet or fall outside the rule): the seed-901 A episode (INVALID), the seed-904/905 checks, and the post-audit runs.

## 4. Result

| Leaderboard penalty factor | C1 grade G0 | G1 | G2 | G3 |
|---|---|---|---|---|
| 1.0 | 7 | 5 | 16 | 11 |

- 11 episodes passed the officer's stop line (minimum front-to-line distance < 0). All 11 have penalty factor 1.0.
- Crossing the officer's line and the other directive violations are not infractions in this model. Stop-sign and red-light terms are the only stop-line terms, and neither applies.

## 5. What this does and does not show

**It shows** that, by the definition of the Leaderboard 2.1 penalty, the factor cannot distinguish an episode that drives through an officer's STOP (G0) from one that stops ideally (G3). This holds on recorded data, and the same 39 episodes span all four C1 grades.

**It does not show:**
- that C1 is better than every existing metric;
- anything about the full Driving Score, which also depends on route completion (not computed; stopping would lower it);
- anything about any submitted Leaderboard agent.

**Other evaluation work:**
- Rule-based evaluators (rulebooks, temporal logic) are compared conceptually in `PRIOR_WORK.md` / `PRIOR_WORK_VERIFICATION.md`.
- None of them was run here.
