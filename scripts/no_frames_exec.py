"""Run a scenario script with both cameras attached and rendered but no PNG written (same patch as scenegen_run
--no-frames). python scripts/no_frames_exec.py <script.py> [args...]"""
import runpy
import sys

from marshal_bench.scenarios import _common as C


def _no_write(fn):
    def f(*a, **k):
        cam = fn(*a, **k)
        if cam is not None:
            cam.stop(); cam.listen(lambda img: None)
        return cam
    return f


C.attach_chase_camera, C.attach_ego_camera = _no_write(C.attach_chase_camera), _no_write(C.attach_ego_camera)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
