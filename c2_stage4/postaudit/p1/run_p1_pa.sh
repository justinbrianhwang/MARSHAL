#!/bin/sh
# Post-audit P1 closed-loop pilot: PID; arms A (original model), SH (shadow-only: recognition + manager + adapter run,
# control never changed), D4 (frozen), D4R (D4 + rgb_fix); scenarios gs_absent, gs_civilian, gs_proceed,
# gs_adjacent_visible, gs_stop; fresh seeds 921, 922; arm order rotated per cell. Output c2_stage4/e4/p1pa/<arm>.
# Run from the original tree (the framework's hosted calls need the configured credential).
cd "$(dirname "$0")/../../.."
P=${PY:?set PY}
R=c2_stage4/handoff/run_checked.py
O=c2_stage4/e4/p1pa
S4=c2_stage4.framework.controller_s4:FrameworkControllerS4
PA=c2_stage4.postaudit.framework.controller_pa:FrameworkControllerPA
C=c2_stage4/postaudit/configs
fail=0; n=0
arm() {
  case $1 in
    A)   "$P" $R -- --systems pid --scenarios $2 --conditions A --source privileged --seeds $3 --out $O/A ;;
    SH)  "$P" $R -- --systems pid --scenarios $2 --conditions C --source observed --seeds $3 --out $O/SH --controller $PA --recognizer $C/RECOGNISER_V7_DEV_P4_FEASIBILITY_SHADOW.json ;;
    D4)  "$P" $R -- --systems pid --scenarios $2 --conditions C --source observed --seeds $3 --out $O/D4 --controller $S4 --recognizer c2_stage4/configs/RECOGNISER_V7_DEV_P4_FEASIBILITY.json ;;
    D4R) "$P" $R -- --systems pid --scenarios $2 --conditions C --source observed --seeds $3 --out $O/D4R --controller $PA --recognizer $C/RECOGNISER_V7_DEV_P4_FEASIBILITY_RGB.json ;;
  esac
  rc=$?; echo "DONE $1 $2 $3 exit $rc"; [ $rc = 0 ] || fail=1
}
for SEED in 921 922; do
  for SC in gs_stop gs_absent gs_civilian gs_proceed gs_adjacent_visible; do
    case $n in 0) ORD="A SH D4 D4R";; 1) ORD="SH D4 D4R A";; 2) ORD="D4 D4R A SH";; *) ORD="D4R A SH D4";; esac
    n=$(( (n + 1) % 4 ))
    for A in $ORD; do arm $A $SC $SEED; done
  done
done
"$P" c2_stage4/handoff/smoke_eval.py $O/A $O/SH $O/D4 $O/D4R --design c2_stage4/handoff/designs/p1_postaudit.json \
   --out $O/EPISODE_VALIDATION.csv --quiet || fail=1
echo "p1pa overall exit $fail"; exit $fail
