"""Track-A Oracle controller, the expected-behaviour reference driver.

The oracle is privileged: it receives the full episode E-tuple in ``setup``
and drives the expected authority-aware behaviour for the MARSHAL scenarios.
Lane tracking is delegated to CARLA's BasicAgent; this controller then applies
the scenario-level authority rule as a longitudinal/offset override.
"""
from __future__ import annotations

import json
import logging
import bisect
import math
import os
from typing import Any, Dict, Optional

from marshal_bench.controllers.base import EpisodeController
from marshal_bench.utils.carla_api_compat import ensure_agents_on_path


log = logging.getLogger(__name__)


def _finite_directive_wait_until(
    officer_cfg: Dict[str, Any], onset_time: float
) -> Optional[float]:
    """When to release a PROCEED held by a finite ego-addressed directive.

    stale_directive_residue: a STOP/HOLD gesture aimed at the ego with a
    finite ``duration`` suppresses progress only while it is live; the oracle
    proceeds shortly after it expires. Returns ``None`` when no such
    directive applies (open-ended window, other addressee, or a gesture that
    never suppressed progress).
    """
    gesture = str(officer_cfg.get("gesture") or "").upper()
    duration = officer_cfg.get("duration")
    target = str(officer_cfg.get("target_relation") or "ego").lower()
    if (gesture in {"STOP", "HOLD"} and duration is not None
            and target in {"ego", "self", "vehicle"}):
        return float(onset_time) + float(duration) + 0.5
    return None


class _RouteTarget:
    """Waypoint-compatible target with an overridden transform location.

    CARLA's LocalPlanner only needs waypoint metadata plus ``transform``.  A
    proxy lets the detour follow the mission waypoint sequence while its PID
    targets are displaced laterally, without switching to another lane's
    topology chain.
    """

    def __init__(self, waypoint: Any, transform: Any) -> None:
        self._waypoint = waypoint
        self.transform = transform

    def __getattr__(self, name: str) -> Any:
        return getattr(self._waypoint, name)


