"""Pump and optional release valve."""
import time
from machine import Pin, PWM

import config

_pump = PWM(Pin(config.PUMP_PIN))
_pump.freq(config.PUMP_PWM_HZ)
_pump.duty_u16(0)
_power = 0                  # percent
_valve = (None if config.VALVE_PIN is None
          else Pin(config.VALVE_PIN, Pin.OUT, value=0))
_pump_until = None
_valve_until = None


def _after(seconds):
    return time.ticks_add(time.ticks_ms(), int(seconds * 1000))


def _expired(deadline):
    return deadline is not None and time.ticks_diff(time.ticks_ms(), deadline) >= 0


def power():
    return _power


def _set_pump(percent):
    global _power
    _power = percent
    _pump.duty_u16(int(percent * 65535 / 100))


def off():
    """Pump off, valve closed: the gripper holds its pressure."""
    global _pump_until, _valve_until
    _set_pump(0)
    if _valve:
        _valve.off()
    _pump_until = _valve_until = None


def close(percent):
    global _pump_until, _valve_until
    if _valve:
        _valve.off()
    _valve_until = None
    if _pump_until is None:     # changing power does not restart the timer
        _pump_until = _after(config.PUMP_MAX_ON_S)
    _set_pump(percent)


def open():
    global _valve_until
    off()
    if _valve:
        _valve.on()
        _valve_until = _after(config.VALVE_OPEN_S)


def update():
    if _expired(_pump_until) or _expired(_valve_until):
        off()