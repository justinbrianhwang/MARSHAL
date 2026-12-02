#!/bin/sh
# P1 section 12 pilot: does removing the precaution creep floor fix late rest without new false / over-conservative
# stops? PID; arms D4R (rgb_fix, floor 1.5 m/s as frozen) and D4R0 (rgb_fix, floor 0); fresh seeds 931, 932.
cd "$(dirname "$0")/../../.."
P=${PY:?set PY}
O=c2_stage4/e4/p1floor
PA=c2_stage4.postaudit.framework.controller_pa:FrameworkControllerPA
C=c2_stage4/postaudit/configs
fail=0; n=0
for SEED in 931 932; do
  for SC in gs_stop gs_occlusion gs_proceed gs_civilian gs_absent; do
    if [ $((n % 2)) = 0 ]; then ORD="D4R D4R0"; else ORD="D4R0 D4R"; fi; n=$((n + 1))
    for A in $ORD; do
      case $A in D4R) CFG=$C/RECOGNISER_V7_DEV_P4_FEASIBILITY_RGB.json;; D4R0) CFG=$C/RECOGNISER_V7_DEV_P4_FEASIBILITY_RGB_FLOOR0.json;; esac
      "$P" c2_stage4/handoff/run_checked.py -- --systems pid --scenarios $SC --conditions C --source observed --seeds $SEED \
        --out $O/$A --controller $PA --recognizer $CFG
      rc=$?; echo "DONE $A $SC $SEED exit $rc"; [ $rc = 0 ] || fail=1
    done
  done
done
"$P" c2_stage4/handoff/smoke_eval.py $O/D4R $O/D4R0 --design c2_stage4/handoff/designs/p1_floor.json \
   --out $O/EPISODE_VALIDATION.csv --quiet || fail=1
echo "p1floor overall exit $fail"; exit $fail
