from machine import Pin, disable_irq, enable_irq
from time import sleep_ms, sleep_us, ticks_ms, ticks_diff

from drivers.sampled import SampledSensor


class HX710B(SampledSensor):
    def __init__(self, dout_pin, sck_pin):
        self.dout = Pin(dout_pin, Pin.IN)
        self.sck = Pin(sck_pin, Pin.OUT, value=0)
        self.offset = 0      # raw value at zero pressure
        self.scale = None    # raw counts per kPa (from calibration)
        self.reset_samples()

    def _pulse(self):
        # SCK must not stay high for 60 us or more, or the chip powers down
        state = disable_irq()
        self.sck.value(1)
        sleep_us(1)
        bit = self.dout.value()
        self.sck.value(0)
        enable_irq(state)
        sleep_us(1)
        return bit

    def read_raw(self, timeout_ms=1000):
        # DOUT goes LOW when a new conversion is ready
        start = ticks_ms()
        while self.dout.value():
            if timeout_ms <= 0 or ticks_diff(ticks_ms(), start) > timeout_ms:
                raise OSError("HX710B not ready, check wiring and power")
            sleep_ms(1)

        value = 0
        for _ in range(24):              # 24 bits, MSB first
            value = (value << 1) | self._pulse()

        self._pulse()                    # 25th pulse: pressure input, 10 Hz

        if value & 0x800000:             # 24-bit two's complement
            value -= 0x1000000
        return value

    def calibrate(self, known_kpa):
        # apply a known pressure first, then call this
        scale = (self.read_median() - self.offset) / known_kpa
        if scale == 0:
            raise ValueError("reading did not change")
        self.scale = scale

    def read_kpa(self):
        if self.scale is None:
            raise ValueError("calibrate first")
        return (self.read_median() - self.offset) / self.scale