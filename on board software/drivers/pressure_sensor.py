"""
drivers/pressure_sensor.py - Swappable vacuum pressure sensor driver.
Supports:
  - "hx710b": MPS20N0040D bridge + HX710B 24-bit ADC (non-blocking)
  - "analog": Analog voltage sensor on HAL ADC pin
Applies median-of-N + exponential moving average (EMA) filtering without
allocating inside the control loop.
"""

import config
from hal.adc import AnalogInput
from hal.board import get_pin_id
from drivers.hx711 import HX711Driver


class PressureSensor:
    """Reads vacuum magnitude in kPa (positive = stronger vacuum, e.g. 0..40 kPa)."""

    def __init__(self):
        self.sensor_type = config.PRESSURE_SENSOR_TYPE
        self._hx = None
        self._adc = None

        if self.sensor_type == "hx710b":
            dout = get_pin_id("pressure_dout")
            sck = get_pin_id("pressure_sck")
            sm = config.ACTIVE_PROFILE.get("hx711_pio_sm_pressure", 1) or 1
            self._hx = HX711Driver(
                dout, sck, extra_pulses=1, sm_id=sm, purpose="pressure_hx710b"
            )
        elif self.sensor_type == "analog":
            adc_pin = get_pin_id("pressure_adc")
            self._adc = AnalogInput(adc_pin, purpose="pressure_analog")
        else:
            raise ValueError("Unsupported PRESSURE_SENSOR_TYPE: " + str(self.sensor_type))

        win = max(1, int(config.SENSOR_MEDIAN_WINDOW))
        self._buf = [0.0] * win
        self._buf_idx = 0
        self._buf_count = 0
        self._scratch = [0.0] * win
        self._ema = 0.0
        self._has_sample = False
        self.last_raw = 0.0
        self.last_kpa = 0.0
        self.last_sample_ms = 0

    def _push_filter(self, kpa):
        win = len(self._buf)
        self._buf[self._buf_idx] = kpa
        self._buf_idx = (self._buf_idx + 1) % win
        if self._buf_count < win:
            self._buf_count += 1

        # Copy valid entries into preallocated scratch and sort in-place
        n = self._buf_count
        for i in range(n):
            self._scratch[i] = self._buf[i]
        # Insertion sort (tiny N=3..5, zero allocation)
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
        self.last_kpa = self._ema

    def poll(self, now_ms):
        """
        Non-blocking sensor poll. Updates `last_kpa` when a new sample arrives.
        Returns `(kpa, is_stale)`.
        """
        if self._hx is not None:
            raw = self._hx.read_raw_if_ready()
            if raw is not None:
                self.last_raw = float(raw)
                kpa = (self.last_raw - config.PRESSURE_ZERO_OFFSET) * config.PRESSURE_SCALE_KPA_PER_UNIT
                if kpa < 0.0:
                    kpa = 0.0
                self._push_filter(kpa)
                self.last_sample_ms = now_ms
        elif self._adc is not None:
            volts = self._adc.read_volts()
            self.last_raw = volts * 1000.0
            kpa = (volts - config.PRESSURE_ANALOG_V_AT_ZERO) * config.PRESSURE_ANALOG_KPA_PER_V
            if kpa < 0.0:
                kpa = 0.0
            self._push_filter(kpa)
            self.last_sample_ms = now_ms

        stale = (not self._has_sample) or ((now_ms - self.last_sample_ms) > config.SENSOR_MAX_STALE_MS)
        return self.last_kpa, stale

    def read_raw_blocking(self, timeout_ms=250):
        """Helper for calibration/selftest only (never called from control loop)."""
        import time
        start = time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.monotonic() * 1000)
        while True:
            if self._hx is not None:
                raw = self._hx.read_raw_if_ready()
                if raw is not None:
                    return float(raw)
            elif self._adc is not None:
                return self._adc.read_mv()
            now = time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.monotonic() * 1000)
            if (now - start) > timeout_ms:
                return None
            time.sleep_ms(5) if hasattr(time, "sleep_ms") else time.sleep(0.005)
