#!/bin/sh
# Stage-4 pilot 1 (development, exploratory): PID x 8 scenarios x 5 arms, dev seed 201.
#   A   original model (privileged source, pass-through: directive not applied)
#   S3  Stage-3 reference: frozen v6 channel + Stage-3 controller, Reactive Control (condition C)
#   B4  v7 channel, Reactive Control, no precaution          (policy none)
#   C4  v7 channel, Reactive Control, Stage-3 CAUTION envelope (policy stage3)
#   D4  v7 channel, Reactive Control, feasibility precaution  (policy feasibility)
cd "$(dirname "$0")/../.."
P=/c/Users/sunju/miniconda3/envs/transfuser_ui/python.exe
R=c2_stage4/runner/run_s4.py
SC="gs_stop gs_proceed gs_stop_proceed gs_absent gs_adjacent_visible gs_other_approach gs_civilian gs_occlusion"
O=c2_stage4/e4/pilot1
SEED=${SEED:-201}
SYS=${SYS:-pid}
$P $R --systems $SYS --scenarios $SC --conditions A --source privileged --seeds $SEED --out $O/A
$P $R --systems $SYS --scenarios $SC --conditions C --source observed --seeds $SEED --out $O/S3 \
   --controller c2_stage3.framework.controller_s3:FrameworkControllerS3 --recognizer c2_stage3/configs/RECOGNISER_V6_FROZEN.json
for pol in NONE STAGE3 FEASIBILITY; do
  arm=$( [ $pol = NONE ] && echo B4 || ( [ $pol = STAGE3 ] && echo C4 || echo D4 ) )
  $P $R --systems $SYS --scenarios $SC --conditions C --source observed --seeds $SEED --out $O/$arm \
     --recognizer c2_stage4/configs/RECOGNISER_V7_DEV_$pol.json
done