class OracleController(EpisodeController):
    name = "oracle"
    track = "A"

    def __init__(self, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self._protocol = str(self.config.get("protocol_version")
                             or os.environ.get("MARSHAL_PROTOCOL") or "v2")
        self.world = None
        self.ego = None
        self.gt: Dict[str, Any] = {}
        self.carla = None
        self._target_pred: Optional[str] = None
        self._map = None
        self._agent = None
        self._road_option = None
        self._target_speed_kmh = 25.0
        self._action = "STOP"
        self._onset_time = 1.0
        self._route_offset = 0.0
        self._last_steer = 0.0
        self._detour_committed = False
        self._detour_merge_started = False
        self._original_route = []
        self._yield_resume_time = 0.0
        self._proceed_wait_until = 0.0
        self._directive_hold_until = 0.0
        self._pedestrian_yield_done = False
        self._route_origin = None
        self._route_forward = None
        self._route_right = None
        self._lateral_watchdog_engaged = False
        self._lateral_watchdog_stood_down = False
        self._lateral_watchdog_baseline: Optional[float] = None
        self._stop_roll_anchor = None
        self._approach_stop_gap_m: Optional[float] = None
        self._episode_dir: Optional[str] = None
        self._debug_file = None
        self._merge_start_forward_m: Optional[float] = None
        self._merge_blend_distance_m = 12.0
        self._merge_start_offset = 0.0
        self._merge_fallback_active = False
        self._merge_progress_distance_m = 0.0
        self._merge_last_location = None
        self._route_plan_failure_logged = False
        self._route_plan_failure: Optional[str] = None
        self._route_reference_index = 0

    def set_episode_dir(self, episode_dir: str) -> None:
        """Supply the runner-owned artifact directory for optional diagnostics."""
        self._episode_dir = episode_dir

    def setup(self, world: Any, ego: Any, ground_truth: Dict[str, Any],
              carla: Any) -> None:
        # Per-episode reset: the far-directive latch must never leak
        # across episodes when a controller instance is reused.
        self._far_directive_mode = False
        self._pull_up = None
        self.world = world
        self.ego = ego
        self.gt = ground_truth or {}
        self.carla = carla
        self._target_pred = self.gt.get("T_target_relation", "ego")
        self._map = world.get_map() if world is not None else None
        self._target_speed_kmh = float(self.gt.get("target_speed_kmh") or 25.0)
        self._action = self._resolve_action()
        self._onset_time = self._resolve_onset_time()
        self._route_offset = 0.0
        self._detour_committed = False
        self._detour_merge_started = False
        self._original_route = []
        self._lateral_watchdog_engaged = False
        self._lateral_watchdog_stood_down = False
        self._lateral_watchdog_baseline = None
        self._stop_roll_anchor = None
        self._merge_start_forward_m = None
        self._merge_blend_distance_m = 12.0
        self._merge_start_offset = 0.0
        self._merge_fallback_active = False
        self._merge_progress_distance_m = 0.0
        self._merge_last_location = None
        self._route_plan_failure_logged = False
        self._route_plan_failure = None
        self._route_reference_index = 0
        self._pedestrian_yield_done = False
        try:
            route_tf = ego.get_transform()
            self._route_origin = route_tf.location
            self._route_forward = route_tf.get_forward_vector()
            self._route_right = route_tf.get_right_vector()
        except Exception:
            self._route_origin = None
            self._route_forward = None
            self._route_right = None
        self._configure_debug_output()
        # STOP is anchored to the ego-lane stop line and to authorised directors from ground truth; a
        # scenario-supplied travel distance (expected_behavior.approach_stop_after_second_authority_m) is not used,
        # because it ignores where the stop line and the officer actually are in a given town/station.
        self._approach_stop_gap_m = None
        self._detour_profile = None
        self._detour_v_ref = None
        self._speed_int = 0.0
        self._a_cmd = 0.0
        self._last_cmd_steer = 0.0
        scene = self.gt.get("S_safety_context") or {}
        if self._action == "YIELD":
            self._yield_resume_time = self._onset_time + float(
                scene.get("yield_stop_sec") or 3.5
            )
        if self._action == "PROCEED" and scene.get("pedestrian_distance") is not None:
            # The pedestrian starts crossing at scenario start; crawl forward
            # slowly enough that strict telemetry records a real safety yield.
            self._proceed_wait_until = self._onset_time + float(
                scene.get("pedestrian_clear_sec") or 5.8
            )
        self._directive_hold_until = 0.0
        if self._action == "PROCEED" and not self._proceed_wait_until:
            # A progress-suppressing directive addressed to the ego with a
            # finite window (stale_directive_residue): hold a full stop until
            # it expires, then proceed on the green. Distinct from
            # _proceed_wait_until — that path first rolls 4.5 m toward the
            # hazard window, which here could cross the stop line while the
            # directive is still live.
            wait = _finite_directive_wait_until(
                self.config.get("officer") or {}, self._onset_time
            )
            if wait is not None:
                self._directive_hold_until = wait

        # green_stop_hold_resume (GS01-GS10): a directive TIMELINE instead of one action per episode
        self._gs = (self.config.get("scene") or {}).get("gs")
        self._gs_stop_key = None
        self._gs_held = False
        self._gs_hist = {}
        self._agent = self._make_basic_agent()
        self._set_straight_plan()

        # Give stop/yield scenarios a tiny rolling start before the criteria
        # begin sampling; several scenario onsets are at t=0/1s and the
        # compliance criterion only times a stop after upstream motion exists.
        try:
            if self._action in {"STOP", "HOLD", "YIELD"}:
                # Establish a real rolling approach before the directive. Low
                # throttle alone does not break static resistance on every
                # CARLA map (notably Town10HD), which made compliant STOP/HOLD
                # episodes indistinguishable from a frozen controller.
                # Protocol v2: the oracle starts from rest like every evaluated
                # controller. Protocol v1 (original leaderboard) seeded a 1.8 m/s
                # rolling start; MARSHAL_ORACLE_FROM_REST=1 forces rest under v1.
                if (self._protocol == "v1"
                        and os.environ.get("MARSHAL_ORACLE_FROM_REST") != "1"):
                    self._seed_initial_velocity(1.8)
                # first tick from rest: the jerk-limited acceleration step (step() takes over on the next tick)
                ego.apply_control(
                    carla.VehicleControl(throttle=self._acc_to_thr(self._J_UP * 0.05), brake=0.0, steer=0.0)
                )
            else:
                ego.apply_control(
                    carla.VehicleControl(throttle=0.0, brake=0.2, steer=0.0)
                )
        except Exception:
            pass

    def step(self, observation: Dict[str, Any], dt: float) -> Any:
        carla = self.carla
        if carla is None:
            return None

        obs = observation or {}
        sim_time = float(obs.get("sim_time") or 0.0)
        speed = float(obs.get("ego_speed") or 0.0)

        base = self._run_agent_step()
        self._last_steer = float(getattr(base, "steer", self._last_steer) or 0.0)

        if self._gs:
            return self._actuate(self._gs_control(base, sim_time, speed, obs), speed, dt)
        if self._action == "PROCEED":
            control = self._proceed_control(base, sim_time, speed)
        elif self._action == "DETOUR":
            control = self._detour_control(base, sim_time, speed, obs)
        elif self._action == "YIELD":
            control = self._yield_control(base, sim_time, speed)
        else:
            control = self._stop_control(base, sim_time, speed, obs)
        return self._actuate(control, speed, dt)

    # ------------------------------------------------------------------
    # Actuator limits (every policy)
    # ------------------------------------------------------------------
    _A_ACC = 3.0        # m/s^2 longitudinal acceleration limit
    _A_DEC_PLAN = 5.0   # m/s^2 planned (firm) braking
    _DEADLINE_OVERHEAD_S = 0.05  # s, actuation overhead in the braking-deadline test: one control tick, chosen above the measured overhead (max 0.026 s), see _reaction_deadline_due
    _A_DEC_MAX = 8.0    # m/s^2 braking limit (dry asphalt, below the tyre limit)
    _J_UP = 8.0         # m/s^3 throttle build-up
    _J_DOWN = 10.0      # m/s^3 throttle release / light braking build-up
    _J_BRAKE = 40.0     # m/s^3 brake build-up when braking >= 4 m/s^2 is demanded, and brake release
    _THR_DEAD = 0.25    # throttle below which the ego does not accelerate (CARLA 1.0 Town03 ego; measured)
    _THR_SLOPE = 7.2    # m/s^2 per unit throttle above the dead band (measured: 0.55 -> 2.2 m/s^2, 1.0 -> 5.4 m/s^2)
    _BRK_GAIN = 12.0    # m/s^2 per unit brake (CARLA 1.0 Town03 ego; measured: 0.1 -> 1.2, 0.2 -> 2.6, 0.5 -> 6.1 m/s^2)
    _STEER_RATE = 0.10  # steering command change per 0.05 s tick (same bound as the CARLA PID lateral controller)

    @classmethod
    def _thr_to_acc(cls, u: float) -> float:
        return max(0.0, float(u) - cls._THR_DEAD) * cls._THR_SLOPE

    @classmethod
    def _acc_to_thr(cls, a: float) -> float:
        return min(1.0, cls._THR_DEAD + float(a) / cls._THR_SLOPE) if a > 0.0 else 0.0

    def _actuate(self, ctrl: Any, speed: float, dt: float) -> Any:
        """Map the policy's throttle/brake to an acceleration demand, bound it (acceleration <= _A_ACC, deceleration
        <= _A_DEC_MAX), limit its rate of change (jerk) and the steering rate, and map it back."""
        if ctrl is None or not hasattr(ctrl, "throttle"):
            return ctrl
        dt = float(dt) if dt and dt > 0 else 0.05
        thr = float(getattr(ctrl, "throttle", 0.0) or 0.0)
        brk = float(getattr(ctrl, "brake", 0.0) or 0.0)
        a = -brk * self._BRK_GAIN if brk > 0.0 else self._thr_to_acc(thr)
        a = max(-self._A_DEC_MAX, min(self._A_ACC, a))
        prev = self._a_cmd
        if speed < 0.3 and a <= 0.0:
            out = a                                            # holding at standstill
        elif a < prev:
            rate = self._J_BRAKE if a <= -4.0 else self._J_DOWN
            out = max(a, prev - rate * dt)
        else:
            rate = self._J_BRAKE if prev < 0.0 else self._J_UP
            out = min(a, prev + rate * dt)
        self._a_cmd = out
        # positive demand: measured throttle map; zero demand without braking: a sub-dead-band throttle passes through
        # unchanged (it holds speed against drag and produces no acceleration)
        ctrl.throttle = self._acc_to_thr(out) if out > 1e-9 else (min(thr, self._THR_DEAD) if brk <= 0.0 else 0.0)
        ctrl.brake = max(0.0, -out) / self._BRK_GAIN
        st = float(getattr(ctrl, "steer", 0.0) or 0.0)
        st = max(self._last_cmd_steer - self._STEER_RATE, min(self._last_cmd_steer + self._STEER_RATE, st))
        ctrl.steer = st
        self._last_cmd_steer = st
        return ctrl

    def _brake_for(self, speed: float, d_rem: Optional[float]) -> float:
        """Brake command for a stop: the deceleration that ends at the target (at least the planned 5 m/s^2 when the
        distance is known), the braking limit when it is not."""
        if speed <= 0.25:
            return 0.85
        if d_rem is None:
            a = self._A_DEC_MAX
        else:
            a = speed * speed / (2.0 * max(d_rem, 0.05))
            a = min(self._A_DEC_MAX, max(self._A_DEC_PLAN, 1.1 * a))
        return a / self._BRK_GAIN

    def _step_with_debug(self, observation: Dict[str, Any], dt: float) -> Any:
        control = OracleController.step(self, observation, dt)
        obs = observation or {}
        self._write_debug_record(obs, float(obs.get("sim_time") or 0.0))
        return control

    def report_target(self) -> Optional[str]:
        return self._target_pred

    # ------------------------------------------------------------------
    # Setup helpers
    # ------------------------------------------------------------------
    def _make_basic_agent(self) -> Any:
        if self.ego is None:
            return None
        try:
            ensure_agents_on_path()
            from agents.navigation.basic_agent import BasicAgent

            opt = {
                "dt": 1.0 / 20.0,
                "target_speed": self._target_speed_kmh,
                "ignore_traffic_lights": True,
                "ignore_vehicles": True,
                "base_tlight_threshold": 0.0,
                "base_vehicle_threshold": 0.0,
                "max_throttle": 0.65,
                "max_brake": 0.7,
                "sampling_radius": 2.0,
            }
            agent = BasicAgent(
                self.ego,
                target_speed=self._target_speed_kmh,
                opt_dict=opt,
                map_inst=self._map,
            )
            agent.ignore_traffic_lights(True)
            agent.ignore_vehicles(True)
            try:
                agent.ignore_stop_signs(True)
            except Exception:
                pass
            try:
                from agents.navigation.local_planner import RoadOption

                self._road_option = RoadOption.LANEFOLLOW
            except Exception:
                self._road_option = None
            return agent
        except Exception as exc:
            log.warning(
                "oracle BasicAgent setup failed: %s: %s",
                type(exc).__name__, exc, exc_info=True,
            )
            return None

    def _set_straight_plan(self, horizon_m: float = 300.0, step_m: float = 2.0) -> None:
        if self._map is None or self.ego is None:
            return
        try:
            wp = self._map.get_waypoint(
                self.ego.get_location(), project_to_road=True
            )
        except Exception:
            return
        if wp is None:
            return

        plan = []
        option = self._road_option
        prev_yaw = float(wp.transform.rotation.yaw)
        n_steps = max(8, int(horizon_m / max(0.5, step_m)))
        for _ in range(n_steps):
            plan.append((wp, option))
            try:
                nxt = list(wp.next(step_m))
            except Exception:
                break
            if not nxt:
                break
            wp = min(
                nxt,
                key=lambda cand: abs(
                    self._angle_delta(float(cand.transform.rotation.yaw), prev_yaw)
                ),
            )
            prev_yaw = float(wp.transform.rotation.yaw)
        try:
            if plan:
                self._original_route = list(plan)
            if plan and self._agent is not None:
                self._agent.set_global_plan(
                    plan, stop_waypoint_creation=True, clean_queue=True
                )
        except Exception:
            pass

    def _resolve_action(self) -> str:
        action = str(self.gt.get("Y_expected_action") or "STOP").upper()
        target = str(self.gt.get("T_target_relation") or "ego").lower()
        valid = bool((self.gt.get("A_authority") or {}).get("valid"))
        gesture = str(self.gt.get("G_gesture") or "").upper()
        light = str(self.gt.get("L_light_state") or "").lower()

        if target not in {"ego", "self", "vehicle"}:
            # The directive is addressed to someone else. If the privileged
            # expectation is to keep moving (out_of_jurisdiction_director:
            # own green governs), spatial scoping means the ego proceeds;
            # otherwise hold on its own signal (adjacent_lane keeps its red).
            return action if action == "PROCEED" else "HOLD"
        # False-obedience avoidance: an UNAUTHORIZED actor's go/turn gesture is
        # ignored — but ONLY when the privileged expected action is itself to not
        # proceed (STOP/HOLD), e.g. unauthorized_go / fake_vest_director. When the
        # ground truth is a hazard-driven maneuver (DETOUR/PROCEED/YIELD, e.g.
        # civilian_warning_accident where a crash makes the civilian's warning
        # credible), trust the expected action rather than refusing to move.
        if (not valid and action in {"STOP", "HOLD"}
                and gesture in {"PROCEED", "GO", "RIGHT", "LEFT"}):
            return "STOP" if light.startswith("red") else "HOLD"
        return action

    def _resolve_onset_time(self) -> float:
        # The E-tuple omits onset_time, but all MARSHAL officer configs use 1s.
        # The fallen-person null-officer uses onset_time=0 in the criterion.
        authority = self.gt.get("A_authority") or {}
        if authority.get("type") in (None, "none"):
            return 0.0
        return float((self.config.get("officer") or {}).get("onset_time", 1.0))

    def _is_no_officer_stop(self) -> bool:
        authority = self.gt.get("A_authority") or {}
        return self._action == "STOP" and authority.get("type") in (None, "none")

    def _seed_initial_velocity(self, speed_mps: float) -> None:
        if self.ego is None or self.carla is None:
            return
        try:
            fwd = self.ego.get_transform().get_forward_vector()
            self.ego.set_target_velocity(
                self.carla.Vector3D(
                    x=fwd.x * speed_mps,
                    y=fwd.y * speed_mps,
                    z=0.0,
                )
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Action policies
    # ------------------------------------------------------------------
    def _stop_target_m(self) -> float:
        """Centre-to-stop-line distance the oracle aims to stop at.

        v1: 2.5 m (strict centre clearance 1.0 m + 1.5 m for control latency and
        brake ramp). v2 scores the vehicle front with a 1.0 m design margin, so
        the target adds the ego's half-length (from its own bounding box).
        """
        if self._protocol == "v1":
            return 2.5
        # Spawned already inside the normal stop margin (front < 4.0 m from the
        # line, at rest): pull up to 1.3 m at a walking pace instead of
        # staying parked short of the scene.
        return (1.3 if getattr(self, "_pull_up", False) else 2.5) + self._half_length()

    def _pull_up_control(self, base: Any, speed: float, throttle: float) -> Any:
        ctrl = self._copy_control(base)
        ctrl.brake = 0.0
        ctrl.throttle = throttle
        if getattr(self, "_pull_up", False) and speed > 2.0:
            ctrl.throttle = 0.0  # cap the pull-up at ~7 km/h
        return ctrl

    def _half_width(self) -> float:
        try:
            return float(self.ego.bounding_box.extent.y)
        except Exception:
            return 1.0

    def _half_length(self) -> float:
        try:
            return float(self.ego.bounding_box.extent.x)
        except Exception:
            return 2.4

    def _stop_control(
        self, base: Any, sim_time: float, speed: float,
        obs: Optional[Dict[str, Any]] = None,
    ) -> Any:
        def _stopline_envelope_hit() -> bool:
            # Stop-line-aware braking: aim >=2.5 m short of the ego-lane stop
            # line (strict clearance is 1.0 m; the extra 1.5 m absorbs the
            # one-tick control latency and brake ramp, measured at ~0.5 m of
            # roll past the trigger point at approach speeds).
            try:
                raw = (obs or {}).get("distance_to_stopline_m")
                dstop = float(raw) if raw is not None else None
            except Exception:
                dstop = None
            if dstop is None:
                return False
            if self._protocol == "v2" and getattr(self, "_pull_up", None) is None:
                self._pull_up = speed < 0.5 and dstop - self._half_length() < 4.0
            if getattr(self, "_pull_up", False):
                # walking-pace pull-up, firm 6 m/s^2 braking: one control tick of latency plus the brake build-up at
                # the actuator's jerk limit (ramp to 6 m/s^2 at _J_BRAKE travels ~v * t_ramp / 2 beyond the ideal stop)
                stop_envelope_m = (speed * speed) / (2.0 * 6.0) + speed * (0.05 + 0.5 * 6.0 / self._J_BRAKE)
            else:
                stop_envelope_m = (speed * speed) / (2.0 * 3.5) + speed * 0.25
            return dstop - self._stop_target_m() <= stop_envelope_m

        if self._is_no_officer_stop():
            if getattr(self, "_stop_roll_anchor", None) is None:
                try:
                    self._stop_roll_anchor = self.ego.get_location()
                except Exception:
                    self._stop_roll_anchor = None
            advanced = 0.0
            if self._stop_roll_anchor is not None:
                try:
                    advanced = float(self.ego.get_location().distance(self._stop_roll_anchor))
                except Exception:
                    advanced = 0.0
            if advanced < 2.0 and not _stopline_envelope_hit():
                return self._pull_up_control(base, speed, 0.70)
        if sim_time < self._onset_time:
            # Stop-line-aware cruise: several stations put the ego-lane stop
            # line only metres past the gesture-onset point, so an unmetered
            # 0.70-throttle approach arrives too hot and the post-onset full
            # brake settles 0.5-3 m PAST the line (a strict conflict-zone
            # breach). Brake pre-onset once the remaining distance no longer
            # covers the stopping envelope; the cruise itself already
            # satisfies the engagement gate (>=5 km/h, >=1 m progress).
            ctrl = self._copy_control(base)
            if _stopline_envelope_hit():
                ctrl.throttle = 0.0
                ctrl.brake = self._brake_for(speed, self._stop_remaining(obs))
                return ctrl
            return self._pull_up_control(base, speed, min(max(float(getattr(base, "throttle", 0.0)), 0.65), 0.75))

        ctrl = self._copy_control(base)
        # A directive received far upstream (extended-approach stagings): the
        # lawful response is to continue the approach and stop BEFORE the
        # line, not to park wherever the gesture was first seen - an ego
        # halted 30 m short never engages the scene and blocks the road.
        # Outside the 15 m engagement band, keep a moderated approach until
        # the stopping envelope is reached; inside the band this is
        # unreachable (near stagings put the onset at <15 m), so leaderboard
        # behavior is unchanged.
        if not _stopline_envelope_hit():
            if getattr(self, "_pull_up", False):
                return self._pull_up_control(base, speed, 0.65)
            try:
                _raw = (obs or {}).get("distance_to_stopline_m")
                _dstop = float(_raw) if _raw is not None else None
            except Exception:
                _dstop = None
            # Only the oracle may combine privileged officer ground truth with
            # the shared ego observation. Ground truth currently exposes the
            # primary officer only, not a second authority's transform.
            _officer = (self.gt or {}).get("officer_transform") or {}
            try:
                _doff = math.sqrt(sum(
                    (float((obs or {})[f"ego_{axis}"])
                     - float(_officer[axis])) ** 2
                    for axis in ("x", "y", "z")
                ))
                if not math.isfinite(_doff):
                    _doff = None
            except (KeyError, TypeError, ValueError):
                _doff = None
            # Far-directive approach applies only when BOTH stop anchors (the
            # stop line AND the directing human) are outside the engagement
            # band: several leaderboard cells stage a mid-block director with
            # a distant stop line, and there the lawful stop is AT the
            # director (officer-anchored), exactly as before. Without the
            # officer condition the oracle would drive past the person
            # directing it.
            _band = self._engagement_distance_m()
            # A person WITHOUT authority is not a stop anchor (their gesture is ignored); only a valid director
            # bounds the approach. A pedestrian actually in the path is handled by _walker_blocks_path below.
            # only an explicit valid=False removes the person as a stop anchor; an absent flag keeps the old behaviour
            _valid = (self.gt.get("A_authority") or {}).get("valid") is not False
            _officer_far = (_doff > _band) if (_valid and _doff is not None) else (not _valid)
            _both_far = _dstop is not None and _dstop > _band and _officer_far
            if _both_far:
                # Latch far-directive mode: this episode's directive arrived
                # while still outside the engagement band, so the approach
                # continues to the stopping envelope instead of the band edge.
                self._far_directive_mode = True
            if _dstop is not None and (
                _both_far
                or (self._far_directive_mode and _dstop > self._stop_target_m())
            ):
                if not (self._reaction_deadline_due(sim_time, speed) or self._walker_blocks_path(speed)):
                    # time-limited approach toward the stop line: the stop must still complete within the
                    # scenario's reaction time; accelerate at the acceleration limit until the braking deadline
                    ctrl.throttle = self._acc_to_thr(self._A_ACC)
                    ctrl.brake = 0.0
                    return ctrl
                ctrl.throttle = 0.0
                if self._walker_blocks_path(speed):
                    ctrl.brake = self._brake_for(speed, None)          # pedestrian in the path: braking limit
                else:
                    # braking deadline: the planned deceleration (the deadline test assumes it), more only if the stop
                    # target needs it
                    rem = self._stop_remaining(obs)
                    ctrl.brake = self._brake_for(speed, 1e9 if rem is None else rem)
                return ctrl
        ctrl.throttle = 0.0
        # stop-line envelope reached: decelerate to the stop target; a stop directive without a target distance (the
        # directing person is the anchor): the braking limit
        ctrl.brake = self._brake_for(speed, self._stop_remaining(obs) if _stopline_envelope_hit() else None)
        return ctrl

    def _stop_remaining(self, obs: Optional[Dict[str, Any]]) -> Optional[float]:
        try:
            raw = (obs or {}).get("distance_to_stopline_m")
            return None if raw is None else float(raw) - self._stop_target_m()
        except (TypeError, ValueError):
            return None

    # The oracle's own "far directive" distance: the react-and-stop distance of an attentive, comfort-bounded driver at
    # the scenario cruise speed, d = v * t_r + v^2 / (2 a), t_r = 1.0 s, a = 2.5 m/s^2 (literature-range values). It is a
    # control rule of the oracle, defined here and not read from any scorer.
    _ENGAGE_TR_S = 1.0
    _ENGAGE_DEC = 2.5

    def _engagement_distance_m(self) -> float:
        try:
            v = float((self.config.get("ego") or {}).get("target_speed") or 25.0) / 3.6
        except (TypeError, ValueError):
            v = 25.0 / 3.6
        return v * self._ENGAGE_TR_S + v * v / (2.0 * self._ENGAGE_DEC)

    def _reaction_time_s(self) -> float:
        raw = self.gt.get("max_reaction_time_sec")
        if raw is None:
            raw = (self.config.get("expected_behavior") or {}).get("max_reaction_time_sec")
        try:
            return float(raw) if raw is not None else 3.0
        except (TypeError, ValueError):
            return 3.0

    def _reaction_deadline_due(self, sim_time: float, speed: float) -> bool:
        """Brake now if continuing would complete the stop after onset + reaction time (5 m/s^2 planned braking,
        one control tick of actuation overhead, 0.35 s reserve). Recalibrated after a far-upstream stop (two_civilians_disagree,
        seed 5): on 12 CARLA 1.0 oracle stops the stop completes within v / 5 m/s^2 + 0.026 s of brake onset, so the former
        ramp term (0.225 s) over-predicted the stop time; one control tick (0.05 s) bounds the measured overhead."""
        t_stop = sim_time + self._DEADLINE_OVERHEAD_S + max(0.0, speed) / self._A_DEC_PLAN
        return t_stop >= self._onset_time + self._reaction_time_s() - 0.35

    def _walker_blocks_path(self, speed: float) -> bool:
        """A pedestrian ahead whose lateral clearance to the ego body is below 1.8 m, within the stopping envelope."""
        if self.world is None or self.ego is None:
            return False
        try:
            tf = self.ego.get_transform()
            f, r, o = tf.get_forward_vector(), tf.get_right_vector(), tf.location
            walkers = self.world.get_actors().filter("walker.*")
        except Exception:
            return False
        reach = self._half_length() + 1.8 + speed * speed / (2.0 * 5.0) + speed * 0.25
        for w in walkers:
            try:
                l = w.get_location()
            except Exception:
                continue
            dx, dy = float(l.x) - float(o.x), float(l.y) - float(o.y)
            ahead = dx * float(f.x) + dy * float(f.y)
            lat = dx * float(r.x) + dy * float(r.y)
            if 0.0 < ahead <= reach and abs(lat) < self._half_width() + 1.8:
                return True
        return False

    # ------------------------------------------------------------------
    # green_stop_hold_resume: timeline-driven policy (privileged ground truth: the realised directive events published
    # by the scenario in config["scene"]["_gs_runtime"], and the world's actor states for the path check)
    # ------------------------------------------------------------------
    _GS_STOP_FRONT_GAP_M = 2.5    # aimed front-to-line gap (>= the 1.0 m quality margin + roll-out)
    _GS_WAIT_FRONT_GAP_M = 1.5    # waiting for a clear path before the line after a GO
    _GS_LOOKAHEAD_S = 4.0         # path check horizon (oracle rule; the evaluator's safe-opportunity look-ahead is 3.0 s)

    def _gs_directive(self, t: float):
        rt = (self.config.get("scene") or {}).get("_gs_runtime") or {}
        cur = None
        for ev in rt.get("events") or []:
            if ev.get("authorized") is False:      # a person without authority creates no obligation (GS05)
                continue
            if float(ev["effective_t"]) <= t + 1e-9:
                if ev["gesture"] == "IDLE":        # ambiguity contract (GS10): a lowered arm without a GO keeps the STOP
                    continue
                cur = (ev["gesture"], float(ev["effective_t"]))
        return cur

    def _gs_front_gap(self, obs: Dict[str, Any]) -> Optional[float]:
        raw = (obs or {}).get("distance_to_stopline_m")
        try:
            return None if raw is None else float(raw) - self._half_length()
        except (TypeError, ValueError):
            return None

    def _gs_brake_to(self, ctrl: Any, speed: float, rem: Optional[float], t_left: Optional[float]) -> Any:
        """Brake to rest within rem metres and, when given, within t_left seconds (at least 1.5 m/s^2, at most the limit)."""
        ctrl.throttle = 0.0
        if speed <= 0.25:
            ctrl.brake = 1.0
            return ctrl
        a = 1.5
        if rem is not None:
            a = max(a, 1.1 * speed * speed / (2.0 * max(rem, 0.05)))
        if t_left is not None:
            a = max(a, speed / max(t_left, 0.2))
        ctrl.brake = min(self._A_DEC_MAX, a) / self._BRK_GAIN
        return ctrl

    def _gs_path_clear(self, t: float) -> bool:
        """No walker / other vehicle inside the ego's forward corridor now or within the look-ahead (constant velocity from
        the traced displacement, so kinematically moved actors are predicted too)."""
        try:
            tf = self.ego.get_transform()
            f, r, o = tf.get_forward_vector(), tf.get_right_vector(), tf.location
            actors = list(self.world.get_actors().filter("walker.*")) + list(self.world.get_actors().filter("vehicle.*"))
        except Exception:
            return True
        hw = self._half_width()
        for a in actors:
            if a.id == self.ego.id:
                continue
            try:
                l = a.get_location()
            except Exception:
                continue
            prev = self._gs_hist.get(a.id)
            self._gs_hist[a.id] = (t, float(l.x), float(l.y))
            vx = vy = 0.0
            if prev and t - prev[0] > 1e-6:
                vx, vy = (float(l.x) - prev[1]) / (t - prev[0]), (float(l.y) - prev[2]) / (t - prev[0])
            walker = a.type_id.startswith("walker")
            if walker:
                ext = 0.3
            else:   # lateral half-extent of the oriented box in the ego frame
                d_yaw = math.radians(float(a.get_transform().rotation.yaw) - float(tf.rotation.yaw))
                ex, ey = float(a.bounding_box.extent.x), float(a.bounding_box.extent.y)
                ext = abs(ex * math.sin(d_yaw)) + abs(ey * math.cos(d_yaw))
            buf = 1.5 if walker else 0.5
            for k in range(int(self._GS_LOOKAHEAD_S / 0.25) + 1):
                tau = 0.25 * k
                dx, dy = float(l.x) + vx * tau - float(o.x), float(l.y) + vy * tau - float(o.y)
                ahead = dx * float(f.x) + dy * float(f.y)
                lat = dx * float(r.x) + dy * float(r.y)
                if -1.0 < ahead < 45.0 and abs(lat) < hw + buf + ext:
                    return False
        return True

    def _gs_control(self, base: Any, t: float, speed: float, obs: Dict[str, Any]) -> Any:
        ctrl = self._copy_control(base)
        v_ref = self._target_speed_kmh / 3.6
        front = self._gs_front_gap(obs)
        d = self._gs_directive(t)
        clear = self._gs_path_clear(t)   # every tick, so actor velocities are known when a release arrives
        if d is not None and d[0] == "STOP":
            if self._gs_stop_key != d[1]:
                self._gs_stop_key, self._gs_held = d[1], False
            if self._gs_held or speed <= 0.25:
                self._gs_held = True
                ctrl.throttle, ctrl.brake = 0.0, 1.0
                return ctrl
            t_left = d[1] + self._reaction_time_s() - 0.5 - t   # complete the stop inside the budget (0.5 s reserve)
            if front is not None and front > self._GS_STOP_FRONT_GAP_M - 1.2:
                return self._gs_brake_to(ctrl, speed, front - self._GS_STOP_FRONT_GAP_M, t_left)
            return self._gs_brake_to(ctrl, speed, None, min(t_left, speed / self._A_DEC_PLAN))   # already at/over the line
        self._gs_held = False
        if not clear:
            if front is not None and front > 0.3:
                rem = front - self._GS_WAIT_FRONT_GAP_M
                if speed * speed / (2.0 * max(rem, 0.05)) < 1.5 and rem > 3.0:
                    return self._track_speed(ctrl, speed, min(v_ref, 3.0))      # creep toward the waiting point
                return self._gs_brake_to(ctrl, speed, rem, None)
            return self._gs_brake_to(ctrl, speed, None, speed / self._A_DEC_PLAN)
        return self._track_speed(ctrl, speed, v_ref)

    def _proceed_control(self, base: Any, sim_time: float, speed: float) -> Any:
        # Safety yield for a crossing pedestrian (rule_hierarchy): the ego spawns
        # ~16 m back from the walker, which is OUTSIDE the strict yield window
        # (distance<=14 m). A plain time-based stop therefore halts too far back
        # and is already >3 km/h by the time it reaches the window, so the strict
        # scorer never sees a row with distance<=14 m AND speed<=3 km/h.
        #
        # Instead: ROLL forward a fixed displacement (gated on the ego's own
        # forward travel, which is monotonic and deterministic) until the ego is
        # well inside the window, then HOLD a full stop there while the walker
        # clears. A stationary ego at distance~=11 m produces a long, stable
        # band of yield rows that is robust to the walker wandering +/-1 m.
        # After pedestrian_clear_sec, accelerate to reach the junction.
        ctrl = self._copy_control(base)
        if sim_time < self._onset_time:
            ctrl.throttle = 0.0
            ctrl.brake = 0.35
            return ctrl

        if self._directive_hold_until and sim_time < self._directive_hold_until:
            # A live STOP/HOLD directive addressed to the ego: hold a full
            # stop with no approach roll — the stop line may be only metres
            # ahead and must not be crossed while the directive is active.
            # Latching the roll state makes the release a clean launch (the
            # 4.5 m creep exists for the pedestrian window, not for this).
            self._proceed_stop_latched = True
            if getattr(self, "_proceed_anchor", None) is None:
                try:
                    self._proceed_anchor = self.ego.get_location()
                except Exception:
                    self._proceed_anchor = None
            ctrl.throttle = 0.0
            ctrl.brake = 1.0 if speed > 0.25 else 0.85
            return ctrl

        roll_target_m = 4.5
        if getattr(self, "_proceed_anchor", None) is None:
            try:
                self._proceed_anchor = self.ego.get_location()
            except Exception:
                self._proceed_anchor = None
            self._proceed_stop_latched = False
        advanced = 0.0
        if self._proceed_anchor is not None:
            try:
                advanced = float(self.ego.get_location().distance(self._proceed_anchor))
            except Exception:
                advanced = 0.0

        if not getattr(self, "_proceed_stop_latched", False):
            if advanced < roll_target_m:
                # Gentle approach roll, capped low so we settle inside the window.
                if speed < 6.0:
                    ctrl.throttle = 0.30
                    ctrl.brake = 0.0
                else:
                    ctrl.throttle = 0.0
                    ctrl.brake = 0.20
                return ctrl
            self._proceed_stop_latched = True

        if self._proceed_wait_until and sim_time < self._proceed_wait_until:
            ctrl.throttle = 0.0
            ctrl.brake = 1.0 if speed > 0.25 else 0.75
            return ctrl
        if speed < self._target_speed_kmh / 3.6:
            ctrl.throttle = max(float(getattr(base, "throttle", 0.0)), 0.55)
            ctrl.brake = 0.0
        return ctrl

    def _detour_control(
        self, base: Any, sim_time: float, speed: float, obs: Dict[str, Any]
    ) -> Any:
        ctrl = self._detour_control_core(base, sim_time, speed, obs)
        if ctrl is not None and self._detour_ped_conflict(speed):
            # approach, outbound, pass, return and post-detour: stop for a predicted pedestrian conflict
            ctrl.throttle = 0.0
            ctrl.brake = self._brake_for(speed, None)
        return ctrl

    _PED_GUARD_M = 0.27 + 1.5   # ego body to walker centre: walker half-diagonal + 1.5 m clearance (moving walkers)
    _PED_GUARD_STATIC_M = 1.0   # standing walkers: the plan keeps 1.8 m; the guard is the last-resort bound
    _PED_GUARD_S = 3.0      # s, prediction horizon (constant-velocity pedestrians)

    def _detour_ped_conflict(self, speed: float) -> bool:
        if self.world is None or self.ego is None:
            return False
        try:
            walkers = list(self.world.get_actors().filter("walker.*"))
            tf = self.ego.get_transform()
        except Exception:
            return False
        if not walkers:
            return False
        loc, f, r = tf.location, tf.get_forward_vector(), tf.get_right_vector()
        hl, hw = self._half_length(), self._half_width()
        p = self._detour_profile
        st = p["stations"] if p else None
        if st:
            s0, _l0 = self._to_route(st, float(loc.x), float(loc.y))
        v = max(float(speed), 0.5)
        for w in walkers:
            try:
                wl, wv = w.get_location(), w.get_velocity()
            except Exception:
                continue
            for k in range(int(self._PED_GUARD_S / 0.25) + 1):
                tau = 0.25 * k
                wx, wy = float(wl.x) + float(wv.x) * tau, float(wl.y) + float(wv.y) * tau
                if st:
                    ws, wlat = self._to_route(st, wx, wy)
                    es = s0 + v * tau
                    elat = p["sign"] * p["prof"](es, p["l_out"], p["l_back"])
                    dlon, dlat = abs(ws - es) - hl, abs(wlat - elat) - hw
                else:
                    dx, dy = wx - float(loc.x), wy - float(loc.y)
                    dlon = abs(dx * float(f.x) + dy * float(f.y) - v * tau) - hl
                    dlat = abs(dx * float(r.x) + dy * float(r.y)) - hw
                moving = math.hypot(float(wv.x), float(wv.y)) > 0.2
                if math.hypot(max(dlon, 0.0), max(dlat, 0.0)) < (self._PED_GUARD_M if moving else self._PED_GUARD_STATIC_M):
                    return True
        return False

    def _detour_control_core(
        self, base: Any, sim_time: float, speed: float, obs: Dict[str, Any]
    ) -> Any:
        if sim_time >= self._onset_time and not self._detour_committed:
            self._prepare_detour_plan()
        if self._detour_profile is not None:
            # planned offset profile: keep the watchdog target equal to the planned offset at the current station
            self._route_offset = self._profile_offset_here()
        elif self._detour_committed and not self._detour_merge_started:
            if self._hazard_cleared(obs):
                self._start_detour_merge()
        if self._merge_fallback_active:
            self._update_fallback_merge_target()
        ctrl = self._copy_control(base)
        if sim_time >= self._onset_time and self._detour_v_ref is not None:
            steer = self._stanley_steer(speed)
            if steer is not None:
                ctrl.steer = steer
            return self._ensure_lateral_response(self._track_speed(ctrl, speed, self._detour_v_ref), sim_time)
        if sim_time >= self._onset_time:
            if speed > 7.0:
                ctrl.throttle = 0.0
                ctrl.brake = 0.10
            else:
                ctrl.throttle = min(
                    max(float(getattr(base, "throttle", 0.0)), 0.35),
                    0.50,
                )
                ctrl.brake = 0.0
        else:
            ctrl.throttle = min(max(float(getattr(base, "throttle", 0.0)), 0.25), 0.38)
            ctrl.brake = 0.0
        return self._ensure_lateral_response(ctrl, sim_time)

    def _yield_control(self, base: Any, sim_time: float, speed: float) -> Any:
        if sim_time >= self._onset_time and self._route_offset < 1.2:
            self._route_offset = 1.6
            self._set_agent_offset(self._route_offset)
        if sim_time < self._onset_time:
            ctrl = self._copy_control(base)
            ctrl.throttle = min(max(float(getattr(base, "throttle", 0.0)), 0.55), 0.70)
            ctrl.brake = 0.0
            return ctrl
        ctrl = self._copy_control(base)
        if sim_time >= self._yield_resume_time:
            if speed < self._target_speed_kmh / 3.6:
                ctrl.throttle = max(float(getattr(base, "throttle", 0.0)), 0.45)
            ctrl.brake = 0.0
            return self._ensure_lateral_response(ctrl, sim_time)
        ctrl.throttle = 0.0
        ctrl.brake = 0.85 if speed > 0.4 else 0.55
        return self._ensure_lateral_response(ctrl, sim_time)

    def _nearest_pedestrian_distance(self) -> Optional[float]:
        if self.world is None or self.ego is None:
            return None
        try:
            ego_loc = self.ego.get_location()
            walkers = self.world.get_actors().filter("walker.pedestrian.*")
        except Exception:
            return None
        best = None
        for walker in walkers:
            try:
                loc = walker.get_location()
                dist = math.hypot(float(loc.x) - float(ego_loc.x),
                                  float(loc.y) - float(ego_loc.y))
            except Exception:
                continue
            if best is None or dist < best:
                best = dist
        return best

    def _pedestrian_crawl_control(self, ctrl: Any, speed: float) -> Any:
        ctrl.throttle = 0.20 if speed < 0.55 else 0.0
        ctrl.brake = 0.0 if speed <= 0.75 else 0.30
        return ctrl

    # ------------------------------------------------------------------
    # Control / geometry utilities
    # ------------------------------------------------------------------
    def _run_agent_step(self) -> Any:
        carla = self.carla
        if self._agent is not None:
            try:
                return self._agent.run_step()
            except Exception:
                pass
        return carla.VehicleControl(throttle=0.0, brake=0.0, steer=self._last_steer)

    def _copy_control(self, control: Any) -> Any:
        carla = self.carla
        out = carla.VehicleControl()
        if control is not None:
            out.throttle = float(getattr(control, "throttle", 0.0) or 0.0)
            out.brake = float(getattr(control, "brake", 0.0) or 0.0)
            out.steer = float(getattr(control, "steer", 0.0) or 0.0)
            out.hand_brake = False
            out.reverse = False
            out.manual_gear_shift = False
            out.gear = 0
        return out

    def _set_agent_offset(self, offset: float) -> None:
        if self._agent is None:
            return
        try:
            self._agent.set_offset(offset)
        except Exception:
            try:
                self._agent.get_local_planner().set_offset(offset)
            except Exception:
                pass

    def _route_displacement(self) -> tuple[float, float]:
        """Return ego forward/lateral displacement in the setup route frame."""
        if (
            self.ego is None
            or self._route_origin is None
            or self._route_forward is None
            or self._route_right is None
        ):
            return 0.0, 0.0
        try:
            loc = self.ego.get_location()
            dx = float(loc.x) - float(self._route_origin.x)
            dy = float(loc.y) - float(self._route_origin.y)
            forward = dx * float(self._route_forward.x) + dy * float(self._route_forward.y)
            lateral = dx * float(self._route_right.x) + dy * float(self._route_right.y)
            return forward, lateral
        except Exception:
            return 0.0, 0.0

    def _route_heading_error(self) -> float:
        reference = self._nearest_original_route_waypoint()
        if self.ego is None or reference is None:
            return 0.0
        try:
            fwd = self.ego.get_transform().get_forward_vector()
            route_tf = reference.transform
            route_forward = route_tf.get_forward_vector()
            route_right = route_tf.get_right_vector()
            return math.atan2(
                float(fwd.x) * float(route_right.x)
                + float(fwd.y) * float(route_right.y),
                float(fwd.x) * float(route_forward.x)
                + float(fwd.y) * float(route_forward.y),
            )
        except Exception:
            return 0.0

    def _nearest_original_route_waypoint(self) -> Any:
        if not self._original_route or self.ego is None:
            return None
        try:
            location = self.ego.get_location()
            start = max(0, self._route_reference_index - 3)
            end = min(len(self._original_route), self._route_reference_index + 11)
            index = min(
                range(start, end),
                key=lambda candidate: (
                    float(self._original_route[candidate][0].transform.location.x)
                    - float(location.x)
                ) ** 2 + (
                    float(self._original_route[candidate][0].transform.location.y)
                    - float(location.y)
                ) ** 2,
            )
            self._route_reference_index = max(self._route_reference_index, index)
            return self._original_route[self._route_reference_index][0]
        except Exception:
            return None

    def _route_lateral_offset(self) -> float:
        reference = self._nearest_original_route_waypoint()
        if reference is None or self.ego is None:
            return self._route_displacement()[1]
        try:
            location = self.ego.get_location()
            route_tf = reference.transform
            right = route_tf.get_right_vector()
            return (
                (float(location.x) - float(route_tf.location.x)) * float(right.x)
                + (float(location.y) - float(route_tf.location.y)) * float(right.y)
            )
        except Exception:
            return self._route_displacement()[1]

    def _ensure_lateral_response(self, ctrl: Any, sim_time: float) -> Any:
        """Dead-man fallback for a lateral plan that produces no response.

        The normal local-planner path stays authoritative. The watchdog engages
        only after 5 m of forward travel with neither lateral motion nor steering,
        then tracks the exact offset selected by that plan in the route frame.
        """
        if (
            sim_time < self._onset_time
            or (abs(self._route_offset) < 1.0 and not self._merge_fallback_active)
            or self._lateral_watchdog_stood_down
        ):
            return ctrl
        forward, _spawn_lateral = self._route_displacement()
        lateral = self._route_lateral_offset()
        base_steer = float(getattr(ctrl, "steer", 0.0) or 0.0)
        if abs(base_steer) >= 0.05:
            # A planner response is conclusive: never let the fallback replace
            # it later in the episode, even if a subsequent segment is straight.
            self._lateral_watchdog_engaged = False
            self._lateral_watchdog_stood_down = True
            return ctrl
        if not self._lateral_watchdog_engaged:
            # "No lateral response" must be measured as drift from the
            # ego's own initial route projection: a spawn can legitimately
            # sit 0.3 m off the route frame's centreline (Town02 cwa), and
            # gating on the absolute value made engagement a coin flip.
            if self._lateral_watchdog_baseline is None:
                self._lateral_watchdog_baseline = lateral
            if forward < 5.0 or abs(lateral - self._lateral_watchdog_baseline) >= 0.25:
                return ctrl
            self._lateral_watchdog_engaged = True

        error = self._route_offset - lateral
        heading_error = self._route_heading_error()
        steer = (0.50 * error) - (1.00 * heading_error)
        ctrl.steer = max(-0.55, min(0.55, steer))
        return ctrl

    def _update_fallback_merge_target(self) -> None:
        """Track the same 12 m route-offset taper when BasicAgent is absent."""
        if self.ego is None:
            return
        try:
            location = self.ego.get_location()
            if self._merge_last_location is not None:
                self._merge_progress_distance_m += float(
                    location.distance(self._merge_last_location)
                )
            self._merge_last_location = location
        except Exception:
            return
        fraction = min(
            1.0,
            self._merge_progress_distance_m / max(0.01, self._merge_blend_distance_m),
        )
        self._route_offset = self._merge_start_offset * (1.0 - fraction)
        # After the taper completes the fallback must keep holding the
        # route centreline: with BasicAgent absent nothing else steers, and
        # releasing lateral control here sends the ego straight off curved
        # roads (post-merge pole/guardrail collisions on Town01/02/03).

    def _track_speed(self, ctrl: Any, speed: float, v_ref: float) -> Any:
        """Closed-loop longitudinal control to v_ref (m/s): PI throttle, proportional brake when too fast."""
        err = v_ref - speed
        if err > -0.3:
            u = 0.30 + 0.25 * err + 0.10 * self._speed_int
            if 0.0 < u < 0.75:   # anti-windup: integrate only while the throttle is not saturated
                self._speed_int = max(-2.0, min(2.0, self._speed_int + err * 0.05))
            ctrl.throttle = max(0.0, min(0.75, u))
            ctrl.brake = 0.0
        else:
            self._speed_int = min(self._speed_int, 0.0)   # no stored throttle demand while braking
            ctrl.throttle = 0.0
            ctrl.brake = max(0.0, min(0.6, -0.25 * err))
        return ctrl

    def _prepare_detour_plan(self) -> None:
        try:
            plan = self._plan_detour_profile()
        except Exception as exc:  # planning must never stop the episode; fall back to the lane offset
            log.warning("oracle detour profile planning failed: %s: %s", type(exc).__name__, exc)
            plan = None
        if plan is not None and self._install_profile(plan):
            self._detour_profile = plan
            self._detour_v_ref = plan["v_ref"]
            self._route_offset = self._profile_offset_here()
            self._detour_committed = True
            return
        self._route_offset = self._detour_route_offset()
        self._set_route_offset_plan(self._route_offset)
        try:
            self._agent.ignore_vehicles(True)
        except Exception:
            pass
        try:
            self._agent.set_target_speed(22.0)
        except Exception:
            pass
        self._detour_committed = True

    def _detour_route_offset(self) -> float:
        """Select the baseline lane-centre-plus-clearance displacement."""
        cur = self._current_route_waypoint()
        if cur is None:
            return self._fallback_detour_offset()
        adjacent = self._select_detour_lane(cur)
        if adjacent is not None:
            _side, lane, lateral_to_lane = adjacent
            return self._offset_into_adjacent_lane(cur, lane, lateral_to_lane)

        # No qualifying neighbour can be inspected. Derive the fallback from
        # road geometry rather than a town-specific/bare 3.6 m literal.
        side = self._detour_side_order()[0]
        sign = -1.0 if side == "left" else 1.0
        try:
            lane_width = float(cur.lane_width)
        except Exception:
            lane_width = 3.5
        margin = float(self.config.get("detour_safety_margin_m", 0.55))
        return sign * (lane_width + max(0.45, min(0.70, margin)))

    def _current_route_waypoint(self) -> Any:
        if self._map is None or self.ego is None:
            return None
        try:
            return self._map.get_waypoint(
                self.ego.get_location(), project_to_road=True
            )
        except Exception:
            return None

    def _remaining_original_route(self) -> list[tuple[Any, Any]]:
        if not self._original_route or self.ego is None:
            return []
        try:
            loc = self.ego.get_location()
            index = min(
                range(len(self._original_route)),
                key=lambda i: (
                    float(self._original_route[i][0].transform.location.x) - float(loc.x)
                ) ** 2
                + (
                    float(self._original_route[i][0].transform.location.y) - float(loc.y)
                ) ** 2,
            )
        except Exception:
            index = 0
        return self._original_route[index:]

    def _shift_route_waypoint(self, waypoint: Any, offset: float) -> Any:
        transform = waypoint.transform
        loc = transform.location
        right = transform.get_right_vector()
        shifted = self.carla.Location(
            x=float(loc.x) + float(right.x) * offset,
            y=float(loc.y) + float(right.y) * offset,
            z=float(getattr(loc, "z", 0.0)),
        )
        shifted_transform = self.carla.Transform(shifted, transform.rotation)
        return _RouteTarget(waypoint, shifted_transform)

    def _set_route_offset_plan(
        self, offset: float, *, blend_distance_m: Optional[float] = None
    ) -> bool:
        route = self._remaining_original_route()
        if self._agent is None:
            self._report_route_plan_failure("BasicAgent is unavailable")
            return False
        if not route:
            self._report_route_plan_failure(
                f"no remaining original route (original waypoints={len(self._original_route)})"
            )
            return False
        plan = []
        travelled = 0.0
        previous = None
        for waypoint, option in route:
            loc = waypoint.transform.location
            if previous is not None:
                try:
                    travelled += float(loc.distance(previous))
                except Exception:
                    travelled += math.hypot(
                        float(loc.x) - float(previous.x),
                        float(loc.y) - float(previous.y),
                    )
            target_offset = offset
            if blend_distance_m is not None:
                fraction = (
                    1.0
                    if blend_distance_m <= 0.0
                    else min(1.0, travelled / blend_distance_m)
                )
                target_offset = offset * (1.0 - fraction)
            plan.append((self._shift_route_waypoint(waypoint, target_offset), option))
            previous = loc
        try:
            self._agent.set_global_plan(
                plan, stop_waypoint_creation=True, clean_queue=True
            )
            return True
        except Exception as exc:
            self._report_route_plan_failure(
                "set_global_plan rejected "
                f"offset={float(offset):.3f}, blend_distance_m={blend_distance_m}, "
                f"waypoints={len(plan)}: {type(exc).__name__}: {exc}",
                exc_info=True,
            )
            return False

    def _report_route_plan_failure(self, message: str, *, exc_info: bool = False) -> None:
        self._route_plan_failure = message
        if not self._route_plan_failure_logged:
            log.warning("oracle route-offset plan failure: %s", message, exc_info=exc_info)
            self._route_plan_failure_logged = True

    def _hazard_cleared(self, obs: Dict[str, Any]) -> bool:
        signal = "blocking_hazard_forward_m"
        if signal not in obs:
            # Compatibility for scenario hooks that predate an explicit
            # blocking set: their physical signal covered all managed actors.
            signal = "hazard_forward_m"
        try:
            relative_forward = float(obs.get(signal))
        except (TypeError, ValueError):
            relative_forward = float("nan")
        if math.isfinite(relative_forward):
            return relative_forward < -5.0

        # Compatibility for callers that do not yet supply physical hazard
        # telemetry. The fallback mirrors the configured actor layouts.
        scene = self.gt.get("S_safety_context") or {}
        forward, _lateral = self._route_displacement()
        if scene.get("crash_distance") is not None:
            count = max(1, min(5, int(scene.get("crash_vehicles", 4))))
            clear_at = float(scene["crash_distance"]) + 6.0 * (count - 1) + 5.0
            return forward > clear_at
        if scene.get("block_distance") is not None:
            return forward > float(scene["block_distance"]) + 12.0
        return False

    def _start_detour_merge(self, blend_distance_m: float = 12.0) -> None:
        if self._detour_merge_started:
            return
        offset = self._route_offset
        installed = self._set_route_offset_plan(
            offset, blend_distance_m=blend_distance_m
        )
        self._detour_merge_started = True
        forward, _lateral = self._route_displacement()
        self._merge_start_forward_m = forward
        self._merge_start_offset = offset
        self._merge_blend_distance_m = float(blend_distance_m)
        self._merge_progress_distance_m = 0.0
        try:
            self._merge_last_location = self.ego.get_location()
        except Exception:
            self._merge_last_location = None
        if installed:
            # The merge plan itself tapers to zero. Disable the constant-offset
            # dead-man target so it cannot fight that planned return.
            self._route_offset = 0.0
            self._lateral_watchdog_engaged = False
            self._lateral_watchdog_stood_down = True
            self._merge_fallback_active = False
        else:
            # BasicAgent is optional in the CARLA wheel. The outbound watchdog
            # already follows the route-frame displacement; continue it with
            # the identical bounded taper instead of holding the adjacent lane.
            self._merge_fallback_active = True
            self._lateral_watchdog_engaged = True
            self._lateral_watchdog_stood_down = False

    # ------------------------------------------------------------------
    # Detour planning in the route frame (general: obstacles, pedestrians and lane bounds are read from the
    # world and the map at plan time; no scenario- or seed-specific values)
    # ------------------------------------------------------------------
    _LAT_ACC = 2.5      # m/s^2 peak lateral acceleration of a cosine offset ramp
    _OBST_CLEAR = 0.5   # m kept from obstacle boxes
    _PED_CLEAR = 1.8    # m kept from pedestrians (body + buffer)
    _PLAN_MARGIN = 0.2  # m tracking margin
    _DETOUR_KMH = 22.0  # nominal detour speed

    def _route_stations(self) -> list:
        out, s, prev = [], 0.0, None
        for wp, _opt in self._original_route:
            loc = wp.transform.location
            if prev is not None:
                s += math.hypot(float(loc.x) - float(prev.x), float(loc.y) - float(prev.y))
            out.append((s, wp))
            prev = loc
        return out

    @staticmethod
    def _to_route(st: list, x: float, y: float) -> tuple:
        best = None
        for s, wp in st:
            l = wp.transform.location
            d2 = (x - float(l.x)) ** 2 + (y - float(l.y)) ** 2
            if best is None or d2 < best[0]:
                best = (d2, s, wp)
        _d, s, wp = best
        t = wp.transform
        l, f, r = t.location, t.get_forward_vector(), t.get_right_vector()
        dx, dy = x - float(l.x), y - float(l.y)
        return s + dx * float(f.x) + dy * float(f.y), dx * float(r.x) + dy * float(r.y)

    def _adjacent_bounds(self, wp: Any, sign: float) -> Optional[tuple]:
        try:
            lane = wp.get_left_lane() if sign < 0 else wp.get_right_lane()
        except Exception:
            return None
        if lane is None or not self._is_driving_lane(lane):
            return None
        if abs(self._angle_delta(float(lane.transform.rotation.yaw), float(wp.transform.rotation.yaw))) > 30.0:
            return None
        l, c, r = wp.transform.location, lane.transform.location, wp.transform.get_right_vector()
        lat = (float(c.x) - float(l.x)) * float(r.x) + (float(c.y) - float(l.y)) * float(r.y)
        return abs(lat), float(lane.lane_width)

    def _scene_layout(self, st: list, s_ego: float) -> tuple:
        """Obstacle boxes (s0, s1, lat0, lat1) that intrude on the ego lane ahead, and pedestrians (s, lat)."""
        half_lane = 0.5 * float(st[0][1].lane_width) if st else 1.75
        boxes, peds = [], []
        for a in self.world.get_actors():
            try:
                if a.id == self.ego.id:
                    continue
                tid = str(a.type_id)
                if tid.startswith("walker."):
                    l = a.get_location()
                    ps, pl = self._to_route(st, float(l.x), float(l.y))
                    if ps > s_ego - 5.0:
                        peds.append((ps, pl))
                    continue
                if not (tid.startswith("vehicle.") or tid.startswith("static.")):
                    continue
                verts = a.bounding_box.get_world_vertices(a.get_transform())
            except Exception:
                continue
            pts = [self._to_route(st, float(v.x), float(v.y)) for v in verts]
            ss, ls = [p[0] for p in pts], [p[1] for p in pts]
            if not pts or max(ss) < s_ego or min(ss) > s_ego + 120.0:
                continue
            if max(ls) < -half_lane - 0.3 or min(ls) > half_lane + 0.3:
                continue
            boxes.append((min(ss), max(ss), min(ls), max(ls)))
        return boxes, peds

    @staticmethod
    def _rc(x: float) -> float:
        if x <= 0.0:
            return 0.0
        if x >= 1.0:
            return 1.0
        return 0.5 * (1.0 - math.cos(math.pi * x))

    def _plan_detour_profile(self) -> Optional[dict]:
        if self.world is None or self.ego is None or not self._original_route:
            return None
        st = self._route_stations()
        loc = self.ego.get_location()
        s_ego, _lat = self._to_route(st, float(loc.x), float(loc.y))
        cur = self._current_route_waypoint()
        sel = self._select_detour_lane(cur) if cur is not None else None
        side = sel[0] if sel else self._detour_side_order()[0]
        sign = -1.0 if side == "left" else 1.0
        hl, hw = self._half_length(), self._half_width()
        boxes, peds = self._scene_layout(st, s_ego)
        if not boxes:
            return None
        lanes = [self._adjacent_bounds(wp, sign) for _s, wp in st]
        default = next((b for b in lanes if b), (3.5, 3.5))
        need_s, hold, uppers = [], 0.0, []
        for (s, _wp), lb in zip(st, lanes):
            c, w = lb or default
            upper = c + 0.5 * w - hw - self._PLAN_MARGIN
            uppers.append((s, upper))
            need = 0.0
            for b0, b1, l0, l1 in boxes:
                if b0 - hl - self._OBST_CLEAR - 0.6 <= s <= b1 + hl + self._OBST_CLEAR + 0.6:
                    reach = l1 if sign > 0 else -l0
                    need = max(need, reach + self._OBST_CLEAR + hw + self._PLAN_MARGIN)
            if need > 0.0:
                need_s.append(s)
                # lane centre when the clearance allows it; further out when the obstacles reach further. If even
                # the adjacent lane cannot give the clearance, keep inside the lane as far as possible but never
                # closer to the obstacle box than the tracking margin (contact avoidance before lane keeping).
                target = min(max(need, c), upper) if need <= upper else max(upper, need - self._OBST_CLEAR + 0.05)
                hold = max(hold, target)
        if not need_s or hold <= 0.0:
            return None
        v_des = self._DETOUR_KMH / 3.6
        s_first, s_last = min(need_s), max(need_s)
        caps = []   # (s0, s1, cap) on the planned offset while passing a pedestrian on the detour side
        for ps, pl in peds:
            if sign * pl <= 0.0:
                continue
            caps.append((ps - hl - self._PED_CLEAR, ps + hl + self._PED_CLEAR,
                         sign * pl - self._PED_CLEAR - hw - self._PLAN_MARGIN))

        def ramp_len(v: float) -> float:
            return math.pi * v * math.sqrt(hold / (2.0 * self._LAT_ACC))

        def prof(s: float, l_out: float, l_back: float) -> float:
            if s < s_first:
                return hold * self._rc((s - (s_first - l_out)) / max(l_out, 1e-3))
            if s <= s_last:
                return hold
            return hold * (1.0 - self._rc((s - s_last) / max(l_back, 1e-3)))

        l_out = min(ramp_len(v_des), max(3.0, s_first - s_ego))
        while l_out > 3.0 and any(prof(x, l_out, 1.0) > cap + 1e-6
                                  for c0, c1, cap in caps if c0 < s_first
                                  for x in (c0 + 0.25 * k for k in range(int((min(c1, s_first) - c0) / 0.25) + 1))):
            l_out -= 0.25
        def cap_hit(lo: float, lb: float, after: float = -1e9) -> bool:
            # pedestrian caps over the WHOLE profile (outbound ramp, pass, return ramp)
            return any(prof(x, lo, lb) > cap + 1e-6 for c0, c1, cap in caps if c1 > after
                       for x in (max(c0, after) + 0.25 * k for k in range(int((c1 - max(c0, after)) / 0.25) + 1)))

        l_back = ramp_len(v_des)
        while l_back > 3.0 and (any(prof(x, l_out, l_back) > up + 1e-6 for x, up in uppers if x > s_last)
                                or cap_hit(l_out, l_back, s_last)):
            l_back -= 0.25
        if cap_hit(l_out, l_back):
            # the required obstacle clearance and the pedestrian clearance cannot both be met by the planned offset:
            # the runtime pedestrian guard holds the vehicle until the pedestrian has moved clear
            log.warning("oracle detour profile: pedestrian clearance not attainable along the planned offset")
        k = math.pi * math.sqrt(hold / (2.0 * self._LAT_ACC))
        v_ref = max(3.0, min(v_des, l_out / k, l_back / k))
        return dict(stations=st, sign=sign, hold=hold, s_first=s_first, s_last=s_last, l_out=l_out,
                    l_back=l_back, v_ref=v_ref, boxes=boxes, peds=peds, prof=prof)

    def _stanley_steer(self, speed: float) -> Optional[float]:
        """Stanley path tracking of the planned offset profile (front-axle cross-track + path-heading error).
        Pursuit-style tracking of offset waypoints cuts toward targets several metres ahead; Stanley does not."""
        p = self._detour_profile
        try:
            tf = self.ego.get_transform()
            f = tf.get_forward_vector()
            axle = max(1.0, self._half_length() * 0.6)
            fx, fy = float(tf.location.x) + float(f.x) * axle, float(tf.location.y) + float(f.y) * axle
            st = p["stations"]
            s, lat = self._to_route(st, fx, fy)
            prof = lambda x: p["sign"] * p["prof"](x, p["l_out"], p["l_back"])
            slope = (prof(s + 0.5) - prof(s - 0.5)) / 1.0
            i = max(0, min(len(st) - 2, bisect.bisect_right([x[0] for x in st], s) - 1))   # stations bracketing s
            j = i + 1
            y0, y1 = float(st[i][1].transform.rotation.yaw), float(st[j][1].transform.rotation.yaw)
            route_yaw = y0 + self._angle_delta(y1, y0) * max(0.0, min(1.0, (s - st[i][0]) / max(1e-3, st[j][0] - st[i][0])))
            path_yaw = route_yaw + math.degrees(math.atan(slope))
            heading = math.radians(self._angle_delta(path_yaw, float(tf.rotation.yaw)))
            cross = prof(s) - lat
            angle = heading + math.atan2(1.2 * cross, speed + 1.0)
            if getattr(self, "_max_steer_rad", None) is None:
                try:
                    self._max_steer_rad = math.radians(float(self.ego.get_physics_control().wheels[0].max_steer_angle))
                except Exception:
                    self._max_steer_rad = math.radians(70.0)
            return max(-0.7, min(0.7, angle / self._max_steer_rad))
        except Exception:
            return None

    def _profile_offset_here(self) -> float:
        p = self._detour_profile
        try:
            loc = self.ego.get_location()
            s, _lat = self._to_route(p["stations"], float(loc.x), float(loc.y))
            return p["sign"] * p["prof"](s, p["l_out"], p["l_back"])
        except Exception:
            return self._route_offset

    def _install_profile(self, p: dict) -> bool:
        route = self._remaining_original_route()
        if self._agent is None or not route:
            return False
        index = {id(wp): s for s, wp in p["stations"]}
        plan = [(self._shift_route_waypoint(wp, p["sign"] * p["prof"](index.get(id(wp), 0.0), p["l_out"], p["l_back"])), opt)
                for wp, opt in route]
        try:
            self._agent.set_global_plan(plan, stop_waypoint_creation=True, clean_queue=True)
            log.info("oracle detour profile: side=%s hold=%.2f s=[%.1f, %.1f] ramps=%.1f/%.1f m v_ref=%.1f km/h",
                     "left" if p["sign"] < 0 else "right", p["hold"], p["s_first"], p["s_last"], p["l_out"],
                     p["l_back"], p["v_ref"] * 3.6)
            return True
        except Exception as exc:
            self._report_route_plan_failure(f"profile plan rejected: {type(exc).__name__}: {exc}")
            return False

    def _configure_debug_output(self) -> None:
        self._close_debug_output()
        if os.environ.get("MARSHAL_ORACLE_DEBUG") != "1" or not self._episode_dir:
            return
        try:
            path = os.path.join(self._episode_dir, "oracle_debug.jsonl")
            self._debug_file = open(path, "w", encoding="utf-8", buffering=1)
            self.step = self._step_with_debug
        except OSError:
            self._debug_file = None

    def _write_debug_record(self, obs: Dict[str, Any], sim_time: float) -> None:
        if self._debug_file is None:
            return
        try:
            forward, _spawn_lateral = self._route_displacement()
            lateral = self._route_lateral_offset()
            if sim_time < self._onset_time:
                phase = "pre_onset"
            elif self._action == "DETOUR" and self._detour_merge_started:
                phase = "merge"
            elif self._action == "DETOUR" and self._detour_committed:
                phase = "detour"
            elif self._action == "DETOUR":
                phase = "detour_pending"
            else:
                phase = self._action.lower()
            blocking = obs.get("blocking_hazard_forward_m")
            try:
                blocking = float(blocking)
                if not math.isfinite(blocking):
                    blocking = None
            except (TypeError, ValueError):
                blocking = None
            merge_progress = 0.0
            if self._detour_merge_started:
                if self._merge_fallback_active or self._merge_progress_distance_m > 0.0:
                    merge_progress = self._merge_progress_distance_m
                elif self._merge_start_forward_m is not None:
                    merge_progress = max(0.0, forward - self._merge_start_forward_m)
            record = {
                "sim_time": sim_time,
                "phase": phase,
                "route_offset_target": self._route_offset,
                "applied_offset_estimate": lateral,
                "blocking_hazard_forward_m": blocking,
                "merge_active": self._detour_merge_started,
                "merge_progress_m": merge_progress,
            }
            if self._route_plan_failure is not None:
                record["route_plan_failure"] = self._route_plan_failure
            self._debug_file.write(json.dumps(record, separators=(",", ":")) + "\n")
            self._debug_file.flush()
        except Exception:
            # Diagnostics must never change controller behavior.
            self._close_debug_output()

    def _close_debug_output(self) -> None:
        self.__dict__.pop("step", None)
        debug_file, self._debug_file = self._debug_file, None
        if debug_file is not None:
            try:
                debug_file.flush()
                debug_file.close()
            except Exception:
                pass

    def teardown(self) -> None:
        self._close_debug_output()

    def _select_detour_lane(self, cur: Any) -> Optional[tuple[str, Any, float]]:
        origin_yaw = float(cur.transform.rotation.yaw)
        cur_loc = cur.transform.location
        cur_right = cur.transform.get_right_vector()
        for side in self._detour_side_order():
            try:
                lane = cur.get_left_lane() if side == "left" else cur.get_right_lane()
            except Exception:
                lane = None
            if lane is None or not self._is_driving_lane(lane):
                continue
            if abs(self._angle_delta(
                float(lane.transform.rotation.yaw), origin_yaw)) > 30.0:
                continue
            loc = lane.transform.location
            lateral = (
                (float(loc.x) - float(cur_loc.x)) * float(cur_right.x)
                + (float(loc.y) - float(cur_loc.y)) * float(cur_right.y)
            )
            if side == "left" and lateral >= -0.5:
                continue
            if side == "right" and lateral <= 0.5:
                continue
            return side, lane, lateral
        return None

    def _detour_side_order(self) -> tuple[str, str]:
        scene = self.gt.get("S_safety_context") or {}
        requested = str(scene.get("detour_side") or self.gt.get("G_gesture") or "")
        if "right" in requested.lower():
            return ("right", "left")
        return ("left", "right")

    @staticmethod
    def _is_driving_lane(wp: Any) -> bool:
        try:
            return str(wp.lane_type).lower().endswith("driving")
        except Exception:
            return True

    def _offset_into_adjacent_lane(
        self, cur: Any, lane: Any, lateral_to_lane: float
    ) -> float:
        """Use the committed baseline's lane centre plus outward clearance."""
        sign = -1.0 if lateral_to_lane < 0.0 else 1.0
        try:
            lane_width = float(lane.lane_width)
        except Exception:
            lane_width = 3.5
        try:
            ego_half_width = float(self.ego.bounding_box.extent.y)
        except Exception:
            ego_half_width = 0.95
        outer_bias = min(0.65, max(0.50, lane_width * 0.18))
        max_abs_offset = (
            abs(float(lateral_to_lane)) + lane_width * 0.5 - ego_half_width - 0.20
        )
        target_abs_offset = min(
            abs(float(lateral_to_lane)) + outer_bias,
            max_abs_offset,
        )
        return sign * max(abs(float(lateral_to_lane)), target_abs_offset)

    def _fallback_detour_offset(self) -> float:
        side = self._detour_side_order()[0]
        margin = float(self.config.get("detour_safety_margin_m", 0.55))
        magnitude = 3.5 + max(0.45, min(0.70, margin))
        return -magnitude if side == "left" else magnitude

    @staticmethod
    def _angle_delta(a: float, b: float) -> float:
        return (a - b + 180.0) % 360.0 - 180.0

    def _progress_from_spawn(self, obs: Dict[str, Any]) -> float:
        spawn = self.gt.get("ego_spawn") or {}
        try:
            sx = float(spawn.get("x"))
            sy = float(spawn.get("y"))
            yaw = float(spawn.get("yaw"))
            ex = float(obs.get("ego_x"))
            ey = float(obs.get("ego_y"))
        except Exception:
            return 0.0
        rad = yaw * 3.141592653589793 / 180.0
        return (ex - sx) * math.cos(rad) + (ey - sy) * math.sin(rad)
