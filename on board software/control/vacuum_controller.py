"""
control/vacuum_controller.py - Closed-loop pressure regulation for the
positive-pressure (push-to-grip) pump, grip/release state tracking, seal-loss
detection, and timeout monitoring. ``vacuum`` names are kept for protocol
compatibility; the pump pushes air into a closed gripper, it does not suck.
"""

import config
from control.safety import SafetyGuard
from hal.timebase import ticks_add, ticks_diff


class VacuumController:
    """Closed-loop PI + hysteresis vacuum controller."""

    IDLE = "IDLE"
    SEEKING = "SEEKING"
    HOLDING = "HOLDING"
    RELEASING = "RELEASING"
    SEAL_LOST = "SEAL_LOST"

    def __init__(self, pump, safety=None):
        self.pump = pump
        self.safety = safety if safety is not None else SafetyGuard(config)

        self.grip_state = self.IDLE
        self.mode_closed_loop = False
        self.target_kpa = 0.0
        self.manual_duty = 0.0

        self._integral = 0.0
        self._seek_start_ms = 0
        self._seek_timeout_ms = config.VACUUM_DEFAULT_TIMEOUT_MS
        self._release_until_ms = 0

    def start_grip(self, target_kpa, timeout_ms, now_ms):
        """Begin closed-loop vacuum seeking/holding toward `target_kpa`."""
        ok, code, val = self.safety.validate_vacuum_target_kpa(target_kpa)
        if not ok:
            return False, code, val
        self.pump.set_valve(False)
        self.mode_closed_loop = True
        self.target_kpa = val
        self._integral = 0.0
        self._seek_start_ms = now_ms
        self._seek_timeout_ms = int(timeout_ms)
        self.grip_state = self.SEEKING
        return True, None, val

    def set_manual_duty(self, duty_0_to_1):
        """Open-loop manual pump duty (0.0 .. 1.0) subject to safety limits."""
        d = max(0.0, min(1.0, float(duty_0_to_1)))
        self.mode_closed_loop = False
        if d <= 0.0:
            self.manual_duty = 0.0
            self.grip_state = self.IDLE
            self.pump.set_valve(False)
        else:
            self.pump.set_valve(False)
            self.manual_duty = d
            self.grip_state = self.HOLDING

    def release(self, mode="vent", now_ms=0):
        """Stop pump and actuate optional solenoid valve ('vent' or 'pulse')."""
        self.mode_closed_loop = False
        self.target_kpa = 0.0
        self.manual_duty = 0.0
        self._integral = 0.0
        self.pump.emergency_off()
        if self.pump.has_valve():
            self.pump.set_valve(True)
            if mode == "pulse":
                self._release_until_ms = ticks_add(now_ms, config.RELEASE_PULSE_MS)
                self.grip_state = self.RELEASING
                return
        self.grip_state = self.IDLE

    def force_off(self):
        """Immediate safe shutdown of pump and valve."""
        self.mode_closed_loop = False
        self.target_kpa = 0.0
        self.manual_duty = 0.0
        self._integral = 0.0
        self.pump.emergency_off()
        self.pump.set_valve(False)
        self.grip_state = self.IDLE

    def update(self, measured_kpa, object_held, dt_ms, now_ms):
        """
        Execute one vacuum control step.
        Returns `(event_name, fault_code)` where `event_name` may notify
        'grip_acquired', 'grip_timeout', 'seal_lost', or None.
        """
        event = None

        if self.grip_state == self.RELEASING:
            if ticks_diff(now_ms, self._release_until_ms) >= 0:
                self.pump.set_valve(False)
                self.grip_state = self.IDLE
            _, fault = self.pump.update(0.0, dt_ms, now_ms)
            return None, fault

        if not self.mode_closed_loop:
            _, fault = self.pump.update(self.manual_duty, dt_ms, now_ms)
            return None, fault

        # Closed-loop PI with hysteresis deadband
        error = self.target_kpa - measured_kpa
        dt_s = dt_ms / 1000.0

        if self.grip_state == self.SEEKING:
            if error <= config.VACUUM_HYSTERESIS_KPA:
                self.grip_state = self.HOLDING
                event = "grip_acquired"
            elif ticks_diff(now_ms, self._seek_start_ms) >= self._seek_timeout_ms:
                event = "grip_timeout"
                self.force_off()
                return event, None

        elif self.grip_state == self.HOLDING:
            # Seal loss: load cell still sees the object but pressure fell. Stop
            # pushing at once; keep the valve closed so the object is not dropped.
            if object_held and error > config.VACUUM_SEAL_LOSS_MIN_DROP_KPA:
                self.force_off()
                self.grip_state = self.SEAL_LOST
                return "seal_lost", None

        # Hysteresis hold band: coast when above target + hysteresis/2
        if measured_kpa >= (self.target_kpa + 0.5 * config.VACUUM_HYSTERESIS_KPA):
            desired_duty = 0.0
        else:
            self._integral = max(
                0.0,
                min(config.PUMP_MAX_DUTY / max(1e-4, config.VACUUM_KI), self._integral + error * dt_s),
            )
            desired_duty = config.VACUUM_KP * error + config.VACUUM_KI * self._integral
            desired_duty = max(0.0, min(config.PUMP_MAX_DUTY, desired_duty))

        _, fault = self.pump.update(desired_duty, dt_ms, now_ms)
        return event, fault
