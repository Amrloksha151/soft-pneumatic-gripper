"""
control/controller.py - Central 50-100 Hz fixed-timestep robot controller.

Coordinates:
- StateMachine (BOOT -> IDLE -> AUTO | MANUAL -> FAULT | ESTOP)
- MotionPlanner + SafetyGuard + Servo drivers + VacuumController
- Sensor polling (pressure + load cell)
- Command queue for AUTO mode & offline `queue_sequence`
- Offline event ring buffer (50 entries) replayed upon client reconnect
- Hardware watchdog feeding ONLY when control loop tick finishes healthy
"""

import gc
import config
from logger import get_logger
from hal.board import free_memory_bytes, get_pin_id
from hal.wdt import Watchdog
from hal.timebase import ticks_add, ticks_diff, ticks_ms, ticks_us
from drivers.servo import PositionalServo
from drivers.continuous_servo import ContinuousServo
from drivers.pump import VacuumPump
from drivers.pressure_sensor import PressureSensor
from drivers.loadcell import LoadCell
from drivers.stubs import NullPump, NullSensor, NullServo
from control.state_machine import StateMachine
from control.safety import SafetyGuard
from control.motion_planner import MotionPlanner
from control.vacuum_controller import VacuumController

try:
    import asyncio
except ImportError:
    import uasyncio as asyncio


# Aliases kept for existing callers; tick helpers live in hal.timebase.
_ticks_ms = ticks_ms
_ticks_us = ticks_us
_ticks_diff = ticks_diff


class EventRingBuffer:
    """Fixed-capacity ring buffer of offline/lifecycle events."""

    def __init__(self, capacity=50):
        self.capacity = max(1, int(capacity))
        self._buf = []

    def push(self, event_type, payload, ts_ms):
        entry = {"event": event_type, "payload": payload, "ts": ts_ms}
        if len(self._buf) >= self.capacity:
            self._buf.pop(0)
        self._buf.append(entry)

    def drain(self):
        items = list(self._buf)
        self._buf.clear()
        return items

    def __len__(self):
        return len(self._buf)


