"""
drivers/pump.py - 12V vacuum pump MOSFET PWM driver (20 kHz, duty_u16) and
optional vacuum-release solenoid valve driver.

Enforces soft-start ramp, max continuous runtime + cooldown, and rolling
average duty-cycle limits.
"""

import config
from hal.gpio import DigitalOut
from hal.pwm import PWMChannel
from hal.timebase import ticks_add, ticks_diff


class VacuumPump:
    """Controls pump MOSFET PWM and optional release solenoid valve."""

    def __init__(self, pump_pin, valve_pin=None, valve_enabled=None):
        self._pwm = PWMChannel(
            pump_pin,
            freq_hz=config.PUMP_PWM_FREQ_HZ,
            mode="u16",
            initial_duty=0,
            purpose="vacuum_pump",
        )
        self._pwm.set_duty_u16(0)

        if valve_enabled is None:
            valve_enabled = config.HAS_RELEASE_VALVE
        self._valve = None
        if valve_enabled and valve_pin is not None:
            inactive = 0 if config.RELEASE_VALVE_ACTIVE_HIGH else 1
            self._valve = DigitalOut(valve_pin, initial=inactive, purpose="release_valve")

        self.target_duty = 0.0
        self.current_duty = 0.0
        self.valve_open = False

        # Runtime & cooldown accounting
        self._run_ms = 0
        self._cooldown_until_ms = 0
        self.in_cooldown = False

        # Rolling average duty estimator (exponential window approximation, zero alloc)
        self._avg_duty = 0.0

    def has_valve(self):
        """Return True if a release valve is actually configured and present."""
        return self._valve is not None

    def set_valve(self, open_valve):
        """Open or close the optional release solenoid valve."""
        self.valve_open = bool(open_valve)
        if self._valve is not None:
            if config.RELEASE_VALVE_ACTIVE_HIGH:
                self._valve.write(1 if self.valve_open else 0)
            else:
                self._valve.write(0 if self.valve_open else 1)

    def emergency_off(self):
        """Cut pump PWM to 0 immediately (never blocked by soft-start)."""
        self.target_duty = 0.0
        self.current_duty = 0.0
        self._pwm.set_duty_u16(0)
        self._run_ms = 0

    def reset_fault_state(self, now_ms):
        """Clear accumulated duty/run state after a fault; an active cooldown still holds."""
        self._avg_duty = 0.0
        self._run_ms = 0
        if ticks_diff(now_ms, self._cooldown_until_ms) >= 0:
            self.in_cooldown = False

    def update(self, requested_duty, dt_ms, now_ms):
        """
        Update pump PWM with soft-start ramp and duty/runtime safety checks.
        Returns `(applied_duty, fault_code)` where `fault_code` is None or string.
        """
        req = max(0.0, min(float(config.PUMP_MAX_DUTY), float(requested_duty)))
        if req > 0.0 and req < config.PUMP_MIN_EFFECTIVE_DUTY:
            req = config.PUMP_MIN_EFFECTIVE_DUTY

        # Cooldown check
        if self.in_cooldown:
            if ticks_diff(now_ms, self._cooldown_until_ms) < 0:
                req = 0.0
            else:
                self.in_cooldown = False
                self._run_ms = 0

        # Track continuous run duration
        if req > 0.0:
            self._run_ms += int(dt_ms)
            if self._run_ms >= config.PUMP_MAX_CONTINUOUS_RUN_MS:
                self.in_cooldown = True
                self._cooldown_until_ms = ticks_add(now_ms, config.PUMP_COOLDOWN_MS)
                req = 0.0
                self.emergency_off()
                return 0.0, "PUMP_MAX_RUNTIME"
        else:
            self._run_ms = max(0, self._run_ms - int(dt_ms) * 2)

        self.target_duty = req

        # Soft-start when ramping up; allow instant cut when ramping down
        if req > self.current_duty:
            max_step = config.PUMP_SOFT_START_RATE_PER_S * (dt_ms / 1000.0)
            self.current_duty = min(req, self.current_duty + max_step)
        else:
            self.current_duty = req

        u16 = int(round(self.current_duty * 65535.0))
        self._pwm.set_duty_u16(u16)

        # Rolling average duty check over PUMP_DUTY_WINDOW_MS
        alpha = min(1.0, float(dt_ms) / max(1000.0, float(config.PUMP_DUTY_WINDOW_MS)))
        self._avg_duty = (1.0 - alpha) * self._avg_duty + alpha * self.current_duty
        if self._avg_duty > config.PUMP_MAX_AVG_DUTY:
            self._avg_duty = 0.0  # clear the fault accumulator so recovery is possible
            self.emergency_off()
            return 0.0, "PUMP_AVG_DUTY_EXCEEDED"

        return self.current_duty, None

    def average_duty(self):
        return self._avg_duty

    def continuous_run_ms(self):
        return self._run_ms
