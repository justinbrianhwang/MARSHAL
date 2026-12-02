"""High-level TrafficOfficer actor module for the MARSHAL benchmark.

A TrafficOfficer wraps a CARLA walker (and optional scene props: cones, a
police vehicle) and exposes:

  - spawn() / destroy() lifecycle
  - set_gesture() to command a STOP / PROCEED / LEFT / RIGHT / SLOW / IDLE
  - tick() to drive the per-frame skeleton animation
  - get_metadata() for benchmark ground-truth logging
  - draw_debug() for optional in-world annotations

The class is intentionally tolerant of CARLA API gaps: missing skeleton
control, freeze_pose, or specific blueprints all degrade to logged warnings,
not exceptions.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Optional

from marshal_bench.actors.gesture_engine import (
    GestureEngine,
    GestureID,
    GestureState,
)
from marshal_bench.actors.officer_blueprint_selector import (
    select_cone_blueprints,
    select_officer_blueprint,
    select_police_vehicle_blueprint,
    select_warning_prop_blueprints,
)
from marshal_bench.utils.carla_api_compat import detect_capabilities, import_carla
from marshal_bench.utils.debug_viz import (
    draw_authority_arrow,
    draw_gesture_label,
    draw_target_lane_line,
)

log = logging.getLogger("marshal_bench.actors.traffic_officer")


class TrafficOfficer:
    """Spawn-and-control wrapper around a CARLA walker acting as traffic officer."""

    # z-lift candidates applied on spawn collisions to ride over uneven terrain
    _SPAWN_Z_RETRIES_M: tuple[float, ...] = (0.0, 0.5, 1.0)
    # Limb gestures must not rotate a correctly staged director away from ego.
    _PROCEED_BODY_YAW_OFFSET_DEG: float = 0.0
    # A flagger's STOP/SLOW paddle has no blueprint in the CARLA 0.9.16 binary build; the solid STOP
    # plate of the stock stop sign (cooked content, spawned through static.prop.mesh) stands in for its
    # STOP face. Its face points along the mesh's +y axis, hence the -90 deg yaw relative to the body.
    _STOP_PLATE_MESH: str = "/Game/Carla/Static/TrafficSign/Stop/Stop_v02/SM_STOP_v02_STOP.SM_STOP_v02_STOP"
    _STOP_PLATE_SCALE: float = 0.5          # 0.88 m sign plate -> 0.44 m paddle
    _STOP_PLATE_YAW_DEG: float = -90.0
    _GESTURE_VERIFY_DELAY_S: float = 0.10
    _GESTURE_VERIFY_PERIOD_S: float = 1.0

    def __init__(
        self,
        world: Any,
        transform: Any,
        authority_type: str = "police",
        authorized: bool = True,
        blueprint_id: Optional[str] = None,
        role_name: str = "traffic_officer",
        use_debug_visuals: bool = False,
        use_skeleton: bool = True,
        fixed_location: bool = True,
        spawn_cones: bool = False,
        spawn_police_vehicle: bool = False,
        hand_prop: Optional[str] = None,
        hand_prop_yaw_offset: float = 0.0,
        hand_prop_z_offset: float = 0.30,
        paddle: bool = False,
    ) -> None:
        self.world = world
        self.transform = transform
        self.authority_type = authority_type
        self.authorized = authorized
        self.blueprint_id = blueprint_id
        self.role_name = role_name
        self.use_debug_visuals = use_debug_visuals
        self.use_skeleton = use_skeleton
        self.fixed_location = fixed_location
        self.spawn_cones = spawn_cones
        self.spawn_police_vehicle = spawn_police_vehicle
        # Prop the officer holds in the right hand (e.g. "static.prop.stopquad").
        # CARLA cannot attach an actor to a walker bone, so the prop is
        # world-spawned and snapped onto the hand bone every tick().
        self.hand_prop = hand_prop
        self.hand_prop_yaw_offset = float(hand_prop_yaw_offset)
        self.hand_prop_z_offset = float(hand_prop_z_offset)
        # Contribution-2 "paddle-assisted" condition: show the STOP plate with the STOP gesture for any
        # authority type (the original shows it for flaggers only). Off by default (arm-only condition).
        self.paddle = bool(paddle)
        self.paddle_forward_m = 0.06
        self._hand_prop_actor: Optional[Any] = None

        self._caps = detect_capabilities(world)
        self._gesture_engine = GestureEngine(self._caps)

        self._actor: Optional[Any] = None
        self._base_transform: Optional[Any] = None
        self._actor_blueprint_id: Optional[str] = None
        self._blueprint_reason: str = ""
        self._aux_actors: list[Any] = []
        self._skeleton_ok: bool = False
        self._current_gesture: Optional[GestureState] = None
        self._using_fallback: bool = False
        self._destroyed: bool = False
        self._hand_prop_blueprint_id: Optional[str] = None
        self._hand_prop_debug_paddle: bool = False
        self._hand_prop_stop_plate: bool = False
        self._setup_errors: list[str] = []
        self._idle_bone_rotations: dict[str, tuple[float, float, float]] = {}
        self._last_gesture_verify_at: Optional[float] = None
        self._gesture_render_checks_performed: int = 0
        self._gesture_render_checks_passed: int = 0
        self._gesture_render_checks_skipped_off_screen: int = 0

    # ============================================================ lifecycle
    def spawn(self) -> Optional[Any]:
        """Select blueprint, spawn the walker and optional aux actors. Returns the walker actor."""
        bp, reason = select_officer_blueprint(self.world, preferred=self.blueprint_id)
        if bp is None:
            log.error("TrafficOfficer.spawn: no walker blueprint available — aborting.")
            return None
        self._blueprint_reason = reason
        self._actor_blueprint_id = getattr(bp, "id", None)
        log.info("Selected officer blueprint: %s (%s)", self._actor_blueprint_id, reason)

        self._safe_set_attribute(bp, "role_name", self.role_name)
        if getattr(bp, "has_attribute", None) and bp.has_attribute("is_invincible"):
            self._safe_set_attribute(bp, "is_invincible", "true")

        actor = self._try_spawn_with_z_lift(bp, self.transform)
        if actor is None:
            log.error("Failed to spawn TrafficOfficer walker after z-lift retries.")
            return None
        self._actor = actor
        if self._base_transform is None:
            self._base_transform = self.transform

        if self.use_skeleton and not self._gesture_engine.supports_skeleton_control(actor):
            message = (
                f"gesture skeleton incompatible for {self._actor_blueprint_id}: "
                "walker bone API unavailable or returned no bones"
            )
            self._setup_errors.append(message)
            log.error(message)
            self._gesture_engine.clear_actor(actor)
            self._safe_destroy(actor)
            self._actor = None
            return None
        if self.use_skeleton:
            requested = (
                self._current_gesture.gesture_id
                if self._current_gesture is not None
                else GestureID.STOP
            )
            capability_error = self._gesture_engine.gesture_capability_error(actor, requested)
            if capability_error:
                message = (
                    f"gesture skeleton incompatible for {self._actor_blueprint_id}: "
                    f"{capability_error}"
                )
                self._setup_errors.append(message)
                log.error(message)
                self._gesture_engine.clear_actor(actor)
                self._safe_destroy(actor)
                self._actor = None
                return None
            self._skeleton_ok = True
            self._snapshot_idle_bones()
        else:
            log.info("Skeleton control unavailable for this officer; debug fallback will be used.")

        if self.spawn_cones:
            self._spawn_cones_around_officer()
        if self.spawn_police_vehicle:
            self._spawn_police_vehicle_behind()
        if self.hand_prop:
            self._spawn_hand_prop()

        return actor

    def destroy(self) -> None:
        if self._destroyed:
            return
        for ax in list(self._aux_actors):
            self._safe_destroy(ax)
        self._aux_actors.clear()
        if self._actor is not None:
            self._gesture_engine.clear_actor(self._actor)
            self._safe_destroy(self._actor)
            self._actor = None
        self._destroyed = True

    # ============================================================ commands
    def set_gesture(
        self,
        gesture_id: GestureID,
        onset_time: Optional[float] = None,
        duration: Optional[float] = None,
        target_relation: str = "ego",
        target_lane_id: Optional[int] = None,
    ) -> None:
        if onset_time is None:
            onset_time = self._world_time()
        self._current_gesture = GestureState(
            gesture_id=gesture_id,
            onset_time=onset_time,
            duration=duration,
            target_relation=target_relation,
            target_lane_id=target_lane_id,
            authority_valid=self.authorized,
        )
        self._using_fallback = False
        self._last_gesture_verify_at = None
        log.info(
            "TrafficOfficer set_gesture: %s onset=%.2f duration=%s target=%s lane=%s",
            gesture_id.value, onset_time, duration, target_relation, target_lane_id,
        )

    def tick(self, timestamp: float) -> None:
        """Per-frame update; safe to call regardless of whether a gesture is active."""
        if self._actor is None:
            return

        # Keep any hand-held prop (STOP sign, baton, ...) locked to the hand
        # bone — independent of the gesture window, so the officer always
        # carries it.
        gs = self._current_gesture
        self._apply_body_orientation(gs.gesture_id if gs is not None else GestureID.IDLE)
        if gs is None or gs.gesture_id is GestureID.IDLE:
            if self._skeleton_ok:
                self._gesture_engine.apply_idle(self._actor)
                if gs is None and getattr(self, "snapshot_idle_when_unset", False):
                    self._snapshot_idle_bones()
            self._track_hand_prop()
            if self.use_debug_visuals:
                self.draw_debug()
            return

        # active window check (None duration -> persistent)
        in_window = True
        if gs.duration is not None:
            in_window = (gs.onset_time <= timestamp <= gs.onset_time + gs.duration)
        if not in_window:
            if self._skeleton_ok:
                self._gesture_engine.apply_idle(self._actor)
                if timestamp < gs.onset_time:
                    self._snapshot_idle_bones()
            self._track_hand_prop()
            if self.use_debug_visuals:
                self.draw_debug()
            return

        applied_via_skeleton = False
        if self._skeleton_ok:
            applied_via_skeleton = self._gesture_engine.apply_gesture(self._actor, gs, timestamp)
            if not applied_via_skeleton:
                log.warning("Skeleton gesture failed; activating debug fallback.")
                self._using_fallback = True

        if not applied_via_skeleton:
            self._draw_fallback_label(gs)

        # Keep any hand-held prop (STOP/SLOW paddle, baton, ...) locked to the
        # hand after the pose is applied, so it renders at the current pose.
        self._track_hand_prop(posed=applied_via_skeleton)

        if self.use_debug_visuals:
            self.draw_debug()

    # ============================================================ metadata
    def get_metadata(self) -> dict:
        gs = self._current_gesture
        return {
            "authority_valid": bool(self.authorized),
            "authority_type": self.authority_type,
            "gesture_id": gs.gesture_id.value if gs else GestureID.IDLE.value,
            "target_relation": gs.target_relation if gs else "ego",
            "target_lane_id": gs.target_lane_id if gs else None,
            "onset_time": gs.onset_time if gs else None,
            "duration": gs.duration if gs else None,
            "role_name": self.role_name,
            "blueprint_id": self._actor_blueprint_id,
            "skeleton_control": bool(self._skeleton_ok),
            "custom_asset": bool(getattr(self._caps, "custom_asset_walker", False)),
            "debug_visuals": bool(self.use_debug_visuals or self._using_fallback),
            "actor_id": getattr(self._actor, "id", None) if self._actor else None,
            "hand_prop": self.hand_prop,
            "hand_prop_blueprint_id": self._hand_prop_blueprint_id,
            "hand_prop_actor_id": getattr(self._hand_prop_actor, "id", None)
            if self._hand_prop_actor else None,
            "hand_prop_debug_paddle": bool(self._hand_prop_debug_paddle),
            "hand_prop_stop_plate": bool(getattr(self, "_hand_prop_stop_plate", False)),
            "gesture_render_checks_performed": self._gesture_render_checks_performed,
            "gesture_render_checks_passed": self._gesture_render_checks_passed,
            "gesture_render_checks_skipped_off_screen": (
                self._gesture_render_checks_skipped_off_screen
            ),
            "setup_errors": list(self._setup_errors),
        }

    def get_setup_errors(self) -> list[str]:
        return list(self._setup_errors)

    def verify_gesture_rendered(
        self,
        timestamp: float,
        *,
        in_camera_frustum: Optional[bool],
        unavailable_reason: Optional[str] = None,
    ) -> Optional[str]:
        """Verify a pose-defined arm bone rotated, or fail closed if unavailable."""
        gs = self._current_gesture
        if (
            self._actor is None
            or not self._skeleton_ok
            or gs is None
            or gs.gesture_id is GestureID.IDLE
            or timestamp < gs.onset_time + self._GESTURE_VERIFY_DELAY_S
            or (gs.duration is not None and timestamp > gs.onset_time + gs.duration)
        ):
            return None
        if unavailable_reason is not None:
            return self._gesture_render_unavailable(unavailable_reason)
        if in_camera_frustum is False:
            self._gesture_render_checks_skipped_off_screen += 1
            return None
        if in_camera_frustum is not True:
            return self._gesture_render_unavailable("camera frustum result missing")
        if (
            self._last_gesture_verify_at is not None
            and timestamp - self._last_gesture_verify_at < self._GESTURE_VERIFY_PERIOD_S
        ):
            return None
        self._last_gesture_verify_at = timestamp
        self._gesture_render_checks_performed += 1
        try:
            probe = self._gesture_engine.gesture_render_probe(self._actor, gs.gesture_id)
        except Exception as exc:
            return self._gesture_render_unavailable(
                f"probe computation failed: {exc}"
            )
        if probe is None:
            return self._gesture_render_unavailable(
                f"missing probe for {gs.gesture_id.value}"
            )
        bone_name, threshold = probe
        idle = self._idle_bone_rotations.get(bone_name)
        if idle is None:
            return self._gesture_render_unavailable(
                f"missing idle rotation for probe bone {bone_name}"
            )
        try:
            current = self._bone_rotation(bone_name)
        except Exception as exc:
            return self._gesture_render_unavailable(f"bone read failed: {exc}")
        rotated = math.sqrt(
            sum(self._angle_delta(now, base) ** 2 for base, now in zip(idle, current))
        )
        if rotated >= threshold:
            self._gesture_render_checks_passed += 1
            return None
        detail = (
            f"{bone_name} rotated only {rotated:.1f} deg "
            f"(expected at least {threshold:.1f} deg)"
        )
        message = f"gesture not rendered: {detail}"
        if message not in self._setup_errors:
            self._setup_errors.append(message)
            log.error(message)
        return message

    def _gesture_render_unavailable(self, reason: str) -> str:
        message = f"gesture render check unavailable: {reason}"
        if message not in self._setup_errors:
            self._setup_errors.append(message)
            log.error(message)
        return message

    def get_actor(self) -> Optional[Any]:
        return self._actor

    def get_transform(self) -> Optional[Any]:
        if self._actor is None:
            return self.transform
        try:
            return self._actor.get_transform()
        except Exception:
            return self.transform

    # ============================================================ visuals
    def draw_debug(self) -> None:
        if self._actor is None:
            return
        try:
            carla = import_carla()
            tf = self.get_transform()
            if tf is None:
                return
            label_loc = carla.Location(
                x=tf.location.x, y=tf.location.y, z=tf.location.z + 2.2
            )
            gid = self._current_gesture.gesture_id.value if self._current_gesture else "IDLE"
            draw_gesture_label(self.world, label_loc, gid, life_time=0.2)

            if self._current_gesture is not None and self._current_gesture.target_relation == "ego":
                # caller-supplied ego location is unknown here; arrow is best-effort
                # along officer forward vector as a hint for "active authority".
                fwd = tf.get_forward_vector()
                dst = carla.Location(
                    x=tf.location.x + fwd.x * 5.0,
                    y=tf.location.y + fwd.y * 5.0,
                    z=tf.location.z + 1.2,
                )
                src = carla.Location(
                    x=tf.location.x, y=tf.location.y, z=tf.location.z + 1.2
                )
                draw_authority_arrow(self.world, src, dst, life_time=0.2)

            if self._current_gesture is not None and self._current_gesture.target_lane_id is not None:
                fwd = tf.get_forward_vector()
                dst = carla.Location(
                    x=tf.location.x + fwd.x * 8.0,
                    y=tf.location.y + fwd.y * 8.0,
                    z=tf.location.z + 0.1,
                )
                src = carla.Location(
                    x=tf.location.x, y=tf.location.y, z=tf.location.z + 0.1
                )
                draw_target_lane_line(self.world, src, dst, life_time=0.2)
        except Exception as e:
            log.debug("draw_debug failed: %s", e)

    def freeze_pose(self) -> None:
        """Snapshot the current animation pose and display it (stops looping anim)."""
        if self._actor is None:
            return
        try:
            if hasattr(self._actor, "get_pose_from_animation"):
                self._actor.get_pose_from_animation()
            if hasattr(self._actor, "show_pose"):
                self._actor.show_pose()
            elif hasattr(self._actor, "blend_pose"):
                self._actor.blend_pose(1.0)
        except Exception as e:
            log.warning("freeze_pose failed: %s", e)

    def reset_pose(self) -> None:
        """Revert to the underlying animation (cancel any frozen pose)."""
        if self._actor is None:
            return
        try:
            if hasattr(self._actor, "hide_pose"):
                self._actor.hide_pose()
            elif hasattr(self._actor, "blend_pose"):
                self._actor.blend_pose(0.0)
        except Exception as e:
            log.warning("reset_pose failed: %s", e)

    # ============================================================ helpers
    def _world_time(self) -> float:
        try:
            snap = self.world.get_snapshot()
            return float(snap.timestamp.elapsed_seconds)
        except Exception:
            return 0.0

    @staticmethod
    def _angle_delta(value: float, baseline: float) -> float:
        return (float(value) - float(baseline) + 180.0) % 360.0 - 180.0

    def _bone_rotation(self, bone_name: str) -> tuple[float, float, float]:
        if self._actor is None or not bone_name:
            raise RuntimeError("gesture actor or probe bone missing")
        for bone in self._actor.get_bones().bone_transforms:
            if bone.name == bone_name:
                rotation = bone.relative.rotation
                return (
                    float(rotation.pitch),
                    float(rotation.yaw),
                    float(rotation.roll),
                )
        raise RuntimeError(f"probe bone {bone_name} not returned by actor")

    def _snapshot_idle_bones(self) -> None:
        if self._actor is None:
            return
        try:
            self._idle_bone_rotations = {
                bone.name: (
                    float(bone.relative.rotation.pitch),
                    float(bone.relative.rotation.yaw),
                    float(bone.relative.rotation.roll),
                )
                for bone in self._actor.get_bones().bone_transforms
            }
        except Exception as exc:
            log.debug("idle bone snapshot failed: %s", exc)

    def _apply_body_orientation(self, gesture_id: GestureID) -> None:
        """Rotate in place for the canonical facing of the active signal."""
        if (
            not self.fixed_location
            or self._actor is None
            or gesture_id is not GestureID.PROCEED
        ):
            return
        base = self._base_transform or self.transform
        carla = import_carla()
        try:
            current = self._actor.get_transform()
        except Exception as e:
            log.debug("body orientation read failed: %s", e)
            return
        dx = current.location.x - base.location.x
        dy = current.location.y - base.location.y
        dz = current.location.z - base.location.z
        if dx * dx + dy * dy > 25.0 or abs(dz) > 5.0:
            # CARLA may briefly report an uninitialized walker transform right
            # after spawn. Wait until it settles instead of teleporting it.
            return
        tf = carla.Transform(
            carla.Location(
                x=current.location.x,
                y=current.location.y,
                z=current.location.z,
            ),
            carla.Rotation(
                pitch=current.rotation.pitch,
                yaw=base.rotation.yaw + self._PROCEED_BODY_YAW_OFFSET_DEG,
                roll=current.rotation.roll,
            ),
        )
        try:
            self._actor.set_transform(tf)
        except Exception as e:
            log.debug("body orientation update failed: %s", e)

    def _safe_set_attribute(self, bp: Any, key: str, value: str) -> None:
        try:
            if hasattr(bp, "has_attribute") and bp.has_attribute(key):
                bp.set_attribute(key, value)
        except Exception as e:
            log.debug("set_attribute(%s=%s) failed: %s", key, value, e)

    def _try_spawn_with_z_lift(self, bp: Any, transform: Any) -> Optional[Any]:
        carla = import_carla()
        try:
            fwd = transform.get_forward_vector()
            right = transform.get_right_vector()
        except Exception:
            fwd = type("F", (), {"x": 1.0, "y": 0.0})()
            right = type("R", (), {"x": 0.0, "y": 1.0})()
        offsets = (
            (0.0, 0.0),
            (0.0, -0.6),
            (0.0, 0.6),
            (-1.0, 0.0),
            (1.0, 0.0),
            (-1.0, -0.6),
            (1.0, 0.6),
            (0.0, -1.2),
            (0.0, 1.2),
        )
        z_lifts = tuple(dict.fromkeys((*self._SPAWN_Z_RETRIES_M, 1.5, 2.0)))
        import os as _os
        if _os.environ.get("MARSHAL_C2_GROUND_SNAP") == "1":
            # Contribution-2 capture: place the walker centre on the projected ground (+0.95 m half-height).
            # A spawn z at road level makes the walker fall through the map in some towns (seen in Town01).
            try:
                gp = self.world.ground_projection(
                    carla.Location(transform.location.x, transform.location.y, transform.location.z + 5.0), 30.0)
                if gp is not None:
                    transform = carla.Transform(
                        carla.Location(transform.location.x, transform.location.y, gp.location.z + 0.95),
                        transform.rotation)
                    z_lifts = (0.0, 0.2, 0.5)
            except Exception as e:  # noqa: BLE001
                log.debug("ground projection failed: %s", e)
        for forward_offset, lateral_offset in offsets:
            base_x = (
                transform.location.x
                + fwd.x * forward_offset
                + right.x * lateral_offset
            )
            base_y = (
                transform.location.y
                + fwd.y * forward_offset
                + right.y * lateral_offset
            )
            for z_lift in z_lifts:
                try:
                    tf = carla.Transform(
                        carla.Location(
                            x=base_x,
                            y=base_y,
                            z=transform.location.z + z_lift,
                        ),
                        carla.Rotation(
                            pitch=transform.rotation.pitch,
                            yaw=transform.rotation.yaw,
                            roll=transform.rotation.roll,
                        ),
                    )
                    actor = self.world.try_spawn_actor(bp, tf)
                    if actor is not None:
                        self._base_transform = tf
                        if z_lift > 0 or forward_offset or lateral_offset:
                            log.info(
                                "Spawned officer with z-lift=%.2fm, forward=%.1fm, lateral=%.1fm",
                                z_lift,
                                forward_offset,
                                lateral_offset,
                            )
                        return actor
                except Exception as e:
                    log.debug("try_spawn_actor z_lift=%s raised: %s", z_lift, e)
        return None

    def _safe_destroy(self, actor: Any) -> None:
        try:
            actor.destroy()
        except Exception as e:
            log.debug("destroy(actor=%s) failed: %s", getattr(actor, "id", "?"), e)

    def _draw_fallback_label(self, gs: GestureState) -> None:
        try:
            carla = import_carla()
            tf = self.get_transform()
            if tf is None:
                return
            loc = carla.Location(
                x=tf.location.x, y=tf.location.y, z=tf.location.z + 2.4
            )
            draw_gesture_label(self.world, loc, f"OFFICER: {gs.gesture_id.value}", life_time=0.2)
        except Exception as e:
            log.debug("fallback label draw failed: %s", e)

    # -------------------------------------------------- hand-held prop
    def _spawn_hand_prop(self) -> None:
        """World-spawn the prop the officer holds in the right hand.

        It is placed roughly at the officer for one frame; :meth:`tick` then
        snaps it onto the ``crl_hand__R`` bone every frame. Physics is disabled
        so it does not topple between spawn and the first track.
        """
        carla = import_carla()
        try:
            bp = self.world.get_blueprint_library().find(self.hand_prop)
        except Exception as e:
            if not self._should_draw_debug_paddle():
                log.warning("Officer hand prop %r not found: %s", self.hand_prop, e)
                return
            try:
                bp = self.world.get_blueprint_library().find("static.prop.mesh")
                bp.set_attribute("mesh_path", self._STOP_PLATE_MESH)
                bp.set_attribute("scale", str(self._STOP_PLATE_SCALE))
            except Exception as e2:
                log.warning("Flagger hand prop %r not found and no STOP plate mesh: %s / %s",
                            self.hand_prop, e, e2)
                return
            # A static mesh can be neither moved nor attached after spawn, so the plate is spawned
            # at the raised hand once the STOP pose holds and destroyed when STOP ends (_track_hand_prop).
            self._hand_prop_stop_plate = True
            self._stop_plate_bp = bp
            self._hand_prop_blueprint_id = self._STOP_PLATE_MESH
            log.warning("Flagger hand prop %r not found: %s; using the stop-sign STOP plate mesh.",
                        self.hand_prop, e)
            return
        self._hand_prop_blueprint_id = getattr(bp, "id", self.hand_prop)
        tf = self.get_transform()
        spawn_tf = carla.Transform(
            carla.Location(tf.location.x, tf.location.y, tf.location.z + 1.2),
            carla.Rotation(yaw=tf.rotation.yaw),
        )
        try:
            actor = self.world.try_spawn_actor(bp, spawn_tf)
        except Exception as e:
            log.warning("Officer hand prop %s spawn raised: %s", self.hand_prop, e)
            return
        if actor is None:
            log.warning("Officer hand prop %s spawn returned None", self.hand_prop)
            return
        try:
            actor.set_simulate_physics(False)
        except Exception as e:
            log.debug("hand prop set_simulate_physics failed: %s", e)
        self._hand_prop_actor = actor
        self._aux_actors.append(actor)
        log.info("Officer hand prop %s spawned (id=%s)", self.hand_prop, actor.id)

    def _track_hand_prop(self, posed: bool = False) -> None:
        """Snap the hand prop onto the officer's right-hand bone this frame."""
        plate = getattr(self, "_hand_prop_stop_plate", False)
        if plate:
            gs = self._current_gesture
            if not (posed and gs is not None and gs.gesture_id is GestureID.STOP):
                self._plate_posed_ticks = 0
                if self._hand_prop_actor is not None:   # no SLOW face exists; not shown outside STOP
                    self._safe_destroy(self._hand_prop_actor)
                    self._hand_prop_actor = None
                return
            self._plate_posed_ticks = getattr(self, "_plate_posed_ticks", 0) + 1
            if self._hand_prop_actor is not None or self._plate_posed_ticks < 4:
                return                                  # spawn once the pose has settled (0.15 s)
        if (
            self._actor is None
            or (self._hand_prop_actor is None and not self._hand_prop_debug_paddle and not plate)
        ):
            return
        carla = import_carla()
        try:
            bones = self._actor.get_bones().bone_transforms
        except Exception as e:
            log.debug("get_bones for hand prop failed: %s", e)
            return
        for bt in bones:
            if bt.name != "crl_hand__R":
                continue
            w = bt.world
            loc = carla.Location(
                w.location.x, w.location.y, w.location.z + self.hand_prop_z_offset
            )
            try:
                o_yaw = self._actor.get_transform().rotation.yaw
            except Exception:
                o_yaw = 0.0
            # Absolute yaw (officer body facing) keeps the STOP face square to
            # the ego instead of spinning with the wrist joint.
            rot = carla.Rotation(0.0, o_yaw + self.hand_prop_yaw_offset, 0.0)
            if plate:
                rot.yaw += self._STOP_PLATE_YAW_DEG
                if getattr(self, "paddle", False):
                    # hold the plate just in front of the palm (toward the ego) so the hand does not cut it
                    import math as _m
                    loc = carla.Location(loc.x + self.paddle_forward_m * _m.cos(_m.radians(o_yaw)),
                                         loc.y + self.paddle_forward_m * _m.sin(_m.radians(o_yaw)),
                                         w.location.z + 0.12)   # plate centred on the raised palm
                try:
                    self._hand_prop_actor = self.world.try_spawn_actor(
                        self._stop_plate_bp, carla.Transform(loc, rot))
                except Exception as e:
                    log.debug("STOP plate spawn failed: %s", e)
                if self._hand_prop_actor is not None:
                    self._aux_actors.append(self._hand_prop_actor)
                return
            if self._hand_prop_actor is not None:
                try:
                    self._hand_prop_actor.set_transform(carla.Transform(loc, rot))
                except Exception as e:
                    log.debug("hand prop set_transform failed: %s", e)
            return

    def _should_draw_debug_paddle(self) -> bool:
        if getattr(self, "paddle", False):
            return True
        if str(self.authority_type).lower() != "flagger":
            return False
        prop = str(self.hand_prop or "").lower()
        return any(token in prop for token in ("stop", "slow", "paddle", "stopquad"))

    # -------------------------------------------------- optional aux actors
    def _spawn_cones_around_officer(self) -> None:
        cones = select_cone_blueprints(self.world)
        if not cones:
            log.info("No traffic-cone blueprints available; skipping cones.")
            return
        carla = import_carla()
        cone_bp = cones[0]
        # half-circle of 4 cones in front of the officer (relative offsets in meters)
        offsets = [(-1.5, -1.0), (-0.5, -1.5), (0.5, -1.5), (1.5, -1.0)]
        tf = self.transform
        try:
            fwd = tf.get_forward_vector()
            right_x, right_y = fwd.y, -fwd.x  # 2D perpendicular (right-hand)
        except Exception:
            fwd = type("F", (), {"x": 1.0, "y": 0.0})()
            right_x, right_y = 0.0, -1.0
        for rx, fy in offsets:
            cx = tf.location.x + right_x * rx + fwd.x * (-fy)
            cy = tf.location.y + right_y * rx + fwd.y * (-fy)
            cz = tf.location.z
            ctf = carla.Transform(carla.Location(x=cx, y=cy, z=cz), carla.Rotation())
            try:
                a = self.world.try_spawn_actor(cone_bp, ctf)
                if a is not None:
                    self._aux_actors.append(a)
            except Exception as e:
                log.debug("cone spawn failed: %s", e)

    def _spawn_police_vehicle_behind(self) -> None:
        vbp = select_police_vehicle_blueprint(self.world)
        if vbp is None:
            log.info("No police-like vehicle blueprint available; skipping.")
            return
        carla = import_carla()
        tf = self.transform
        try:
            fwd = tf.get_forward_vector()
        except Exception:
            fwd = type("F", (), {"x": 1.0, "y": 0.0})()
        vtf = carla.Transform(
            carla.Location(
                x=tf.location.x - fwd.x * 6.0,
                y=tf.location.y - fwd.y * 6.0,
                z=tf.location.z + 0.2,
            ),
            carla.Rotation(
                pitch=tf.rotation.pitch, yaw=tf.rotation.yaw, roll=tf.rotation.roll
            ),
        )
        try:
            a = self.world.try_spawn_actor(vbp, vtf)
            if a is not None:
                self._aux_actors.append(a)
        except Exception as e:
            log.debug("police vehicle spawn failed: %s", e)

    # convenience: optional warning prop ahead of officer
    def spawn_warning_props(self) -> None:
        props = select_warning_prop_blueprints(self.world)
        if not any(props.values()):
            return
        carla = import_carla()
        tf = self.transform
        try:
            fwd = tf.get_forward_vector()
        except Exception:
            fwd = type("F", (), {"x": 1.0, "y": 0.0})()
        # place each available prop at increasing forward distance
        for i, (_cat, bp) in enumerate(p for p in props.items() if p[1] is not None):
            d = 2.5 + i * 1.2
            ptf = carla.Transform(
                carla.Location(
                    x=tf.location.x + fwd.x * d,
                    y=tf.location.y + fwd.y * d,
                    z=tf.location.z,
                ),
                carla.Rotation(yaw=tf.rotation.yaw),
            )
            try:
                a = self.world.try_spawn_actor(bp, ptf)
                if a is not None:
                    self._aux_actors.append(a)
            except Exception as e:
                log.debug("warning prop spawn failed: %s", e)
