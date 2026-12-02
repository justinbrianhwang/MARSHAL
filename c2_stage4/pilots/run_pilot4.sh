#!/bin/sh
# Stage-4 pilot 4 (development, exploratory), dev seed 201: v7 + proceed_confirm_k 2 + REV4 set
# (F1 proceed_net_gate, F2c close_stop_none, F3 precaution_proceed_release, F5 candidate_handover) -> e4/pilot4/<arm>
cd "$(dirname "$0")/../.."
P=/c/Users/sunju/miniconda3/envs/transfuser_ui/python.exe
R=c2_stage4/runner/run_s4.py
SC="gs_stop gs_proceed gs_stop_proceed gs_absent gs_adjacent_visible gs_other_approach gs_civilian gs_occlusion"
O=c2_stage4/e4/pilot4
for S in pid neat vlm; do
  for A in "C4 STAGE3" "D4 FEASIBILITY"; do
    set -- $A
    $P $R --systems $S --scenarios $SC --conditions C --source observed --seeds 201 --out $O/$1 \
       --recognizer c2_stage4/configs/RECOGNISER_V7_DEV_P4_$2.json; echo "$S $1 exit $?"
  done
done
