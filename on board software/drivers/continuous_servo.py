"""
drivers/continuous_servo.py - 360-degree continuous-rotation servo driver (J3).

Features:
- Speed command (-1.0 .. +1.0) mapped around calibrated `neutral_us` with `deadband_us`.
- Open-loop angle estimation by integrating calibrated deg/s speed over dt_s.
- Explicit `estimated_drifts = True` telemetry flag.
- Optional active-low endstop inputs (`j3_limit_min`, `j3_limit_max`) using
  internal PULL_UP (RP2350-E9 safe) that re-zero the estimated angle.
"""

import config
from hal.gpio import DigitalIn
from hal.pwm import PWMChannel


class ContinuousServo:
    """Drives a 360-deg continuous-rotation servo with estimated position tracking."""

    def __init__(self, name, pin_id, jcfg, limit_min_pin=None, limit_max_pin=None):
        self.name = name
        self.pin_id = pin_id
        self.jcfg = jcfg
        self._pwm = PWMChannel(
            pin_id,
            freq_hz=config.SERVO_PWM_FREQ_HZ,
            mode="ns",
            initial_duty=0,
            purpose="servo_" + name,
        )
        self._pwm.disable()

        self.attached = False
        self.current_us = int(jcfg["neutral_us"])
        self.commanded_speed = 0.0
        self.estimated_deg = float(jcfg.get("assumed_boot_deg", 0.0))
        self.estimated_drifts = True
        self.last_rezero_ms = 0

        self._limit_min = None
        self._limit_max = None
        if limit_min_pin is not None:
            self._limit_min = DigitalIn(
                limit_min_pin, pull=DigitalIn.PULL_UP, purpose="j3_limit_min"
            )
        if limit_max_pin is not None:
            self._limit_max = DigitalIn(
                limit_max_pin, pull=DigitalIn.PULL_UP, purpose="j3_limit_max"
            )

    def speed_to_dps(self, speed_norm):
        """Piecewise linear interpolation of `speed_table` -> angular velocity (deg/s)."""
        s = max(-1.0, min(1.0, float(speed_norm)))
        table = self.jcfg.get("speed_table", ((-1.0, -120.0), (0.0, 0.0), (1.0, 120.0)))
        if s <= table[0][0]:
            return float(table[0][1])
        for i in range(len(table) - 1):
            x0, y0 = table[i]
            x1, y1 = table[i + 1]
            if x0 <= s <= x1:
                if abs(x1 - x0) < 1e-6:
                    return float(y0)
                t = (s - x0) / (x1 - x0)
                return float(y0 + t * (y1 - y0))
        return float(table[-1][1])

    def dps_to_speed(self, dps):
        """Inverse lookup from desired deg/s to normalized speed [-1.0 .. +1.0]."""
        target = float(dps)
        table = self.jcfg.get("speed_table", ((-1.0, -120.0), (0.0, 0.0), (1.0, 120.0)))
        if target <= table[0][1]:
            return float(table[0][0])
        for i in range(len(table) - 1):
            x0, y0 = table[i]
            x1, y1 = table[i + 1]
            if y0 <= target <= y1:
                if abs(y1 - y0) < 1e-6:
                    return float(x0)
                t = (target - y0) / (y1 - y0)
                return float(x0 + t * (x1 - x0))
        return float(table[-1][0])

    def speed_to_us(self, speed_norm):
        """Map normalized speed [-1.0 .. +1.0] to pulse width (us) with deadband."""
        s = max(-1.0, min(1.0, float(speed_norm)))
        if self.jcfg.get("inverted", False):
            s = -s
        neutral = int(self.jcfg["neutral_us"])
        deadband = int(self.jcfg.get("deadband_us", 20))
        min_us = int(self.jcfg["min_us"])
        max_us = int(self.jcfg["max_us"])

        if abs(s) < 0.02:
            return neutral
        if s > 0.0:
            span = max(0, max_us - (neutral + deadband))
            return int(round(neutral + deadband + s * span))
        span = max(0, (neutral - deadband) - min_us)
        return int(round(neutral - deadband + s * span))

    def attach(self):
        """Enable 50 Hz PWM at neutral stop pulse."""
        neutral = int(self.jcfg["neutral_us"])
        self.current_us = neutral
        self.commanded_speed = 0.0
        self._pwm.attach(initial_duty=neutral * 1000)
        self.attached = True

    def write_speed(self, speed_norm, dt_s, now_ms=0):
        """
        Command normalized speed (-1.0..+1.0) and integrate estimated angle.
        Also checks optional physical endstops to re-zero and block past-limit motion.
        """
        s = max(-1.0, min(1.0, float(speed_norm)))

        min_hit, max_hit = self.read_limit_switches()
        if min_hit:
            self.estimated_deg = float(self.jcfg["min_deg"])
            self.last_rezero_ms = now_ms
            if s < 0.0:
                s = 0.0
        if max_hit:
            self.estimated_deg = float(self.jcfg["max_deg"])
            self.last_rezero_ms = now_ms
            if s > 0.0:
                s = 0.0

        us = self.speed_to_us(s)
        self.write_us(us, speed_hint=s, dt_s=dt_s)
        return s

    def write_us(self, target_us, speed_hint=None, dt_s=0.0):
        """Write pulse width (us) directly and integrate estimated angle."""
        pmin = int(self.jcfg.get("physical_min_us", 500))
        pmax = int(self.jcfg.get("physical_max_us", 2500))
        us = max(pmin, min(pmax, int(round(target_us))))
        self.current_us = us

        if not self.attached:
            self._pwm.attach(initial_duty=us * 1000)
            self.attached = True
        else:
            self._pwm.set_duty_ns(us * 1000)

        if speed_hint is None:
            neutral = int(self.jcfg["neutral_us"])
            deadband = int(self.jcfg.get("deadband_us", 20))
            if abs(us - neutral) <= deadband:
                speed_hint = 0.0
            elif us > neutral:
                denom = max(1, int(self.jcfg["max_us"]) - (neutral + deadband))
                speed_hint = (us - (neutral + deadband)) / denom
            else:
                denom = max(1, (neutral - deadband) - int(self.jcfg["min_us"]))
                speed_hint = -((neutral - deadband) - us) / denom
            if self.jcfg.get("inverted", False):
                speed_hint = -speed_hint

        self.commanded_speed = max(-1.0, min(1.0, float(speed_hint)))
        if dt_s > 0.0:
            self.estimated_deg += self.speed_to_dps(self.commanded_speed) * dt_s
        return us

    def stop(self):
        """Command neutral pulse immediately."""
        self.commanded_speed = 0.0
        self.write_us(int(self.jcfg["neutral_us"]), speed_hint=0.0, dt_s=0.0)

    def detach(self):
        """Command neutral then disable PWM."""
        self.commanded_speed = 0.0
        self._pwm.disable()
        self.attached = False

    def rezero(self, angle_deg=0.0, now_ms=0):
        """Explicitly set J3 estimated angle (e.g. after homing or endstop)."""
        self.estimated_deg = float(angle_deg)
        self.last_rezero_ms = now_ms

    def read_limit_switches(self):
        """Return tuple `(min_triggered, max_triggered)`."""
        active_low = bool(self.jcfg.get("endstop_active_low", True))
        min_hit = False
        max_hit = False
        if self._limit_min is not None:
            v = self._limit_min.read()
            min_hit = (v == 0) if active_low else (v == 1)
        if self._limit_max is not None:
            v = self._limit_max.read()
            max_hit = (v == 0) if active_low else (v == 1)
        return min_hit, max_hit
