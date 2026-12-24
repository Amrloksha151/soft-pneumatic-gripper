"""Servo outputs. No pulses are sent until the first command."""
import time
from machine import Pin, PWM

import config

_pwm = {}
_angle = {name: s["home"] for name, s in config.JOINTS.items()}
_target = dict(_angle)
_speed = {name: s["max_speed"] for name, s in config.JOINTS.items()}
_base_deadline = None


def _pulse(pin, us):
    if pin not in _pwm:
        _pwm[pin] = PWM(Pin(pin), freq=50)
    _pwm[pin].duty_ns(int(us * 1000))


def _write_joint(name):
    s = config.JOINTS[name]
    angle = 180 - _angle[name] if s["invert"] else _angle[name]
    _pulse(s["pin"], s["min_us"] + (s["max_us"] - s["min_us"]) * angle / 180)


def target(name):
    return _target[name]


def angles():
    return {name: round(value, 1) for name, value in _angle.items()}


def move(name, angle, speed):
    _target[name] = angle
    _speed[name] = speed
    _write_joint(name)


def spin(percent, ms):
    global _base_deadline
    b = config.BASE
    if b["invert"]:
        percent = -percent
    _pulse(b["pin"], b["stop_us"] + b["range_us"] * percent / 100)
    _base_deadline = time.ticks_add(time.ticks_ms(), ms)


def base_moving():
    return _base_deadline is not None


def stop_base():
    global _base_deadline
    _base_deadline = None
    if config.BASE["pin"] in _pwm:
        _pulse(config.BASE["pin"], config.BASE["stop_us"])


def stop():
    _target.update(_angle)      # joints hold where they are
    stop_base()


def update(dt_ms):
    """Ramp joints toward their targets and end timed base moves."""
    for name in _angle:
        error = _target[name] - _angle[name]
        if error:
            step = _speed[name] * dt_ms / 1000
            _angle[name] += max(-step, min(step, error))
            _write_joint(name)
    if base_moving() and time.ticks_diff(time.ticks_ms(), _base_deadline) >= 0:
        stop_base()