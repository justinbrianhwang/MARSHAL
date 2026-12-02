# Dev model freeze (Stage 4, development)

Frozen model: `models/gesture_net_dev.pt`, SHA-256 6584f2f6fb92b3e5af45b0c8bf129768624df66c4327a124ae7e5a1285215aa3.

Candidate `models/gesture_net_dev2.pt` (retrained on runtime-view crops, fixed 8 epochs) is rejected on the
validation split. With the runtime-view evaluation, at p >= 0.95, validation recall (dev / dev2):

| px band | STOP | PROCEED |
|---|---|---|
| 30-49 | 0.748 / 0.496 | 0.477 / 0.250 |
| 50-79 | 0.877 / 0.670 | 0.731 / 0.808 |
| 80-99 | 0.785 / 0.597 | 0.405 / 0.093 |
| >=100 | 0.859 / 0.637 | 0.871 / 0.768 |

The same dev model scored on the runtime-view crops and on the earlier crops gives materially similar test recall per
band (maximum absolute common-row delta 0.019; 50-79 px STOP unchanged), so the runtime view does not explain the dev2
drop. The dev2 run peaked at validation gesture accuracy 0.846 (epoch 4) and was saved at the fixed final epoch (0.742):
training keeps no intermediate checkpoint, so this rejects the saved dev2 endpoint, not runtime-crop training as such.
Choosing dev over dev2 on validation is model selection; validation numbers are not an unbiased estimate afterwards.
Runtime-view predictions of the frozen model: `_RT_PRED_devmodel.csv`.

Thresholds (validation only, `role_face_threshold.py` -> `ROLE_FACE_THRESHOLD.csv`): th_gesture 0.95 (declared
fallback, `THRESHOLD_CHOICE.csv`), th_auth 0.50, th_face 0.55 (rule met: validation AUTH precision 0.981, FACING
1.000, TURNED 0.964; the facing search starts at 0.55 so that (0.45, 0.55) stays an uncertain-orientation band that
leads to precaution).

Limitation measured at < 80 px (validation): 15 / 67 non-authority detections have p_AUTH >= 0.5 (13 / 67 at 0.9);
role is not separable by threshold at range. All 15 are consecutive gs_civilian rows read as STOP with p_STOP >= 0.95.
Consequence in the channel: a far STOP is emitted only with a hosted-call role majority True; with the role head alone
the reading gives precautionary SLOW (`far_stop_authority_unconfirmed`).
