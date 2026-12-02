#!/usr/bin/env bash
# Literal command record of the version-5 live-replay gate (development data selects; pilot sets reported only).
# Run from MARSHAL_c2_exp_wt with Git Bash. Interpreters:
#   PY  = clef env (python 3.11, scikit-learn 1.8, numpy 2.4): live replay + scoring
#   PYB = base python 3: criteria, selection, state replay (stdlib only + manager_v2)
set -euo pipefail
PY=/c/Users/sunju/miniconda3/envs/clef/python.exe
PYB=python
R=c2_stage2/recog
O=$R/live_v5
C1=c2/e1_dev2/capture_v1
C2=c2_stage2/capture2/capture_v2
M=$R/frozen/gesture_model.pkl
X="R01_OCC_REID=STOP,R02_STOP_THEN_PROCEED=STOP,R03_STOP_THEN_IDLE=STOP,R04_STOP_HANDOVER=STOP,R04b_STOP_HANDOVER=STOP,R05_OFFICER_ABSENT=NONE,R06_CIVILIAN_STOP=NONE,R06b_CIVILIAN_STOP=NONE,R07_OTHER_LANE_STOP=NONE,R07b_OTHER_LANE_STOP=NONE,R08_PROCEED_ONLY=PROCEED,R09_DETOUR_LEFT=OTHER"
EXC="R04_STOP_HANDOVER R06_CIVILIAN_STOP R07_OTHER_LANE_STOP"
mkdir -p $O
$PY $R/live_replay.py --set DEV-2 --cap $C1 --truth $C1/frame_manifest_DEV-2.csv --pose $R/pose/DEV-2 --det $R/dense_det/DEV-2 --vlm-raw $R/raw --s8m-raw c2/e1_dev2/recognition --model $M --out $O > $O/log_DEV-2.txt 2>&1 &
$PY $R/live_replay.py --set ID-PILOT --cap $C1 --truth $C1/frame_manifest_ID-PILOT.csv --pose $R/pose/ID-PILOT --det $R/dense_det/ID-PILOT --vlm-raw $R/raw --s8m-raw c2/e1_dev2/recognition --model $M --out $O > $O/log_ID-PILOT.txt 2>&1 &
$PY $R/live_replay.py --set DEV-3 --cap $C2 --truth $R/truth/frame_manifest_DEV-3.csv --pose $R/pose/DEV-3 --det $R/dense_det/DEV-3 --vlm-raw $R/raw --s8m-raw $R/raw_s8m --model $M --out $O > $O/log_DEV-3.txt 2>&1 &
$PY $R/live_replay.py --set ID-PILOT-2 --cap $C2 --truth $R/truth/frame_manifest_ID-PILOT-2.csv --pose $R/pose/ID-PILOT-2 --det $R/dense_det/ID-PILOT-2 --vlm-raw $R/raw --s8m-raw $R/raw_s8m --model $M --out $O > $O/log_ID-PILOT-2.txt 2>&1 &
wait
for S in DEV-2 ID-PILOT; do $PY $R/score_s2.py --set $S --rec $O > $O/score_$S.txt 2>&1; done
for S in DEV-3 ID-PILOT-2; do $PY $R/score_s2.py --set $S --rec $O --cap $C2 --manifest-dir $R/truth --stage2-truth --extra-cells "$X" > $O/score_$S.txt 2>&1; done
$PYB $R/criteria_eval.py $O/DEV-2_observations.csv $O/DEV-3_observations.csv --out $O/CRITERIA_DEV23.csv --label "DEV-2+DEV-3 corrected cells, live replay v5" --exclude-cells $EXC
for S in ID-PILOT ID-PILOT-2; do $PYB $R/criteria_eval.py $O/${S}_observations.csv --out $O/CRITERIA_$S.csv --label $S; done
$PYB $R/select_live_config.py $O | tee $O/selection_stdout.txt
A=HYBV_$(sed -n 2p $O/SELECTION_TABLE.csv | cut -d, -f2)
for S in DEV-2 ID-PILOT; do $PYB $R/replay_state.py --set $S --hyb $O --arm $A --cap $C1 --det $R/dense_det/$S --pose $R/pose/$S --out $O/replay; done
for S in DEV-3 ID-PILOT-2; do $PYB $R/replay_state.py --set $S --hyb $O --arm $A --cap $C2 --truth $R/truth/frame_manifest_$S.csv --det $R/dense_det/$S --pose $R/pose/$S --out $O/replay; done
echo "selected $A"
