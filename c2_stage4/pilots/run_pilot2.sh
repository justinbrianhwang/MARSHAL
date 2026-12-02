#!/bin/sh
# Stage-4 pilot 2 (development, exploratory), dev seed 201:
#   PID  C4/D4 with PROCEED confirmation (proceed_confirm_k 2)  -> e4/pilot2/<arm>
#   NEAT, VLM  A / S3 / C4 / D4 (C4, D4 with proceed_confirm_k 2)
cd "$(dirname "$0")/../.."
P=/c/Users/sunju/miniconda3/envs/transfuser_ui/python.exe
R=c2_stage4/runner/run_s4.py
SC="gs_stop gs_proceed gs_stop_proceed gs_absent gs_adjacent_visible gs_other_approach gs_civilian gs_occlusion"
O=c2_stage4/e4/pilot2
v7() { $P $R --systems $1 --scenarios $SC --conditions C --source observed --seeds 201 --out $O/$2 \
         --recognizer c2_stage4/configs/RECOGNISER_V7_DEV_PC2_$3.json; echo "$1 $2 exit $?"; }
v7 pid C4 STAGE3
v7 pid D4 FEASIBILITY
for S in neat vlm; do
  $P $R --systems $S --scenarios $SC --conditions A --source privileged --seeds 201 --out $O/A; echo "$S A exit $?"
  $P $R --systems $S --scenarios $SC --conditions C --source observed --seeds 201 --out $O/S3 \
     --controller c2_stage3.framework.controller_s3:FrameworkControllerS3 --recognizer c2_stage3/configs/RECOGNISER_V6_FROZEN.json
  echo "$S S3 exit $?"
  v7 $S C4 STAGE3
  v7 $S D4 FEASIBILITY
done
