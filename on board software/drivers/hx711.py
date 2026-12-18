"""
drivers/hx711.py - Non-blocking HX711 / HX710B 24-bit ADC driver.

On Pico 2 W (RP2350, `hx711_backend == "pio"`):
  1. Prefers `robert-hh/hx711` (`hx711_pio.HX711`) if installed via `mip`,
     guarded by `is_ready()` so the control loop never stalls waiting on DOUT.
  2. Falls back to an embedded RP2 PIO state machine implementation if
     `hx711_pio` is not yet installed.

On ESP32-S3 (`hx711_backend == "bitbang"`):
  Uses an interrupt-guarded bit-bang clock sequence (~60 us total for 24 bits)
  and only clocks when DOUT is already LOW (`is_ready()`), ensuring < 0.1 ms
  impact on the cooperative asyncio control loop.
"""

import time
import config
from hal.gpio import DigitalIn, DigitalOut

try:
    import machine
except ImportError:
    machine = None

try:
    import rp2
except ImportError:
    rp2 = None

try:
    from hx711_pio import HX711 as _RobertHhPioHX711
except ImportError:
    _RobertHhPioHX711 = None


if rp2 is not None:
    @rp2.asm_pio(
        sideset_init=rp2.PIO.OUT_LOW,
        in_shiftdir=rp2.PIO.SHIFT_LEFT,
        autopull=False,
        autopush=False,
    )
    def _hx711_pio_prog():
        # Wait until caller requests a read by pushing gain-pulse count (24 + N - 1)
        pull(block)
        mov(x, osr)
        label("bitloop")
        nop().side(1)[1]          # SCK HIGH (~1 us at ~2 MHz SM clock)
        in_(pins, 1)              # Sample DOUT into ISR
        jmp(x_dec, "bitloop").side(0)[1]  # SCK LOW
        push(block)


class HX711Driver:
    """Unified non-blocking 24-bit serial ADC driver for HX711 and HX710B."""

    def __init__(self, dout_pin, sck_pin, extra_pulses=1, sm_id=0, purpose="hx711"):
        """
        extra_pulses:
          - HX711:  1 = Ch A gain 128, 2 = Ch B gain 32, 3 = Ch A gain 64
          - HX710B: 1 = 10 Hz diff, 2 = temp/40 Hz, 3 = 40 Hz diff
        """
        self.extra_pulses = max(1, min(3, int(extra_pulses)))
        self.backend_mode = config.ACTIVE_PROFILE.get("hx711_backend", "bitbang")
        # RP2350-E9 safe: never use internal PULL_DOWN; HX711/HX710B drives DOUT actively.
        self._dout = DigitalIn(dout_pin, pull=DigitalIn.PULL_NONE, purpose=purpose + "_dout")
        self._sck = DigitalOut(sck_pin, initial=0, purpose=purpose + "_sck")

        self._ext_pio = None
        self._sm = None
        self._active_backend = "bitbang"

        if self.backend_mode == "pio" and rp2 is not None and machine is not None:
            if _RobertHhPioHX711 is not None and self.extra_pulses in (1, 2, 3):
                gain_map = {1: 128, 2: 32, 3: 64}
                try:
                    self._ext_pio = _RobertHhPioHX711(
                        self._sck._pin,
                        self._dout._pin,
                        gain=gain_map[self.extra_pulses],
                        state_machine=int(sm_id),
                    )
                    self._active_backend = "robert-hh-pio"
                except Exception:
                    self._ext_pio = None

            if self._ext_pio is None:
                try:
                    self._sm = rp2.StateMachine(
                        int(sm_id),
                        _hx711_pio_prog,
                        freq=2_000_000,
                        sideset_base=self._sck._pin,
                        in_base=self._dout._pin,
                    )
                    self._sm.active(1)
                    self._active_backend = "builtin-pio"
                except Exception:
                    self._sm = None
                    self._active_backend = "bitbang"

    def backend_name(self):
        """Return active driver backend ('robert-hh-pio', 'builtin-pio', or 'bitbang')."""
        return self._active_backend

    def is_ready(self):
        """HX711/HX710B pulls DOUT LOW when a conversion sample is ready."""
        return self._dout.read() == 0

    def read_raw_if_ready(self):
        """
        Return signed 24-bit integer sample if DOUT is LOW, otherwise None.
        Never blocks waiting for a slow conversion.
        """
        if not self.is_ready():
            return None

        if self._ext_pio is not None:
            raw = self._ext_pio.read()
            return self._sign_extend_24(raw)

        if self._sm is not None:
            return self._read_builtin_pio()

        return self._read_bitbang()

    def _read_builtin_pio(self):
        # Clock 24 data bits first, then extra_pulses separately via SCK so ISR holds exact 24 bits
        self._sm.put(23)
        raw24 = self._sm.get() & 0xFFFFFF
        for _ in range(self.extra_pulses):
            self._sck.write(1)
            time.sleep_us(1)
            self._sck.write(0)
            time.sleep_us(1)
        return self._sign_extend_24(raw24)

    def _read_bitbang(self):
        raw24 = 0
        irq_state = None
        if machine is not None and hasattr(machine, "disable_irq"):
            irq_state = machine.disable_irq()
        try:
            for _ in range(24):
                self._sck.write(1)
                time.sleep_us(1)
                raw24 = (raw24 << 1) | (self._dout.read() & 1)
                self._sck.write(0)
                time.sleep_us(1)
            for _ in range(self.extra_pulses):
                self._sck.write(1)
                time.sleep_us(1)
                self._sck.write(0)
                time.sleep_us(1)
        finally:
            if irq_state is not None and machine is not None:
                machine.enable_irq(irq_state)
        return self._sign_extend_24(raw24)

    @staticmethod
    def _sign_extend_24(val):
        val &= 0xFFFFFF
        if val & 0x800000:
            return val - 0x1000000
        return val

    def power_down(self):
        """Hold SCK HIGH > 60 us to place HX711/HX710B into low-power sleep."""
        self._sck.write(1)
        time.sleep_us(80)

    def power_up(self):
        """Return SCK LOW to wake chip."""
        self._sck.write(0)
