# Copy to env.local.sh and edit. Sourced by the hand-off scripts (POSIX sh / Git Bash on Windows).
# Python of the runner environment (carla 0.9.16 wheel, torch, torchvision, PIL, numpy, scipy, shapely, cv2):
export PY=/c/Users/sunju/miniconda3/envs/transfuser_ui/python.exe
# Python of the pose sidecar environment (mediapipe 0.10.21):
export POSE_PY=C:/Users/sunju/miniconda3/envs/naruto/python.exe
# Python with openpyxl (workbook only):
export PY_XLSX=/c/Users/sunju/miniconda3/python
# CARLA 0.9.16 install (CarlaUE4.exe and PythonAPI/carla/agents):
export CARLA_ROOT="F:/coding/Autonomous Vehicle/MARSHAL/CARLA_0.9.16"
# Hosted recognition calls (Qwen2.5-VL-72B-Instruct through the Hugging Face router). Put your own token in the
# environment; never in a file inside this package:
#   export HF_API_KEY=...
