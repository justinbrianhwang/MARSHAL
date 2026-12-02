#!/bin/sh
# P2 control replay: the 11 test streams on which the decision rules B1h:4,2,1, B2 and B5 reach different
# state-level outcomes (postaudit/p2/out/FINAL_TEST_EPISODES.csv), each replayed in the simulator through each rule
# with the identical recorded observation stream and the identical adapter (Stage-3 reactive adapter, condition C).
# Output c2_stage4/e4/p2replay/<rule tag>_<source arm>/s4_replay_<sys>_<scen>_C_s<seed>. Run from the original tree.
cd "$(dirname "$0")/../../.."
P=${PY:?set PY}
O=c2_stage4/e4/p2replay
PA=c2_stage4.postaudit.framework.controller_pa:FrameworkControllerPA
fail=0
STREAMS="C4:neat:gs_proceed:301 C4:neat:gs_proceed:303 C4:vlm:gs_proceed:302 D4:neat:gs_occlusion:302 D4:neat:gs_proceed:301 D4:neat:gs_proceed:302 D4:pid:gs_proceed:301 D4:pid:gs_proceed:302 D4:pid:gs_proceed:303 D4:vlm:gs_proceed:301 N4:pid:gs_stop_proceed:302"
n=0
for S in $STREAMS; do
  arm=$(echo $S | cut -d: -f1); sys=$(echo $S | cut -d: -f2); sc=$(echo $S | cut -d: -f3); sd=$(echo $S | cut -d: -f4)
  case $((n % 3)) in 0) ORD="B1h B2 B5";; 1) ORD="B2 B5 B1h";; *) ORD="B5 B1h B2";; esac
  n=$((n + 1))
  for tag in $ORD; do
    case $tag in B1h) rule="B1h:4,2,1";; *) rule=$tag;; esac
    "$P" c2_stage4/handoff/run_checked.py -- --systems $sys --scenarios $sc --conditions C --seeds $sd --source replay \
      --out $O/${tag}_$arm --controller $PA \
      --recognizer "{\"replay_root\": \"c2_stage4/e4/rep/$arm\", \"replay_condition\": \"C\", \"pace_realtime\": true, \"decision_rule\": \"$rule\"}"
    rc=$?; echo "DONE $tag $arm $sys $sc $sd exit $rc"; [ $rc = 0 ] || fail=1
  done
done
echo "p2replay overall exit $fail"; exit $fail
