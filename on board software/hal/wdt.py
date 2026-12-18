"""
hal/wdt.py - Portable hardware Watchdog Timer wrapper.
Clamps requested timeout to the active board's maximum (e.g. 8388 ms on RP2350).
"""

import config

try:
    import machine
except ImportError:
    machine = None


class Watchdog:
    """Thin wrapper around machine.WDT that clamps timeout to board limits."""

    def __init__(self, timeout_ms=4000, enabled=True):
        max_ms = int(config.ACTIVE_PROFILE.get("wdt_max_ms", 8000))
        self.timeout_ms = max(500, min(int(timeout_ms), max_ms))
        self.enabled = bool(enabled)
        self._wdt = None
        if self.enabled and machine is not None and hasattr(machine, "WDT"):
            self._wdt = machine.WDT(timeout=self.timeout_ms)

    def feed(self):
        """Pet the hardware watchdog. Must only be called by a healthy control loop."""
        if self._wdt is not None:
            self._wdt.feed()
