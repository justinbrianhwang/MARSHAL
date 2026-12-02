#!/bin/sh
# Rerun of the two pilot-2 episodes that failed at the infrastructure level (scene mismatch at batch start;
# simulator time-out). Failed folders kept in e4/_failed_pilot2.
cd "$(dirname "$0")/../.."
P=/c/Users/sunju/miniconda3/envs/transfuser_ui/python.exe
R=c2_stage4/runner/run_s4.py
O=c2_stage4/e4/pilot2
$P $R --systems pid --scenarios gs_stop --conditions C --source observed --seeds 201 --out $O/C4 \
  --recognizer c2_stage4/configs/RECOGNISER_V7_DEV_PC2_STAGE3.json; echo "pid C4 gs_stop exit $?"
$P $R --systems vlm --scenarios gs_adjacent_visible --conditions C --source observed --seeds 201 --out $O/S3 \
  --controller c2_stage3.framework.controller_s3:FrameworkControllerS3 --recognizer c2_stage3/configs/RECOGNISER_V6_FROZEN.json
echo "vlm S3 gs_adjacent_visible exit $?"
