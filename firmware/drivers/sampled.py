"""Shared non-blocking sampling for the HX711 and HX710B."""
from time import ticks_ms, ticks_diff

WINDOW = 11        # raw samples kept (about 1 s at 10 Hz)
STALE_MS = 1000    # no new sample for this long means a fault


class SampledSensor:
    # subclasses provide dout and read_raw()
    def reset_samples(self):
        self.samples = []
        self.seen = 0

    def _store(self, value):
        self.samples.append(value)
        if len(self.samples) > WINDOW:
            self.samples.pop(0)
        self.seen = ticks_ms()

    def update(self):
        """Take a sample if one is ready. Never waits."""
        if self.dout.value() == 0:
            try:
                self._store(self.read_raw(timeout_ms=0))
            except OSError:
                pass

    def fill(self):
        """Blocking: fill the window. For use at boot only."""
        for _ in range(WINDOW):
            self._store(self.read_raw())

    def read_median(self):
        if len(self.samples) < WINDOW or ticks_diff(ticks_ms(), self.seen) > STALE_MS:
            raise OSError("%s has no fresh data" % type(self).__name__)
        return sorted(self.samples)[WINDOW // 2]

    def tare(self):
        self.offset = self.read_median()