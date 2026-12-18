"""
drivers/servo.py - 180-degree positional servo driver using nanosecond PWM.
"""

import config
from hal.pwm import PWMChannel


class PositionalServo:
    """Drives a standard 50 Hz positional servo via hal.pwm.PWMChannel (duty_ns)."""

    def __init__(self, name, pin_id, jcfg):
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
        # Start detached (0 ns) so servo does not snap at boot before safety ramp.
        self._pwm.disable()
        self.current_us = self.deg_to_us(jcfg["assumed_boot_deg"])
        self.attached = False

    def deg_to_us(self, deg):
        """Convert joint angle (deg) to pulse width (us), respecting inversion."""
        min_deg = float(self.jcfg["min_deg"])
        max_deg = float(self.jcfg["max_deg"])
        min_us = int(self.jcfg["min_us"])
        max_us = int(self.jcfg["max_us"])

        span_deg = max(0.001, max_deg - min_deg)
        ratio = (float(deg) - min_deg) / span_deg
        if ratio < 0.0:
            ratio = 0.0
        elif ratio > 1.0:
            ratio = 1.0

        if self.jcfg.get("inverted", False):
            ratio = 1.0 - ratio

        return int(round(min_us + ratio * (max_us - min_us)))

    def us_to_deg(self, us):
        """Convert pulse width (us) back to joint angle (deg)."""
        min_deg = float(self.jcfg["min_deg"])
        max_deg = float(self.jcfg["max_deg"])
        min_us = int(self.jcfg["min_us"])
        max_us = int(self.jcfg["max_us"])

        span_us = max(1, max_us - min_us)
        ratio = (float(us) - min_us) / span_us
        if ratio < 0.0:
            ratio = 0.0
        elif ratio > 1.0:
            ratio = 1.0

        if self.jcfg.get("inverted", False):
            ratio = 1.0 - ratio

        return min_deg + ratio * (max_deg - min_deg)

    def attach(self, initial_deg=None):
        """Enable 50 Hz PWM at the specified (or assumed current) pose."""
        if initial_deg is not None:
            self.current_us = self.deg_to_us(initial_deg)
        self._pwm.attach(initial_duty=int(self.current_us) * 1000)
        self.attached = True

    def write_us(self, target_us):
        """Write pulse width in microseconds (clamped to physical pulse bounds)."""
        pmin = int(self.jcfg.get("physical_min_us", 500))
        pmax = int(self.jcfg.get("physical_max_us", 2500))
        us = max(pmin, min(pmax, int(round(target_us))))
        self.current_us = us
        if not self.attached:
            self._pwm.attach(initial_duty=us * 1000)
            self.attached = True
        else:
            self._pwm.set_duty_ns(us * 1000)
        return us

    def write_deg(self, deg):
        """Write joint angle in degrees via deg_to_us()."""
        return self.write_us(self.deg_to_us(deg))

    def detach(self):
        """Disable PWM pulses so servo motor de-energizes."""
        self._pwm.disable()
        self.attached = False
