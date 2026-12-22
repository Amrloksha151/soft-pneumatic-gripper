"""
hal/timebase.py - Shared tick helpers for control loops and drivers.

Delegates to MicroPython's wrap-aware ``time.ticks_*`` when available; the
CPython host fallback uses ``time.monotonic()`` (which does not wrap).
"""

import time


def ticks_ms():
    return time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.monotonic() * 1000)


def ticks_us():
    return time.ticks_us() if hasattr(time, "ticks_us") else int(time.monotonic() * 1_000_000)


def ticks_diff(a, b):
    return time.ticks_diff(a, b) if hasattr(time, "ticks_diff") else (a - b)


def ticks_add(a, b):
    return time.ticks_add(a, b) if hasattr(time, "ticks_add") else (a + b)
