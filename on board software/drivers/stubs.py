"""
drivers/stubs.py - No-op hardware stubs used when a subsystem/component is
disabled via ``config.SUBSYSTEMS``.

Each stub mirrors the public interface of its real counterpart so the control
loop, safety guard, and telemetry code can run unchanged without touching
absent hardware. All I/O methods are safe no-ops and readings return neutral
defaults that never trigger safety faults.
"""

import config


class NullPump:
    """No-op vacuum pump + release valve. Reports zero duty, never faults."""

    def __init__(self):
        self.target_duty = 0.0
        self.current_duty = 0.0
        self.valve_open = False
        self.in_cooldown = False

    def set_valve(self, open_valve):
        self.valve_open = bool(open_valve)

    def has_valve(self):
        """A disabled pump never has a usable valve."""
        return False

    def emergency_off(self):
        """Immediate safe shutdown (no hardware touched)."""
        self.target_duty = 0.0
        self.current_duty = 0.0
        self.valve_open = False
        self.in_cooldown = False

    def update(self, requested_duty, dt_ms, now_ms):
        """Accept a duty request but produce no PWM output."""
        self.target_duty = 0.0
        self.current_duty = 0.0
        return 0.0, None

    def average_duty(self):
        return 0.0

    def continuous_run_ms(self):
        return 0


class NullSensor:
    """No-op sensor. Poll returns zeroed readings that never trigger faults."""

    def __init__(self):
        self.last_raw = 0.0
        self.last_kpa = 0.0
        self.last_kg = 0.0
        self.last_sample_ms = 0

    def backend_name(self):
        return "disabled"

    def poll(self, now_ms):
        """Return (value, is_stale). Never stale so safety checks stay idle."""
        self.last_sample_ms = now_ms
        return 0.0, False

    def object_detected(self):
        return False

    def is_overloaded(self):
        return False

    def read_raw_blocking(self, timeout_ms=250):
        return None


class NullServo:
    """No-op servo. Accepts all commands but produces no PWM output."""

    def __init__(self, name, jcfg):
        self.name = name
        self.jcfg = jcfg
        self.pin_id = None
        neutral = jcfg.get("neutral_us")
        if neutral is None:
            neutral = jcfg.get("min_us", 1500)
        self.current_us = int(neutral)
        self.attached = False
        self.commanded_speed = 0.0
        self.estimated_deg = float(jcfg.get("assumed_boot_deg", 0.0))
        self.estimated_drifts = True
        self.last_rezero_ms = 0

    # Positional servo interface ------------------------------------------------
    def deg_to_us(self, deg):
        """Mirror PositionalServo mapping without applying any PWM."""
        min_deg = float(self.jcfg.get("min_deg", 0.0))
        max_deg = float(self.jcfg.get("max_deg", 180.0))
        min_us = int(self.jcfg.get("min_us", 1000))
        max_us = int(self.jcfg.get("max_us", 2000))
        span_deg = max(0.001, max_deg - min_deg)
        ratio = (float(deg) - min_deg) / span_deg
        ratio = max(0.0, min(1.0, ratio))
        if self.jcfg.get("inverted", False):
            ratio = 1.0 - ratio
        return int(round(min_us + ratio * (max_us - min_us)))

    def us_to_deg(self, us):
        """Mirror PositionalServo reverse mapping."""
        min_deg = float(self.jcfg.get("min_deg", 0.0))
        max_deg = float(self.jcfg.get("max_deg", 180.0))
        min_us = int(self.jcfg.get("min_us", 1000))
        max_us = int(self.jcfg.get("max_us", 2000))
        span_us = max(1, max_us - min_us)
        ratio = (float(us) - min_us) / span_us
        ratio = max(0.0, min(1.0, ratio))
        if self.jcfg.get("inverted", False):
            ratio = 1.0 - ratio
        return min_deg + ratio * (max_deg - min_deg)

    # Continuous servo interface ------------------------------------------------
    def speed_to_dps(self, speed_norm):
        return 0.0

    def dps_to_speed(self, dps):
        return 0.0

    def speed_to_us(self, speed_norm):
        return self.current_us

    # Shared write/attach interface --------------------------------------------
    def write_us(self, target_us, speed_hint=None, dt_s=0.0):
        """Track the commanded pulse but never touch hardware."""
        pmin = int(self.jcfg.get("physical_min_us", 500))
        pmax = int(self.jcfg.get("physical_max_us", 2500))
        self.current_us = max(pmin, min(pmax, int(round(target_us))))
        return self.current_us

    def write_deg(self, deg):
        return self.write_us(self.deg_to_us(deg))

    def write_speed(self, speed_norm, dt_s, now_ms=0):
        self.commanded_speed = max(-1.0, min(1.0, float(speed_norm)))
        return self.commanded_speed

    def stop(self):
        self.commanded_speed = 0.0

    def attach(self, *args, **kwargs):
        self.attached = True

    def detach(self):
        self.attached = False

    def rezero(self, angle_deg=0.0, now_ms=0):
        """Set estimated angle (useful for simulated/optical-free testing)."""
        self.estimated_deg = float(angle_deg)
        self.last_rezero_ms = now_ms

    def read_limit_switches(self):
        return False, False
