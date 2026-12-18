"""
drivers/loadcell.py - 10 kg HX711 load cell driver with median + EMA filtering,
tare, scale conversion, object-held detection, and overload detection.
"""

import config
from hal.board import get_pin_id
from drivers.hx711 import HX711Driver


class LoadCell:
    """Non-blocking load cell reader reporting weight in kilograms (kg)."""

    def __init__(self):
        dout = get_pin_id("loadcell_dout")
        sck = get_pin_id("loadcell_sck")
        sm = config.ACTIVE_PROFILE.get("hx711_pio_sm_loadcell", 0) or 0
        self._hx = HX711Driver(
            dout, sck, extra_pulses=1, sm_id=sm, purpose="loadcell_hx711"
        )

        win = max(1, int(config.SENSOR_MEDIAN_WINDOW))
        self._buf = [0.0] * win
        self._buf_idx = 0
        self._buf_count = 0
        self._scratch = [0.0] * win
        self._ema = 0.0
        self._has_sample = False

        self.last_raw = 0.0
        self.last_kg = 0.0
        self.last_sample_ms = 0

    def backend_name(self):
        return self._hx.backend_name()

    def _push_filter(self, kg):
        win = len(self._buf)
        self._buf[self._buf_idx] = kg
        self._buf_idx = (self._buf_idx + 1) % win
        if self._buf_count < win:
            self._buf_count += 1

        n = self._buf_count
        for i in range(n):
            self._scratch[i] = self._buf[i]
        for i in range(1, n):
            key = self._scratch[i]
            j = i - 1
            while j >= 0 and self._scratch[j] > key:
                self._scratch[j + 1] = self._scratch[j]
                j -= 1
            self._scratch[j + 1] = key

        med = self._scratch[n // 2]
        if not self._has_sample:
            self._ema = med
            self._has_sample = True
        else:
            a = config.SENSOR_EMA_ALPHA
            self._ema = a * med + (1.0 - a) * self._ema
        self.last_kg = self._ema

    def poll(self, now_ms):
        """
        Non-blocking poll. Returns `(kg, is_stale)`.
        """
        raw = self._hx.read_raw_if_ready()
        if raw is not None:
            self.last_raw = float(raw)
            denom = config.LOADCELL_SCALE_COUNTS_PER_KG
            if abs(denom) < 1e-6:
                denom = 1.0
            kg = (self.last_raw - config.LOADCELL_TARE_OFFSET) / denom
            self._push_filter(kg)
            self.last_sample_ms = now_ms

        stale = (not self._has_sample) or ((now_ms - self.last_sample_ms) > config.SENSOR_MAX_STALE_MS)
        return self.last_kg, stale

    def object_detected(self):
        """True if measured load exceeds configured grip detection threshold."""
        return self.last_kg >= config.LOADCELL_GRIP_THRESHOLD_KG

    def is_overloaded(self):
        """True if absolute load exceeds overload safety threshold."""
        return abs(self.last_kg) >= config.LOADCELL_OVERLOAD_KG

    def read_raw_blocking(self, timeout_ms=250):
        """Helper for calibration/selftest only (never called from control loop)."""
        import time
        start = time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.monotonic() * 1000)
        while True:
            raw = self._hx.read_raw_if_ready()
            if raw is not None:
                return float(raw)
            now = time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.monotonic() * 1000)
            if (now - start) > timeout_ms:
                return None
            time.sleep_ms(5) if hasattr(time, "sleep_ms") else time.sleep(0.005)
