"""
hal/pwm.py - Portable PWM abstraction across RP2350 (Pico 2 W) and ESP32-S3.

MicroPython v1.24+ supports BOTH `duty_ns` and `duty_u16` on `rp2` and `esp32`:
- Servos (50 Hz) use `duty_ns` (nanoseconds, e.g. 500_000 .. 2_500_000 ns)
  for exact pulse width control without rounding drift.
- Pump MOSFET (20 kHz) uses `duty_u16` (0 .. 65535) for full 16-bit ratio
  resolution at high frequency.
Per MicroPython's PWM spec, each channel commits to ONE duty mode ("ns" or "u16")
and never mixes `duty_ns` and `duty_u16` on the same channel.
"""

from hal.board import validate_pin

try:
    import machine
except ImportError:
    machine = None


class PWMChannel:
    """Safe wrapper around machine.PWM with explicit disable/deinit guarantees."""

    def __init__(self, pin_id, freq_hz, mode="ns", initial_duty=0, purpose="pwm"):
        if mode not in ("ns", "u16"):
            raise ValueError("PWMChannel mode must be 'ns' or 'u16'")
        self.pin_id = validate_pin(pin_id, purpose=purpose)
        self.freq_hz = int(freq_hz)
        self.mode = mode
        self._attached = False
        self._pwm = None
        self._last_duty = 0
        self.attach(initial_duty=initial_duty)

    def attach(self, initial_duty=0):
        """Initialize hardware PWM peripheral with a safe initial duty (default 0)."""
        if machine is None:
            self._attached = True
            self._last_duty = int(initial_duty)
            return

        pin_obj = machine.Pin(self.pin_id, machine.Pin.OUT, value=0)
        if self.mode == "ns":
            self._pwm = machine.PWM(pin_obj, freq=self.freq_hz, duty_ns=int(initial_duty))
        else:
            self._pwm = machine.PWM(pin_obj, freq=self.freq_hz, duty_u16=int(initial_duty))
        self._attached = True
        self._last_duty = int(initial_duty)

    def set_duty_ns(self, ns):
        """Set pulse width in nanoseconds (only valid when mode == 'ns')."""
        if self.mode != "ns":
            raise RuntimeError("set_duty_ns called on u16 PWMChannel")
        val = max(0, int(ns))
        self._last_duty = val
        if not self._attached:
            self.attach(initial_duty=val)
            return
        if self._pwm is not None:
            self._pwm.duty_ns(val)

    def set_duty_u16(self, u16):
        """Set 16-bit duty cycle 0..65535 (only valid when mode == 'u16')."""
        if self.mode != "u16":
            raise RuntimeError("set_duty_u16 called on ns PWMChannel")
        val = max(0, min(65535, int(u16)))
        self._last_duty = val
        if not self._attached:
            self.attach(initial_duty=val)
            return
        if self._pwm is not None:
            self._pwm.duty_u16(val)

    def disable(self):
        """Zero PWM output and deinitialize hardware PWM, forcing pin LOW."""
        self._last_duty = 0
        if self._pwm is not None:
            try:
                if self.mode == "ns":
                    self._pwm.duty_ns(0)
                else:
                    self._pwm.duty_u16(0)
            except Exception:
                pass
            try:
                self._pwm.deinit()
            except Exception:
                pass
            self._pwm = None
        if machine is not None:
            try:
                machine.Pin(self.pin_id, machine.Pin.OUT, value=0)
            except Exception:
                pass
        self._attached = False

    def is_attached(self):
        """Return True if PWM output is currently enabled."""
        return self._attached

    def last_duty(self):
        """Return last commanded duty (ns or u16 depending on mode)."""
        return self._last_duty
