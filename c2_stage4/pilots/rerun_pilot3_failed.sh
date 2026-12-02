#!/bin/sh
# Rerun of the two pilot-3 cells that failed at infrastructure level (C4 PID gs_occlusion: process ended at 12.55 s
# with no error output; D4 PID gs_stop: scene mismatch at the start of the next batch). Failed folders kept in
# e4/_failed_pilot3.
cd "$(dirname "$0")/../.."
P=/c/Users/sunju/miniconda3/envs/transfuser_ui/python.exe
R=c2_stage4/runner/run_s4.py
O=c2_stage4/e4/pilot3
$P $R --systems pid --scenarios gs_occlusion --conditions C --source observed --seeds 201 --out $O/C4 \
  --recognizer c2_stage4/configs/RECOGNISER_V7_DEV_P3_STAGE3.json; echo "pid C4 gs_occlusion exit $?"
$P $R --systems pid --scenarios gs_stop --conditions C --source observed --seeds 201 --out $O/D4 \
  --recognizer c2_stage4/configs/RECOGNISER_V7_DEV_P3_FEASIBILITY.json; echo "pid D4 gs_stop exit $?"
