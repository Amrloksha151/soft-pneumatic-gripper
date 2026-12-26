from machine import Pin, disable_irq, enable_irq
from time import sleep_ms, sleep_us, ticks_ms, ticks_diff

from drivers.sampled import SampledSensor


class HX711(SampledSensor):
    # total SCK pulses for each (channel, gain) of the NEXT reading
    _PULSES = {("A", 128): 25, ("B", 32): 26, ("A", 64): 27}

    def __init__(self, dout_pin, sck_pin, channel="A", gain=128):
        self.dout = Pin(dout_pin, Pin.IN)
        self.sck = Pin(sck_pin, Pin.OUT, value=0)
        self.offset = 0      # raw value with no load
        self.scale = None    # raw counts per gram
        self.set_gain(channel, gain)

    def set_gain(self, channel="A", gain=128):
        if (channel, gain) not in self._PULSES:
            raise ValueError("use A/128, A/64 or B/32")
        self.pulses = self._PULSES[(channel, gain)]
        self.read_raw()      # this reading applies the new setting
        self.reset_samples() # old samples used the old gain

    def _pulse(self):
        # SCK high for 60 us or more powers the chip down
        state = disable_irq()
        self.sck.value(1)
        sleep_us(1)
        bit = self.dout.value()
        self.sck.value(0)
        enable_irq(state)
        sleep_us(1)
        return bit

    def read_raw(self, timeout_ms=1000):
        start = ticks_ms()
        while self.dout.value():          # LOW means data is ready
            if timeout_ms <= 0 or ticks_diff(ticks_ms(), start) > timeout_ms:
                raise OSError("HX711 not ready, check wiring and power")
            sleep_ms(1)

        value = 0
        for _ in range(24):               # MSB first
            value = (value << 1) | self._pulse()
        for _ in range(self.pulses - 24):
            self._pulse()

        if value & 0x800000:              # two's complement
            value -= 0x1000000
        return value

    def calibrate(self, known_grams):
        scale = (self.read_median() - self.offset) / known_grams
        if scale == 0:
            raise ValueError("reading did not change")
        self.scale = scale

    def read_grams(self):
        if self.scale is None:
            raise ValueError("calibrate first")
        return (self.read_median() - self.offset) / self.scale

    def power_down(self):
        self.sck.value(0)
        self.sck.value(1)
        sleep_us(70)
        self.reset_samples()

    def power_up(self):
        self.sck.value(0)
        self.read_raw()      # wakes at A/128, this restores your setting