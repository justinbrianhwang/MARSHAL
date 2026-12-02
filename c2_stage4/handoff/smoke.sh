#!/bin/sh
# Minimal driving check (smoke test, not a performance experiment): one system (PID), two scenarios
# (officer STOP: gs_stop; no officer: gs_absent), two arms:
#   A  = original driving system alone (condition A; receives no directive; control passed through)
#   D4 = frozen Stage-4 framework (observed source, condition C, feasibility policy)
# A discarded warm-up episode runs first (the first episode after a simulator start can fail the scenario's own
# setup check). Needs: CARLA 0.9.16 server on port 2000, env.local.sh (PY, POSE_PY, CARLA_ROOT), HF_API_KEY for D4.
# Output: c2_stage4/e4/handoff_smoke_<seed>/{_warmup,A,D4}/<episode>/, c2_stage4/handoff/out/SMOKE_<seed>.csv and
#         c2_stage4/handoff/out/SMOKE_<seed>_status.txt (exit code of every step).
# Exit code: 0 only if no step had an infrastructure failure (run_checked.py) and every check in smoke_eval.py
# passes for the complete 2 x 2 design. A behaviour failure (e.g. A drives through the STOP) does not fail the check.
set -u
cd "$(dirname "$0")/../.."
. c2_stage4/handoff/env.local.sh
SEED=${1:-905}
O=c2_stage4/e4/handoff_smoke_$SEED
RC=c2_stage4/handoff/run_checked.py
ST=c2_stage4/handoff/out/SMOKE_${SEED}_status.txt
[ -e "$O" ] && { echo "output exists, refusing to overwrite: $O"; exit 2; }
mkdir -p c2_stage4/handoff/out
: > "$ST"
fail=0
step() { name=$1; shift; "$@"; rc=$?; echo "$name exit $rc" | tee -a "$ST"; return $rc; }
step prepare_configs "$PY" c2_stage4/handoff/prepare_configs.py || exit 3
step warmup "$PY" $RC -- --systems pid --scenarios gs_absent --conditions A --source privileged --seeds 1 --out $O/_warmup \
  || echo "warm-up had an infrastructure failure (recorded; the warm-up episode is never evaluated)" | tee -a "$ST"
step A "$PY" $RC -- --systems pid --scenarios gs_stop gs_absent --conditions A --source privileged --seeds $SEED --out $O/A \
  || fail=1
step D4 "$PY" $RC -- --systems pid --scenarios gs_stop gs_absent --conditions C --source observed --seeds $SEED --out $O/D4 \
  --recognizer c2_stage4/handoff/local_configs/stage4/RECOGNISER_V7_DEV_P4_FEASIBILITY.json || fail=1
step smoke_eval "$PY" c2_stage4/handoff/smoke_eval.py $O/A $O/D4 --design c2_stage4/handoff/designs/smoke.json \
  --seeds $SEED --out c2_stage4/handoff/out/SMOKE_$SEED.csv || fail=1
echo "smoke overall: $([ $fail = 0 ] && echo PASS || echo FAIL)" | tee -a "$ST"
exit $fail
