#!/bin/sh
# Stage-4 replication: fresh seeds, interleaved arms (see ANALYSIS_PLAN.md) -> $REP_OUT/<arm>
# REP_OUT defaults to c2_stage4/e4/rep_rerun so the shipped results in c2_stage4/e4/rep are never touched; the script
# refuses to start if REP_OUT exists (set RESUME=1 to continue an interrupted run in the same folder; already finished
# episodes are then kept, never rerun). Every arm call goes through handoff/run_checked.py, which records child
# crashes, timeouts and missing rows; the script exits 1 if any occurred, and then runs the completeness gate and the
# episode validator. Behaviour failures are never rerun. Infrastructure failures: replication/rerun_rep_failed.sh.
# The original replication was run into c2_stage4/e4/rep with the earlier version of this script
# (c2_stage4/postaudit/history/run_rep_v1_20261202.sh).
cd "$(dirname "$0")/../.."
P=${PY:?set PY to the runner python (see c2_stage4/handoff/env.example.sh)}
R=c2_stage4/handoff/run_checked.py
O=${REP_OUT:-c2_stage4/e4/rep_rerun}
if [ -e "$O" ] && [ "${RESUME:-0}" != 1 ]; then echo "output exists, refusing to mix results: $O"; exit 2; fi
FLAG=""; [ "${RESUME:-0}" = 1 ] && FLAG="--resume"
LOG=$O/RUN_STATUS.txt; mkdir -p $O; echo "start $(date)" >> $LOG
fail=0
arm() {
  case $1 in
    S3) "$P" $R $FLAG -- --systems $2 --scenarios $3 --conditions C --source observed --seeds $4 --out $O/S3 \
          --controller c2_stage3.framework.controller_s3:FrameworkControllerS3 --recognizer ${CFG3:-c2_stage3/configs}/RECOGNISER_V6_FROZEN.json ;;
    D4) "$P" $R $FLAG -- --systems $2 --scenarios $3 --conditions C --source observed --seeds $4 --out $O/D4 \
          --recognizer ${CFG4:-c2_stage4/configs}/RECOGNISER_V7_DEV_P4_FEASIBILITY.json ;;
    C4) "$P" $R $FLAG -- --systems $2 --scenarios $3 --conditions C --source observed --seeds $4 --out $O/C4 \
          --recognizer ${CFG4:-c2_stage4/configs}/RECOGNISER_V7_DEV_P4_STAGE3.json ;;
    N4) "$P" $R $FLAG -- --systems $2 --scenarios $3 --conditions C --source observed --seeds $4 --out $O/N4 \
          --recognizer ${CFG4:-c2_stage4/configs}/RECOGNISER_V7_DEV_P4_NONE.json ;;
  esac
  rc=$?; echo "DONE $1 $2 $3 $4 exit $rc" | tee -a $LOG; [ $rc = 0 ] || fail=1
}
for SEED in 301 302 303; do
  case $SEED in 301) ORD="S3 D4 N4 C4";; 302) ORD="D4 N4 C4 S3";; 303) ORD="N4 C4 S3 D4";; esac
  for S in pid neat vlm; do
    for SC in gs_stop gs_occlusion gs_stop_proceed gs_proceed; do
      for A in $ORD; do arm $A $S $SC $SEED; done
    done
  done
done
# Section 9: Reactive Control (C) vs Plan Patching (D) vs selector (E) on identical replayed observation streams
# (pilot-4 C4 streams, seed 201; directive state recomputed by the frozen Stage-3 manager from the replayed observations)
for S in pid neat vlm; do
  "$P" $R $FLAG -- --systems $S --scenarios gs_stop gs_stop_proceed gs_occlusion --conditions C D E --seeds 201 --source replay \
     --out $O/R9 --controller c2_stage3.framework.controller_s3:FrameworkControllerS3 \
     --recognizer '{"replay_root": "c2_stage4/e4/pilot4/C4", "replay_condition": "C", "pace_realtime": true}'
  rc=$?; echo "DONE R9 $S exit $rc" | tee -a $LOG; [ $rc = 0 ] || fail=1
done
"$P" c2_stage4/replication/check_complete.py --root $O || fail=1
"$P" c2_stage4/handoff/smoke_eval.py $O/S3 $O/C4 $O/D4 $O/N4 $O/R9 --design c2_stage4/handoff/designs/replication.json \
   --out $O/EPISODE_VALIDATION.csv --quiet || fail=1
echo "replication overall exit $fail" | tee -a $LOG
exit $fail
