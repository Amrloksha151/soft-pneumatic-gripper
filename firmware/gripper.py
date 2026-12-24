"""Pump and optional release valve."""
import time
from machine import Pin

import config

_pump = Pin(config.PUMP_PIN, Pin.OUT, value=0)
_valve = (None if config.VALVE_PIN is None
          else Pin(config.VALVE_PIN, Pin.OUT, value=0))
_pump_until = None
_valve_until = None


def _after(seconds):
    return time.ticks_add(time.ticks_ms(), int(seconds * 1000))


def _expired(deadline):
    return deadline is not None and time.ticks_diff(time.ticks_ms(), deadline) >= 0


def is_on():
    return _pump_until is not None


def off():
    global _pump_until, _valve_until
    _pump.off()
    if _valve:
        _valve.off()
    _pump_until = _valve_until = None


def close():
    global _pump_until
    off()
    _pump.on()
    _pump_until = _after(config.PUMP_MAX_ON_S)


def open():
    global _valve_until
    off()
    if _valve:
        _valve.on()
        _valve_until = _after(config.VALVE_OPEN_S)


def update():
    if _expired(_pump_until) or _expired(_valve_until):
        off()