class RobotController:
    """Main real-time controller coordinating actuators, sensors, and queues."""

    def __init__(self):
        self.log = get_logger()
        self.boot_ms = _ticks_ms()
        self.safety = SafetyGuard(config)
        self.fsm = StateMachine()
        self.planner = MotionPlanner(self.safety, config)

        # Subsystem flags ------------------------------------------------------
        # A disabled subsystem is replaced with a no-op stub rather than being
        # skipped entirely. That keeps the control loop, telemetry and command
        # handlers running unchanged while touching no absent hardware.
        self.actuation_enabled = config.subsystem_enabled("actuation")
        self.servos_enabled = config.subsystem_enabled("actuation", "servos")
        self.pump_enabled = config.subsystem_enabled("actuation", "pump")
        self.valve_enabled = config.subsystem_enabled("actuation", "valve")
        self.sensing_enabled = config.subsystem_enabled("sensing")
        self.pressure_enabled = config.subsystem_enabled("sensing", "pressure")
        self.loadcell_enabled = config.subsystem_enabled("sensing", "loadcell")

        # Safe boot hardware init: pump OFF first, servos detached -------------
        if self.pump_enabled:
            pump_pin = get_pin_id("pump_pwm")
            valve_pin = get_pin_id("release_valve", required=False) if self.valve_enabled else None
            self.pump = VacuumPump(pump_pin, valve_pin, valve_enabled=self.valve_enabled)
            self.pump.emergency_off()
        else:
            self.pump = NullPump()
        self.vacuum = VacuumController(self.pump, self.safety)

        self.servos = {}
        for j in config.JOINT_NAMES:
            jcfg = config.JOINTS[j]
            if not self.servos_enabled:
                self.servos[j] = NullServo(j, jcfg)
                continue
            pin_id = get_pin_id(jcfg["pin_key"])
            if jcfg["kind"] == "positional":
                self.servos[j] = PositionalServo(j, pin_id, jcfg)
            else:
                lmin = get_pin_id("j3_limit_min", required=False)
                lmax = get_pin_id("j3_limit_max", required=False)
                self.servos[j] = ContinuousServo(j, pin_id, jcfg, lmin, lmax)

        # Sensing --------------------------------------------------------------
        self.pressure_sensor = PressureSensor() if self.pressure_enabled else NullSensor()
        self.loadcell = LoadCell() if self.loadcell_enabled else NullSensor()

        # Safety hardware watchdog (configurable) ------------------------------
        wdt_enabled = config.WDT_ENABLED and config.subsystem_enabled("system", "watchdog")
        self.wdt = Watchdog(config.WDT_TIMEOUT_MS, enabled=wdt_enabled)

        # Auto queue and active command tracking
        self._queue = []
        self._active_cmd = None
        self._wait_until_ms = 0
        self._ramping_to_halt = False

        # Connectivity / deadman / offline tracking
        self.client_connected = False
        self.any_client_connected = False
        self.last_manual_rx_ms = _ticks_ms()
        self.last_heartbeat_ms = _ticks_ms()
        self.camera_url = config.CAMERA_STREAM_URL
        self.wifi_rssi = 0
        self.events = EventRingBuffer(config.OFFLINE_EVENT_RING_SIZE)
        self._event_listeners = []

        # Static subsystem snapshot (computed once; safe to share in telemetry)
        self._subsystem_status = self.subsystem_status()

        # Preallocated telemetry snapshot dictionary
        self.telemetry = {
            "mode": "NONE",
            "state": self.fsm.state,
            "joints": {j: self.planner.pos[j] for j in config.JOINT_NAMES},
            "targets": {j: self.planner.pos[j] for j in config.JOINT_NAMES},
            "j3_estimated": True,
            "j3_drifts": True,
            "vacuum_kpa": 0.0,
            "vacuum_target_kpa": 0.0,
            "pump_duty": 0.0,
            "load_kg": 0.0,
            "grip_state": self.vacuum.grip_state,
            "object_held": False,
            "fault_code": None,
            "fault_msg": "",
            "queue_len": 0,
            "wifi_rssi": 0,
            "camera_url": self.camera_url,
            "uptime_ms": 0,
            "free_mem": 0,
            "subsystems": self._subsystem_status,
        }

        self._gc_counter = 0

    def add_event_listener(self, cb):
        """Register async/sync callback `cb(event_type, payload, ts_ms)`."""
        self._event_listeners.append(cb)

    def _emit_event(self, event_type, payload):
        ts = self.uptime_ms()
        if not self.any_client_connected:
            self.events.push(event_type, payload, ts)
        for cb in self._event_listeners:
            try:
                cb(event_type, payload, ts)
            except Exception:
                pass

    def uptime_ms(self):
        return max(0, _ticks_diff(_ticks_ms(), self.boot_ms))

    def subsystem_status(self):
        """Return a snapshot of which subsystems/components are active.

        Useful over telemetry and for host-side tests to confirm that toggling
        config.SUBSYSTEMS took effect as expected.
        """
        return {
            "actuation": self.actuation_enabled,
            "servos": self.servos_enabled,
            "pump": self.pump_enabled,
            "valve": self.valve_enabled and self.pump.has_valve(),
            "sensing": self.sensing_enabled,
            "pressure": self.pressure_enabled,
            "loadcell": self.loadcell_enabled,
        }

    async def startup_attach_sequence(self):
        """Optionally attach servos one joint at a time at assumed boot pose."""
        if config.SEQUENTIAL_ATTACH_ENABLED and self.servos_enabled:
            for j in config.JOINT_NAMES:
                drv = self.servos[j]
                if hasattr(drv, "attach"):
                    drv.attach()
                await asyncio.sleep_ms(config.SEQUENTIAL_ATTACH_DELAY_MS)
        self.fsm.mark_boot_complete()
        self.log.info(
            "CTRL",
            "Boot complete -> IDLE (loadcell=%s, subsystems=%s)"
            % (self.loadcell.backend_name(), self.subsystem_status()),
        )

    # ------------------------------------------------------------------
    # External Command Handlers (validated via SafetyGuard)
    # ------------------------------------------------------------------
    def _freeze_pose(self):
        """Freeze motion intent and align the planner with the physical pose."""
        self.planner.halt_immediately()
        for j, drv in self.servos.items():
            if config.JOINTS[j]["kind"] == "continuous":
                self.planner.pos[j] = drv.estimated_deg
            else:
                self.planner.pos[j] = drv.us_to_deg(drv.current_us)
        self._ramping_to_halt = False

    def estop(self, reason="ESTOP command"):
        self.fsm.trigger_estop(reason)
        self._queue.clear()
        self._active_cmd = None
        self._freeze_pose()
        self.vacuum.force_off()
        for j, drv in self.servos.items():
            if config.ESTOP_HOLD_POSITION:
                if config.JOINTS[j]["kind"] == "continuous":
                    drv.stop()
                else:
                    drv.write_us(drv.current_us)
            else:
                drv.detach()
        self._emit_event("estop", {"reason": reason})
        self.log.error("CTRL", "ESTOP triggered: " + str(reason))

    def trigger_fault(self, code, message):
        changed = self.fsm.trigger_fault(code, message)
        self._queue.clear()
        self._active_cmd = None
        self._freeze_pose()
        self.vacuum.force_off()
        for j, drv in self.servos.items():
            if config.JOINTS[j]["kind"] == "continuous":
                drv.stop()
            else:
                drv.detach()
        if changed:
            self._emit_event("fault", {"code": code, "message": message})
            self.log.error("CTRL", "FAULT [%s]: %s" % (code, message))

    def reset_fault(self):
        ok, code, msg = self.fsm.reset(motion_stopped=not self.planner.is_moving())
        if not ok:
            return False, code, msg
        if hasattr(self.pump, "reset_fault_state"):
            self.pump.reset_fault_state(_ticks_ms())
        self.planner.j3_continuous_ms = 0
        for j in config.JOINT_NAMES:
            drv = self.servos[j]
            if hasattr(drv, "attach"):
                drv.attach()  # attach at the current pulse / estimated pose; no writes
        self._emit_event("reset", {"state": self.fsm.state})
        return True, None, msg

    def set_mode(self, target_mode):
        if target_mode != self.fsm.AUTO:
            self._queue.clear()
            self._active_cmd = None
        self.planner.clear_manual_inputs()
        ok, code, msg = self.fsm.request_mode(target_mode, motion_stopped=not self.planner.is_moving())
        if ok:
            self.last_manual_rx_ms = _ticks_ms()
            self.last_heartbeat_ms = _ticks_ms()
            if code == "RAMPING_TO_HALT":
                self._ramping_to_halt = True
                return True, None, msg
        return ok, code, msg

    def on_client_link_lost(self):
        """Handle TCP disconnect according to active mode (Section 12 matrix)."""
        self.client_connected = False
        if self.fsm.state == self.fsm.MANUAL:
            self.log.warn("CTRL", "MANUAL link lost -> controlled stop")
            self._ramping_to_halt = True
            self.planner.clear_manual_inputs()
            # Release or hold vacuum per config? Safe default: keep pump safe via vacuum controller
        elif self.fsm.state == self.fsm.AUTO:
            self.log.info("CTRL", "AUTO link lost -> continuing offline queue")

    def enqueue_auto_command(self, cmd_id, cmd_name, payload):
        """Validate and enqueue an AUTO command."""
        if self.fsm.state != self.fsm.AUTO:
            return False, "WRONG_MODE", "Command requires AUTO mode"
        if len(self._queue) >= config.AUTO_QUEUE_MAX_LEN:
            return False, "QUEUE_FULL", "AUTO command queue full"

        cur_pose = self._projected_queue_pose()
        if cmd_name in ("move_abs", "move_multi"):
            ok, code, cleaned = self.safety.validate_move_abs(payload)
            if not ok:
                return False, code, cleaned
            self._queue.append({"id": cmd_id, "cmd": cmd_name, "payload": cleaned})
        elif cmd_name == "move_rel":
            ok, code, cleaned = self.safety.validate_move_rel(payload, cur_pose)
            if not ok:
                return False, code, cleaned
            self._queue.append({"id": cmd_id, "cmd": "move_multi", "payload": cleaned})
        elif cmd_name == "grip":
            ok, code, cleaned = self.safety.validate_grip_payload(payload)
            if not ok:
                return False, code, cleaned
            self._queue.append({"id": cmd_id, "cmd": "grip", "payload": cleaned})
        elif cmd_name == "release":
            ok, code, cleaned = self.safety.validate_release_payload(payload)
            if not ok:
                return False, code, cleaned
            self._queue.append({"id": cmd_id, "cmd": "release", "payload": cleaned})
        elif cmd_name == "home":
            targets = {j: config.JOINTS[j]["home_deg"] for j in config.JOINT_NAMES}
            self._queue.append({"id": cmd_id, "cmd": "move_multi", "payload": {"targets": targets, "speed_scale": 0.7}})
        elif cmd_name == "set_speed_profile":
            ok, code, scale = self.safety.validate_speed_scale(
                payload.get("speed_scale") if isinstance(payload, dict) else None
            )
            if not ok:
                return False, code, scale
            self.planner.auto_speed_scale = scale
        elif cmd_name == "queue_sequence":
            steps = payload.get("steps") if isinstance(payload, dict) else None
            ok, code, validated = self.safety.validate_sequence(steps, cur_pose)
            if not ok:
                return False, code, validated
            if len(self._queue) + len(validated) > config.AUTO_QUEUE_MAX_LEN:
                return False, "QUEUE_FULL", "Not enough space in AUTO queue for sequence"
            for idx, item in enumerate(validated):
                sub_id = "%s:%d" % (str(cmd_id), idx)
                if item["cmd"] == "home":
                    targets = {j: config.JOINTS[j]["home_deg"] for j in config.JOINT_NAMES}
                    self._queue.append({"id": sub_id, "cmd": "move_multi", "payload": {"targets": targets, "speed_scale": 0.7}})
                else:
                    self._queue.append({"id": sub_id, "cmd": item["cmd"], "payload": item["payload"]})
        else:
            return False, "UNKNOWN_CMD", "Unsupported AUTO command: " + str(cmd_name)

        return True, None, "Accepted"

    def _projected_queue_pose(self):
        pose = dict(self.planner.pos)
        if self._active_cmd and self._active_cmd["cmd"] in ("move_abs", "move_multi"):
            for j, v in self._active_cmd["payload"]["targets"].items():
                pose[j] = v
        for item in self._queue:
            if item["cmd"] in ("move_abs", "move_multi"):
                for j, v in item["payload"]["targets"].items():
                    pose[j] = v
        return pose

    def cancel_auto(self):
        self._queue.clear()
        self._active_cmd = None
        self.planner.cancel_auto_profiles()
        self._ramping_to_halt = True

    def handle_manual_jog(self, payload):
        if self.fsm.state != self.fsm.MANUAL:
            return False, "WRONG_MODE", "Jog requires MANUAL mode"
        ok, code, cleaned = self.safety.validate_manual_jog(payload)
        if not ok:
            return False, code, cleaned
        self.last_manual_rx_ms = _ticks_ms()
        self.planner.set_manual_jog(
            cleaned["joint"], cleaned["value"], cleaned["rate_scale"], cleaned["precision"]
        )
        return True, None, "OK"

    def handle_manual_vacuum(self, cmd, payload):
        if self.fsm.state != self.fsm.MANUAL:
            return False, "WRONG_MODE", "Vacuum manual command requires MANUAL mode"
        self.last_manual_rx_ms = _ticks_ms()
        if cmd == "vacuum_toggle":
            new_duty = 0.0 if self.pump.target_duty > 0.01 else config.PUMP_MAX_DUTY * 0.75
            self.vacuum.set_manual_duty(new_duty)
            return True, None, "Toggled"
        if isinstance(payload, dict):
            if "level" in payload:
                lvl = payload["level"]
                if not isinstance(lvl, (int, float)) or isinstance(lvl, bool) or lvl < 0 or lvl > 100:
                    return False, "OUT_OF_RANGE", "vacuum level must be 0..100"
                self.vacuum.set_manual_duty(float(lvl) / 100.0)
                return True, None, "OK"
            if "on" in payload:
                self.vacuum.set_manual_duty((config.PUMP_MAX_DUTY * 0.75) if payload["on"] else 0.0)
                return True, None, "OK"
        return False, "INVALID_PAYLOAD", "Expected level (0-100) or on (bool)"

    # ------------------------------------------------------------------
    # Fixed-Timestep 50-100 Hz Control Loop
    # ------------------------------------------------------------------
    async def run_control_loop(self):
        """Main cooperative real-time control loop."""
        period_us = config.CONTROL_LOOP_PERIOD_MS * 1000
        last_us = _ticks_us()

        while True:
            now_us = _ticks_us()
            dt_us = _ticks_diff(now_us, last_us)
            if dt_us < period_us:
                rem_ms = max(1, (period_us - dt_us) // 1000)
                await asyncio.sleep_ms(rem_ms)
                continue

            last_us = now_us
            dt_ms = min(100, max(1, dt_us // 1000))
            dt_s = dt_ms / 1000.0
            now_ms = _ticks_ms()

            self._step_once(dt_ms, dt_s, now_ms)

            # Feed WDT only if tick completed cleanly
            self.wdt.feed()

            # Safe periodic GC outside servo pulse calculation
            self._gc_counter += 1
            if self._gc_counter >= config.CONTROL_LOOP_HZ * 2:
                self._gc_counter = 0
                gc.collect()

    def _step_once(self, dt_ms, dt_s, now_ms):
        # 1. Non-blocking sensor polling
        vac_kpa, vac_stale = self.pressure_sensor.poll(now_ms)
        load_kg, load_stale = self.loadcell.poll(now_ms)
        pressure_required = (
            self.pump.current_duty > 0.01
            or self.vacuum.mode_closed_loop
            or self.loadcell.object_detected()
        )

        # 2. Sensor & load safety gate
        if self.fsm.is_operational():
            fcode, fmsg = self.safety.check_sensors_and_vacuum(
                vac_kpa, vac_stale, load_kg, load_stale, pressure_required
            )
            if fcode is not None:
                self.trigger_fault(fcode, fmsg)
                self._update_telemetry(vac_kpa, load_kg, now_ms)
                return

        # 3. Vacuum control update
        if self.fsm.is_operational():
            vevent, vfault = self.vacuum.update(
                vac_kpa, self.loadcell.object_detected(), dt_ms, now_ms
            )
            if vfault is not None:
                self.trigger_fault(vfault, "Pump safety limit exceeded: " + vfault)
                self._update_telemetry(vac_kpa, load_kg, now_ms)
                return
            if vevent is not None:
                self._emit_event(vevent, {"vacuum_kpa": vac_kpa, "load_kg": load_kg})
                if self._active_cmd and self._active_cmd["cmd"] == "grip":
                    cid = self._active_cmd["id"]
                    self._active_cmd = None
                    self._emit_event(
                        "cmd_done" if vevent == "grip_acquired" else "cmd_failed",
                        {"id": cid, "reason": vevent},
                    )

        # 4. Mode-specific motion stepping
        if self._ramping_to_halt:
            moving = self.planner.step_ramp_to_halt(dt_s)
            if not moving:
                self._ramping_to_halt = False
                self.fsm.complete_pending_mode(motion_stopped=True)
        elif self.fsm.state == self.fsm.MANUAL:
            # Deadman heartbeat check
            if _ticks_diff(now_ms, self.last_manual_rx_ms) > config.MANUAL_DEADMAN_MS:
                self.planner.step_ramp_to_halt(dt_s)
            else:
                self.planner.step_manual(dt_s)
        elif self.fsm.state == self.fsm.AUTO:
            self._step_auto_queue(dt_s, now_ms)
        else:
            # BOOT, IDLE, FAULT, ESTOP: no motion
            self.planner.step_ramp_to_halt(dt_s)

        # 5. Actuate servos through SafetyGuard slew limiter
        if self.fsm.is_operational():
            self._write_servos(dt_ms, dt_s, now_ms)

        # 6. Update preallocated telemetry snapshot
        self._update_telemetry(vac_kpa, load_kg, now_ms)

    def _step_auto_queue(self, dt_s, now_ms):
        if self._active_cmd is None:
            if self._queue:
                self._active_cmd = self._queue.pop(0)
                cmd = self._active_cmd["cmd"]
                pl = self._active_cmd["payload"]
                if cmd in ("move_abs", "move_multi"):
                    sync = (cmd == "move_multi")
                    self.planner.start_multi_move(
                        pl["targets"], speed_scale=pl.get("speed_scale", 1.0), synchronize=sync
                    )
                elif cmd == "grip":
                    self.vacuum.start_grip(
                        pl["target_vacuum_kpa"], pl["timeout_ms"], now_ms
                    )
                elif cmd == "release":
                    self.vacuum.release(pl["mode"], now_ms)
                    if pl["mode"] == "vent" or not self.pump.has_valve():
                        cid = self._active_cmd["id"]
                        self._active_cmd = None
                        self._emit_event("cmd_done", {"id": cid})
                elif cmd == "wait":
                    self._wait_until_ms = ticks_add(now_ms, pl["ms"])
            else:
                # Queue empty: apply OFFLINE_POLICY if disconnected
                if not self.any_client_connected and config.OFFLINE_POLICY == "park":
                    park = config.OFFLINE_SAFE_PARK_POSE
                    dist = sum(abs(self.planner.pos[j] - park[j]) for j in park)
                    if dist > 1.0 and not self.planner.is_moving():
                        self.planner.start_multi_move(park, speed_scale=0.5, synchronize=True)
                    elif dist <= 1.0 and config.OFFLINE_SAFE_RELEASE_ZONE:
                        self.vacuum.release("vent", now_ms)
                self.planner.step_auto(dt_s)
                return

        if self._active_cmd is None:
            return

        cmd = self._active_cmd["cmd"]
        if cmd in ("move_abs", "move_multi"):
            moving = self.planner.step_auto(dt_s)
            if not moving:
                cid = self._active_cmd["id"]
                self._active_cmd = None
                self._emit_event("cmd_done", {"id": cid})
        elif cmd == "release":
            if self.vacuum.grip_state != VacuumController.RELEASING:
                cid = self._active_cmd["id"]
                self._active_cmd = None
                self._emit_event("cmd_done", {"id": cid})
        elif cmd == "wait":
            if _ticks_diff(now_ms, self._wait_until_ms) >= 0:
                cid = self._active_cmd["id"]
                self._active_cmd = None
                self._emit_event("cmd_done", {"id": cid})

    def _write_servos(self, dt_ms, dt_s, now_ms):
        for j in config.JOINT_NAMES:
            jcfg = config.JOINTS[j]
            drv = self.servos[j]
            if jcfg["kind"] == "positional":
                desired_us = drv.deg_to_us(self.planner.pos[j])
                safe_us = self.safety.clamp_pulse_slew(j, drv.current_us, desired_us)
                drv.write_us(safe_us)
            else:
                # J3 continuous servo: velocity -> normalized speed [-1..+1]
                speed_norm = drv.dps_to_speed(self.planner.vel[j])
                if abs(speed_norm) > 0.02:
                    self.planner.j3_continuous_ms += dt_ms
                else:
                    self.planner.j3_continuous_ms = 0

                safe_speed, j3_fault = self.safety.enforce_j3_limits(
                    drv.estimated_deg, speed_norm, self.planner.j3_continuous_ms
                )
                if j3_fault is not None:
                    self.trigger_fault(j3_fault, "J3 continuous run limit exceeded without re-zero")
                    return
                drv.write_speed(safe_speed, dt_s, now_ms)
                self.planner.pos[j] = drv.estimated_deg

    def _update_telemetry(self, vac_kpa, load_kg, now_ms):
        t = self.telemetry
        t["mode"] = self.fsm.mode_name()
        t["state"] = self.fsm.state
        for j in config.JOINT_NAMES:
            t["joints"][j] = round(self.planner.pos[j], 2)
            t["targets"][j] = round(self.planner._prof[j]["target"] if self.planner._prof[j]["active"] else self.planner.pos[j], 2)
        t["vacuum_kpa"] = round(vac_kpa, 2)
        t["vacuum_target_kpa"] = round(self.vacuum.target_kpa, 2)
        t["pump_duty"] = round(self.pump.current_duty, 3)
        t["load_kg"] = round(load_kg, 3)
        t["grip_state"] = self.vacuum.grip_state
        t["object_held"] = self.loadcell.object_detected()
        t["fault_code"] = self.fsm.fault_code
        t["fault_msg"] = self.fsm.fault_message
        t["queue_len"] = len(self._queue) + (1 if self._active_cmd else 0)
        t["wifi_rssi"] = self.wifi_rssi
        t["camera_url"] = self.camera_url
        t["uptime_ms"] = self.uptime_ms()
        t["free_mem"] = free_memory_bytes()
