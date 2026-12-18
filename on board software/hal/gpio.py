"""
hal/gpio.py - Portable DigitalIn and DigitalOut wrappers with RP2350-E9
erratum protection (forbids internal pull-down when configured).
"""

import config
from hal.board import validate_pin

try:
    import machine
except ImportError:
    machine = None


class DigitalOut:
    """Portable digital output with explicit initial safe value."""

    def __init__(self, pin_id, initial=0, purpose="digital_out"):
        self.pin_id = validate_pin(pin_id, purpose=purpose)
        self._value = 1 if initial else 0
        self._pin = None
        if machine is not None:
            self._pin = machine.Pin(self.pin_id, machine.Pin.OUT, value=self._value)

    def write(self, val):
        """Set output level (0/False or 1/True)."""
        self._value = 1 if val else 0
        if self._pin is not None:
            self._pin.value(self._value)

    def read(self):
        """Return last written output level."""
        return self._value


class DigitalIn:
    """
    Portable digital input.
    Enforces config.ACTIVE_PROFILE['forbid_internal_pulldown'] so RP2350-E9
    erratum cannot silently break floating/weak inputs.
    """

    PULL_NONE = 0
    PULL_UP = 1
    PULL_DOWN = 2

    def __init__(self, pin_id, pull=0, purpose="digital_in"):
        self.pin_id = validate_pin(pin_id, purpose=purpose)
        profile = config.ACTIVE_PROFILE
        if pull == self.PULL_DOWN and profile.get("forbid_internal_pulldown", False):
            raise ValueError(
                "Internal PULL_DOWN forbidden on %s (RP2350-E9 erratum); "
                "use external 10k resistor or PULL_UP with active-low switch (pin %s)"
                % (profile["name"], str(pin_id))
            )

        self._pin = None
        if machine is not None:
            if pull == self.PULL_UP:
                m_pull = machine.Pin.PULL_UP
            elif pull == self.PULL_DOWN:
                m_pull = machine.Pin.PULL_DOWN
            else:
                m_pull = None

            if m_pull is None:
                self._pin = machine.Pin(self.pin_id, machine.Pin.IN)
            else:
                self._pin = machine.Pin(self.pin_id, machine.Pin.IN, m_pull)

    def read(self):
        """Read current logic level (0 or 1)."""
        if self._pin is None:
            return 0
        return self._pin.value()
