"""
hal/board.py - Board capability helpers, safe pin validation, LED control,
memory reporting, and MicroPython version inspection.
"""

import gc
import sys
import config

try:
    import machine
except ImportError:
    machine = None

try:
    import os
except ImportError:
    os = None


def get_profile():
    """Return the active board profile dictionary from config.py."""
    return config.ACTIVE_PROFILE


def validate_pin(pin_id, purpose="gpio"):
    """
    Validate that a configured pin is permitted on the active board.
    Raises ValueError if the pin is on the board's forbidden list (e.g. CYW43
    pins GP23/24/25/29 on Pico 2 W or flash/USB pins on ESP32-S3).
    """
    if pin_id is None:
        return None
    if isinstance(pin_id, str):
        return pin_id
    profile = get_profile()
    if pin_id in profile.get("forbidden_pins", ()):
        raise ValueError(
            "Pin %s forbidden on %s (requested for %s)"
            % (str(pin_id), profile["name"], purpose)
        )
    return int(pin_id)


def get_pin_id(pin_key, required=True):
    """Resolve a logical pin key from config.ACTIVE_PROFILE['pins'] and validate it."""
    profile = get_profile()
    pin_id = profile["pins"].get(pin_key)
    if pin_id is None and required:
        raise ValueError("Missing required pin '%s' in config profile" % pin_key)
    return validate_pin(pin_id, purpose=pin_key)


def get_firmware_version_str():
    """Return MicroPython version string or host Python fallback."""
    if os is not None and hasattr(os, "uname"):
        try:
            u = os.uname()
            return "%s (%s)" % (u.release, u.machine)
        except Exception:
            pass
    return sys.version


def free_memory_bytes():
    """Return free heap memory in bytes (0 on CPython host)."""
    if hasattr(gc, "mem_free"):
        return gc.mem_free()
    return 0


class StatusLED:
    """Safe wrapper for the onboard status LED (handles string 'LED' or GPIO int)."""

    def __init__(self):
        self._pin = None
        self._state = 0
        led_id = get_profile().get("led_pin")
        if led_id is not None and machine is not None:
            try:
                self._pin = machine.Pin(led_id, machine.Pin.OUT)
                self._pin.value(0)
            except Exception:
                self._pin = None

    def set(self, on):
        """Set LED on (True) or off (False)."""
        self._state = 1 if on else 0
        if self._pin is not None:
            try:
                self._pin.value(self._state)
            except Exception:
                pass

    def toggle(self):
        """Toggle LED state."""
        self.set(not self._state)
