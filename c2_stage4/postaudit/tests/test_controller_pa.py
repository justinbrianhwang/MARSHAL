"""Offline tests for the post-audit controller switches (no simulator, no model).

    $PY c2_stage4/postaudit/tests/test_controller_pa.py

rgb: the frozen worker's channel reversal (asserted to be present verbatim in recognition_channel_v7.py) applied to
     the pre-reversed frame gives the camera RGB; applied to the raw frame it gives BGR (the defect).
shadow: the real Stage-3 and feasibility adapters, wrapped, return the model control unchanged on STOP / SLOW /
     precaution ticks while logging the braking they would have applied.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

WS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WS))
sys.path.insert(0, str(WS / "c2_stage3" / "framework"))
sys.path.insert(0, str(WS / "c2_stage4" / "framework"))
sys.path.insert(0, str(WS / "c2" / "adapters"))
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("controller_pa_mod", WS / "c2_stage4/postaudit/framework/controller_pa.py")
# import only the two helpers without pulling the simulator-side controller chain
src = (WS / "c2_stage4/postaudit/framework/controller_pa.py").read_text(encoding="utf-8")
helpers = src.split("class FrameworkControllerPA")[0].replace(
    "from c2_stage4.framework.controller_s4 import FrameworkControllerS4", "")
ns = {}
exec(compile(helpers, "controller_pa_helpers", "exec"), ns)
to_worker_layout, ShadowAdapter = ns["to_worker_layout"], ns["ShadowAdapter"]

WORKER_EXPR = "arr[:, :, :3][:, :, ::-1]"


def worker(arr):                      # the frozen expression, applied exactly as in _vision_loop
    return arr[:, :, :3][:, :, ::-1]


def test_rgb():
    v7 = (WS / "c2_stage4/framework/recognition_channel_v7.py").read_text(encoding="utf-8")
    assert f"Image.fromarray({WORKER_EXPR})" in v7, "frozen worker conversion changed"
    bgra = np.zeros((2, 2, 4), np.uint8)
    bgra[..., 0], bgra[..., 1], bgra[..., 2], bgra[..., 3] = 10, 20, 30, 255     # B, G, R, A as the simulator sends
    rgb = bgra[:, :, :3][:, :, ::-1].copy()                                     # camera callback (_common.py)
    assert rgb[0, 0].tolist() == [30, 20, 10]
    assert worker(rgb)[0, 0].tolist() == [10, 20, 30], "frozen path: worker sees BGR"
    fixed = worker(to_worker_layout(rgb))
    assert fixed[0, 0].tolist() == [30, 20, 10] and np.array_equal(fixed, rgb), "fixed path: worker sees RGB"
    assert to_worker_layout(None) is None
    return "rgb: frozen path BGR [10,20,30]; fixed path RGB [30,20,10]"


def ctrl(t, b, s):
    return SimpleNamespace(throttle=t, brake=b, steer=s)


def copy(c):
    return SimpleNamespace(throttle=float(c.throttle), brake=float(c.brake), steer=float(c.steer))


def test_shadow():
    from caution import CautionReactiveAdapter
    from caution_v2 import FeasibilityCautionAdapter
    n_would = 0
    for cls in (CautionReactiveAdapter, FeasibilityCautionAdapter):
        sh = ShadowAdapter(cls())
        sh.caution = True                        # forwarded to the wrapped adapter
        if hasattr(sh, "range_m"):
            sh.range_m = 20.0
        assert getattr(sh._inner, "caution") is True
        t = 0.0
        for constraint, v, d in [(None, 8.0, 40.0), ("SLOW", 8.0, 30.0), ("SLOW", 6.0, 15.0), ("STOP", 6.0, 10.0),
                                 ("STOP", 4.0, 6.0), ("STOP", 1.0, 2.0), (None, 0.5, 1.5)]:
            t += 0.05
            m = ctrl(0.6, 0.0, 0.0123)
            out, rec = sh.apply(m, constraint, v, d, t, copy)
            assert (out.throttle, out.brake, out.steer) == (0.6, 0.0, 0.0123), (cls.__name__, constraint, out)
            assert rec["shadow"] is True and rec["intervened"] is False
            n_would += rec["shadow_intervened"]
    assert n_would > 0, "the wrapped adapters should have wanted to intervene on STOP / SLOW"
    return f"shadow: model control returned on every tick; {n_would} ticks where the adapter would have intervened"


if __name__ == "__main__":
    for f in (test_rgb, test_shadow):
        print("PASS", f.__name__, "-", f())
