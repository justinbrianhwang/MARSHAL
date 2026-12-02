# C2 decision logic: what it is, and how it was isolated for testing

## 1. The question

A simple reference rule: **hold a STOP while observations are missing, and release it after k consecutive PROCEED readings.**

Two questions follow:
- In which situations does the implemented decision logic decide differently from this rule?
- Does that difference change driving behaviour?

## 2. The logic as implemented

Sources: `c2_stage3/framework/manager_v3.py` and `c2_stage4/framework/manager_s4.py`. The parameters are frozen, recorded in every episode's `config`:
- per-class support threshold θ = 2 readings;
- support horizon H = 6 s;
- candidate window W_c = 4.5 s;
- release horizon H_r = 4 s;
- T_lost = 3 s;
- alias confidence 0.8;
- retarget after 2 readings within 1 s.

**Input.** A stream of recognition readings. Each has a class (STOP, SLOW, DETOUR_*, PROCEED, NONE_SEEN, NO_AUTHORITY, UNOBSERVED, LOST_OCCLUDED, LOST_EXIT or RETARGET), a source track, a capture time τ and a delivery tick ρ. Accepted tracker aliases (old id → new id) are also part of the input.

| element | B2 (frozen Stage-3) | B5 (Stage-4 C4/D4) |
|---|---|---|
| Per-source support: a directive becomes CANDIDATE, then ACTIVE, once one source reaches θ readings within H | yes | yes |
| Modes IDLE → CANDIDATE → ACTIVE → HOLDING, with release confirmation | yes | yes |
| Identity: accepted aliases merge sources; out-of-order readings are filtered per source | yes | yes |
| Hold through missing / LOST_OCCLUDED readings | yes | yes |
| Release by a confirmed PROCEED, NONE_SEEN, track exit (LOST_EXIT, ego moved ≥ 2 m) or confirmed RETARGET | yes | yes |
| A second authority contradicting the active directive escalates (row A2) | yes | yes, except under F3 |
| **F3**: a precaution-only SLOW is released by a confirmed PROCEED of a non-member, unless any member has ever given a real directive | no | yes |
| **F5**: while the candidate's source is occluded, another source's SLOW / DETOUR at threshold activates; a conservative shadow manager runs in parallel and the more restrictive constraint governs | no | yes |

## 3. Testbed: state-only replay on identical input

`postaudit/p2/decision_replay.py` takes the recorded stream of a live episode (`recognition_log.jsonl`) and delivers every reading at its recorded tick, with aliases at their recorded times, to any rule. Each rule then gives the directive constraint per tick.

**Fidelity check.** The rule configured as in the live run (`LIVE`) must reproduce the logged constraint on every tick. It does, on **205 of 205** recorded streams: S3, C4, D4 and N4 replication, pilots 2–4, and P1 no-officer.

**Every rule sees the identical stream:**
- the same readings, in the same order, at the same ticks;
- the same confidences and track ids;
- the same initial state;
- the same evaluator.

Only the decision rule differs.

**Rules compared:**

| id | rule |
|---|---|
| B0 | immediate: the latest reading's class if it is a directive, else none |
| B1:k_on,k_off | simple persistence: accept after k_on consecutive readings of a class (any source); hold through everything except PROCEED; release after k_off consecutive PROCEEDs. Applies to SLOW / DETOUR as well |
| B1h:k_on,k_off,T | as B1, but only STOP is held indefinitely; SLOW / DETOUR expire T s after their last supporting reading |
| B2 | frozen Stage-3 manager |
| B3 / B4 / B5 | B2 + F3 / + F5 / + F3 + F5 |
| B5T:k | B5 with every class threshold θ = k (threshold-matched to B1) |
| ABL_* | B5 with one component switched off through its own parameter: persistence (`duration_release`, `T_lost`), identity (`identity_aware`, `per_source_order`), exit release, retarget release (addressee), threshold (θ = 1), F3, F5 |

**Choosing the simple rule's parameters.**
- B1 and B1h were tuned on the development streams (pilots 2–4) over k_on 1–10, k_off 1–6 and T ∈ {1, 2, 3, 4, 6} s, minimising episode errors with ticks as the tie-break. The winners are B1:4,2 and B1h:4,2,1.
- The grid's upper edge was extended once, because the first optimum lay on it.
- The pilots were also used to design F3 and F5, so the development set favours B3–B5.

**Scoring** (`postaudit/p2/decision_eval.py`): against the officer's displayed gesture and the stop-line position, per tick, as described in its docstring.

**What each test set contains:**
- The test streams are 117: the frozen replication C4, D4 and N4 streams (fresh seeds 301–303: 81 STOP-scenario and 27 gs_proceed) and the 9 P1 no-officer D4 streams.
- The development streams are 144, from 8 scenarios including civilian, adjacent-lane and other-approach officers.

## 4. Later stages

1. **Control replay in the simulator.** A disagreeing recorded stream is replayed through two rules with the identical adapter (`postaudit/framework/replay_rule_channel.py`), so that the behavioural consequence of a decision difference can be measured.
2. **Closed-loop runs:** P1, `postaudit/p1/`.

The results are in `C2_DECISION_BASELINES.md`.

**Limit of replay:** the stream is what the camera saw along the recorded trajectory. A rule that would have moved the vehicle differently is not credited with what it would then have seen.
