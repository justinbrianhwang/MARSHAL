#!/bin/sh
# Rerun every replication / Section-9 cell that failed at infrastructure level (c2_row exception, or no c2_row),
# with identical arguments, through handoff/run_checked.py. REP_OUT as in run_rep.sh. Failed folders are moved to
# ${REP_OUT}_failed/<arm>/ first and are never analysed. Behaviour failures are never rerun.
cd "$(dirname "$0")/../.."
P=${PY:?set PY to the runner python (see c2_stage4/handoff/env.example.sh)}
R="c2_stage4/handoff/run_checked.py --"
O=${REP_OUT:-c2_stage4/e4/rep_rerun}
F=${O}_failed
fail=0
for d in $O/S3/s4_* $O/C4/s4_* $O/D4/s4_* $O/N4/s4_* $O/R9/s4_*; do
  [ -d "$d" ] || continue
  "$P" -c "import json,sys; r=json.load(open(sys.argv[1]+'/c2_row.json')); sys.exit(0 if r.get('exception') is None and r.get('terminated_reason') else 1)" "$d" 2>/dev/null && continue
  arm=$(basename $(dirname $d)); name=$(basename $d)
  sys=$(echo $name | sed -E 's/^s4_[a-z]+_(pid|neat|vlm)_.*/\1/'); scen=$(echo $name | sed -E 's/^s4_[a-z]+_(pid|neat|vlm)_(gs_[a-z_]+)_([A-E])_s([0-9]+)$/\2/')
  cond=$(echo $name | sed -E 's/.*_([A-E])_s[0-9]+$/\1/'); seed=$(echo $name | sed -E 's/.*_s([0-9]+)$/\1/')
  mkdir -p $F/$arm; n=1; while [ -e $F/$arm/${name}_try$n ]; do n=$((n+1)); done; mv $d $F/$arm/${name}_try$n
  echo "RERUN $arm $sys $scen $cond $seed (failed copy: $F/$arm/${name}_try$n)"
  case $arm in
    S3) "$P" $R --systems $sys --scenarios $scen --conditions C --source observed --seeds $seed --out $O/S3 \
          --controller c2_stage3.framework.controller_s3:FrameworkControllerS3 --recognizer ${CFG3:-c2_stage3/configs}/RECOGNISER_V6_FROZEN.json ;;
    C4) "$P" $R --systems $sys --scenarios $scen --conditions C --source observed --seeds $seed --out $O/C4 \
          --recognizer ${CFG4:-c2_stage4/configs}/RECOGNISER_V7_DEV_P4_STAGE3.json ;;
    D4) "$P" $R --systems $sys --scenarios $scen --conditions C --source observed --seeds $seed --out $O/D4 \
          --recognizer ${CFG4:-c2_stage4/configs}/RECOGNISER_V7_DEV_P4_FEASIBILITY.json ;;
    N4) "$P" $R --systems $sys --scenarios $scen --conditions C --source observed --seeds $seed --out $O/N4 \
          --recognizer ${CFG4:-c2_stage4/configs}/RECOGNISER_V7_DEV_P4_NONE.json ;;
    R9) "$P" $R --systems $sys --scenarios $scen --conditions $cond --seeds $seed --source replay --out $O/R9 \
          --controller c2_stage3.framework.controller_s3:FrameworkControllerS3 \
          --recognizer '{"replay_root": "c2_stage4/e4/pilot4/C4", "replay_condition": "C", "pace_realtime": true}' ;;
  esac
  rc=$?; echo "DONE-RERUN $arm $sys $scen $cond $seed exit $rc"; [ $rc = 0 ] || fail=1
done
echo "rerun overall exit $fail"; exit $fail
