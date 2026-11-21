# What is MARSHAL?

## One-sentence definition

> **MARSHAL is a benchmark that provides a closed-loop evaluation framework for
> measuring the _authority-aware reliability_ of a driving agent — how correctly it
> recognizes, prioritizes, and acts on human or contextual traffic authority when
> that authority conflicts with the ordinary traffic signal.**

Both halves of that sentence are load-bearing, and paper readers distinguish them:

- **As a *benchmark*,** MARSHAL fixes a standard set of **24 scored
  authority-conflict scenarios** (plus `ambulance_yield`, implemented but not scored) and a privileged **oracle** that defines the
  correct action for each — so results are comparable across agents and over time.
- **As an *evaluation framework*,** MARSHAL provides the **harness** that runs any
  plugged-in agent through those scenarios and grades it from telemetry with the
  **MARSHAL Score**, our proposed region-based evaluation; the legacy Strict verdict is
  reported separately for comparison.

> **The quantity it measures — *authority-aware reliability*** — is *the degree to
> which an agent consistently **recognizes, verifies, prioritizes, and follows**
> legitimate traffic authority under conflicting traffic cues* (operationally, the
> distribution of ordinal MARSHAL Score grades across MARSHAL's scenarios, with coverage). See
> [problem_statement.md](problem_statement.md) for the full framing and why prior
> benchmarks leave it unmeasured.

## What MARSHAL is *not*

MARSHAL is **not a driving model, not a planner, and not an LLM.** It is the
benchmark + scoring harness *around* those systems:

- You **plug in** any driving agent as a *controller* (a privileged oracle, an
  end-to-end model, or a VLM decision policy).
- MARSHAL **generates the scene** (spawns the officer, the flagger, the ambulance,
  the hazard, and their gestures), **runs the episode** in CARLA, and **returns
  reliability metrics**.

MARSHAL does not decide how to drive; it decides *how well an agent obeyed the right
authority* — and reports that as a score.

## The pipeline (one figure)

```mermaid
flowchart LR
    A["Scenario definition<br/>24 scored scenarios, Town03<br/>(signal + authority + directive timing)"]
      --> B["CARLA closed-loop run<br/>spawn officer / flagger /<br/>hazard + gestures; 25 s at 20 Hz"]
    B --> C["Controller under test<br/>Track A: oracle · Track B: E2E · Track C: VLM<br/>(plug-in controller)"]
    C --> D["Recorded telemetry"]
    A --> R["Evaluation regions<br/>built from map + scenario only"]
    D --> J["Judge: swept ego footprint<br/>vs stored regions"]
    R --> J
    J --> F["MARSHAL Score<br/>H / C / Q / P per phase → G3–G0 or not graded"]
    D -. "reported separately" .-> S["Legacy Strict verdict<br/>(PASS / FAIL)"]
```

**Reading the pipeline:** the left half is *fixed by MARSHAL* (the same scenes and
correct answers for every agent); the middle is *your agent*; the right half is
*what MARSHAL computes*. Only the agent changes between runs — the scenes, the
scoring, and the oracle reference stay constant, which is what makes the numbers
comparable across agents.

## How a run works (6 steps)

1. **Scenario spec** — one of the 24 scored episodes fixes the traffic signal, the authority
   figure (or hazard), and the privileged *correct action* (the "E-tuple").
2. **Scene generation** — MARSHAL spawns the ego at a curated Town03 location and
   places the officer / flagger / ambulance / hazard, then triggers the gesture at a
   defined onset time.
3. **Agent control** — the agent under test receives its observation each tick
   (ground truth for the oracle; native sensors for Track-B; a front camera for
   Track-C) and emits vehicle control.
4. **Telemetry capture** — MARSHAL records the full ego trajectory (speed, position,
   junction entry, lateral offset, collisions) plus the gesture timing.
5. **Scoring** — the region evaluator builds the episode's evaluation regions (stop
   boundary, conflict zone, person disks, corridors, completion lines) from the map and
   the scenario only, then judges the swept ego footprint against them: requirements
   H / C / Q / P per phase give an ordinal grade G3–G0, or *not graded* when the car never
   reached 5 km/h (README, *Metrics & the MARSHAL Score*).
6. **Reporting** — grades are counted per model, never averaged, each count with its
   coverage. The legacy Strict verdict (PASS / FAIL) and the start.py scoreboard are
   reported separately, for comparison.

## Plug in your model

```bash
# reference controllers
python start.py --controller baseline    # officer-blind lower bound
python start.py --controller oracle      # privileged reference

# your own agent (one EpisodeController subclass)
python start.py --controller my_pkg:MyController --tag my_model
```

See [benchmarking_your_model.md](benchmarking_your_model.md) for the controller
contract.

## The three evaluation tracks

The **same scenario** is presented under three input/observation regimes so that
closed-loop driving and visual decision-making are scored on comparable scenes but
reported separately (full definitions in [tracks.md](tracks.md)):

- **Track A — Privileged oracle.** Reads ground truth; the reference for the correct
  behaviour, not an upper bound on the score. Not a deployable model.
- **Track B — Closed-loop driving agent.** Emits `VehicleControl` every tick on its
  native sensor rig; scored from telemetry.
- **Track C — VLM-based closed-loop controller.** A VLM picks STOP / GO / SLOW / HOLD
  from the dash-cam every 1.5 s and a fixed low-level controller drives the car;
  scored from telemetry like Track B (a driving result, not a visual decision-QA score).

## Current status (honest scope)

MARSHAL is an **early but working implementation**, not a finished, fully-validated
benchmark. What exists today: the closed-loop harness with 24 scored scenarios on stock
Town03, the officer/gesture engine, the proposed region-based MARSHAL Score, and a
protocol-v2 sweep of 672 episodes across 14 systems. **Known limitations we keep
visible:** region validity is partial (VALID 14 · INVALID 3 · UNVERIFIED 7 scenarios;
grades of INVALID and UNVERIFIED scenarios are not final); five runs per VLM-based
controller, three for InterFuser and one for every other driving stack, on a single
map; and re-grading from raw runs needs run folders that are not distributed (README,
*Reproduce*).

---

*See also:* [problem_statement.md](problem_statement.md) (what problem MARSHAL
solves and how it differs from prior benchmarks), [scenarios.md](scenarios.md) (the
24 scored scenarios and the unscored one), [design_principles.md](design_principles.md) (authority types and
scenario-selection principles).
