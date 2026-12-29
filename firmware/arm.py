"""Servo outputs. No pulses are sent until the first command."""
from machine import Pin, PWM

import config

_pwm = {}
_angle = {name: s["home"] for name, s in config.JOINTS.items()}
_target = dict(_angle)
_speed = {name: s["max_speed"] for name, s in config.JOINTS.items()}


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


def stop():
    _target.update(_angle)      # joints hold where they are


def update(dt_ms):
    """Ramp joints toward their targets."""
    for name in _angle:
        error = _target[name] - _angle[name]
        if error:
            step = _speed[name] * dt_ms / 1000
            _angle[name] += max(-step, min(step, error))
            _write_joint(name)