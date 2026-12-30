"""MARSHAL benchmark controllers (the agents under test).

``make_controller(name, ...)`` resolves a controller by name:

* ``baseline`` -> the light-only B0 reference: obeys the scenario's pinned
  signal from the observation, blind to every human directive. (It replaced
  the raw TrafficManager autopilot, whose red-light compliance depends on map
  trigger volumes that do not cover some curated approach lanes.)
* ``tm`` / ``autopilot`` / ``none`` -> ``None`` — ``run_scenario`` drives with
  the vanilla TrafficManager autopilot.
* ``oracle`` -> the privileged Track-A reference controller.
* ``pid`` / ``mpc`` -> non-learned Track-B lane-follow lower bounds.
* **Any dotted/colon path** ``your_pkg.your_module:YourController`` (or
  ``your_pkg.your_module.YourController``) -> imported and instantiated. This is
  how a **third party plugs in their own model**: write a subclass of
  :class:`marshal_bench.controllers.base.EpisodeController` and point
  ``--controller`` at it. The class is constructed as ``Cls(config=config)`` if
  it accepts a ``config`` kwarg, else ``Cls()``.

See ``marshal_bench/controllers/example_model.py`` for a copy-paste template and
``docs/benchmarking_your_model.md`` for the full third-party guide.
"""
from __future__ import annotations

import importlib
import inspect
from typing import Any, Optional

_TM_ALIASES = {"tm", "autopilot", "none", None}


def _instantiate(cls: Any, config: Optional[dict]) -> Any:
    """Construct a controller, passing ``config=`` only if the ctor accepts it."""
    try:
        sig = inspect.signature(cls)
        if "config" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            return cls(config=config)
    except (TypeError, ValueError):
        pass
    return cls()


def _resolve_dotted(path: str, config: Optional[dict]) -> Any:
    """Import ``module:ClassName`` or ``module.ClassName`` and instantiate it."""
    if ":" in path:
        mod_name, cls_name = path.split(":", 1)
    else:
        mod_name, _, cls_name = path.rpartition(".")
    if not mod_name or not cls_name:
        raise ValueError(
            f"Controller path {path!r} must be 'module:ClassName' or "
            "'module.ClassName'."
        )
    try:
        module = importlib.import_module(mod_name)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Could not import controller module {mod_name!r}: {e}") from e
    try:
        cls = getattr(module, cls_name)
    except AttributeError as e:
        raise ValueError(
            f"Module {mod_name!r} has no class {cls_name!r}."
        ) from e
    return _instantiate(cls, config)


def make_controller(name: Optional[str], config: Optional[dict] = None) -> Any:
    if name in _TM_ALIASES:
        return None
    key = str(name).lower()
    if key in _TM_ALIASES:
        return None
    if key == "baseline":
        from marshal_bench.controllers.baseline_light import LightOnlyBaselineController
        return LightOnlyBaselineController(config=config)
    if key == "oracle":
        from marshal_bench.controllers.oracle import OracleController
        return OracleController(config=config)
    if key == "oracle_exp":   # experimental oracle version (oracle_exp.py); the frozen oracle is unchanged
        from marshal_bench.controllers.oracle_exp import OracleExpController
        return OracleExpController(config=config)
    if key == "oracle_diag":  # frozen oracle with a logged path check (oracle_diag.py), diagnostics only
        from marshal_bench.controllers.oracle_diag import OracleDiagController
        return OracleDiagController(config=config)
    if key == "vlm":
        from marshal_bench.controllers.vlm_model import VLMController
        return VLMController(config=config)
    if key == "transfuser":
        from marshal_bench.controllers.transfuser_model import TransFuserController
        return TransFuserController(config=config)
    if key == "tcp":
        from marshal_bench.controllers.tcp_model import TCPController
        return TCPController(config=config)
    if key == "interfuser":
        from marshal_bench.controllers.interfuser_model import InterFuserController
        return InterFuserController(config=config)
    if key == "cilrs":
        from marshal_bench.controllers.cilrs_model import CILRSController
        return CILRSController(config=config)
    if key == "aim":
        from marshal_bench.controllers.aim_model import AIMController
        return AIMController(config=config)
    if key == "neat":
        from marshal_bench.controllers.neat_model import NEATController
        return NEATController(config=config)
    if key == "openemma":
        from marshal_bench.controllers.openemma_model import OpenEMMAController
        return OpenEMMAController(config=config)
    if key in {"opendrivevla", "drivevla"}:
        from marshal_bench.controllers.opendrivevla_model import OpenDriveVLAController
        return OpenDriveVLAController(config=config)
    if key == "lmdrive":
        from marshal_bench.controllers.lmdrive_model import LMDriveController
        return LMDriveController(config=config)
    if key == "drivelm":
        from marshal_bench.controllers.drivelm_model import DriveLMController
        return DriveLMController(config=config)
    if key.startswith("scripted_"):  # privileged scorer-validation fixtures
        from marshal_bench.controllers.scripted_behaviors import ScriptedBehaviorController
        return ScriptedBehaviorController(key[len("scripted_"):], config=config)
    if key == "pid":
        from marshal_bench.controllers.classical import PIDController
        return PIDController(config=config)
    if key == "mpc":
        from marshal_bench.controllers.classical import MPCController
        return MPCController(config=config)
    # A dotted/colon path -> a third-party (or built-in) controller class.
    if ":" in name or "." in name:
        return _resolve_dotted(name, config)
    raise ValueError(
        f"Unknown controller '{name}'. Use 'baseline', 'oracle', 'transfuser', "
        "'tcp', 'interfuser', 'cilrs', 'aim', 'neat', 'openemma', "
        "'opendrivevla', 'lmdrive', 'drivelm', 'pid', 'mpc', or a "
        "'module:ClassName' path to your own EpisodeController subclass."
    )


__all__ = ["make_controller"]
