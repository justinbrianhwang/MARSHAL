#!/bin/sh
# P1 non-intervention run (P1_RUN_PLAN.md): gs_absent, pid/neat/vlm x seeds 911-913 x arms A, D4
set -u
cd "$(dirname "$0")/../.."
. c2_stage4/handoff/env.local.sh
"$PY" c2_stage4/handoff/prepare_configs.py > /dev/null || exit 3
O=c2_stage4/e4/p1_absent
R="c2_stage4/handoff/run_checked.py --"
fail=0
for SEED in 911 912 913; do
  for S in pid neat vlm; do
    "$PY" $R --systems $S --scenarios gs_absent --conditions A --source privileged --seeds $SEED --out $O/A
    rc=$?; echo "DONE A $S $SEED exit $rc"; [ $rc = 0 ] || fail=1
    "$PY" $R --systems $S --scenarios gs_absent --conditions C --source observed --seeds $SEED --out $O/D4 \
        --recognizer c2_stage4/handoff/local_configs/stage4/RECOGNISER_V7_DEV_P4_FEASIBILITY.json
    rc=$?; echo "DONE D4 $S $SEED exit $rc"; [ $rc = 0 ] || fail=1
  done
done
"$PY" c2_stage4/handoff/smoke_eval.py $O/A $O/D4 --design c2_stage4/handoff/designs/p1_absent.json     --out $O/EPISODE_VALIDATION.csv --quiet || fail=1
echo "p1_absent overall exit $fail"; exit $fail
