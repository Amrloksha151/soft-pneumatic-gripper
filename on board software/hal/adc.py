"""
hal/adc.py - Portable ADC abstraction normalizing RP2350 (GP26-28) and
ESP32-S3 (ADC1) readings to 16-bit unsigned, millivolts, and normalized 0..1.
"""

import config
from hal.board import validate_pin

try:
    import machine
except ImportError:
    machine = None


class AnalogInput:
    """Portable 16-bit normalized ADC reader."""

    def __init__(self, pin_id, purpose="adc"):
        self.pin_id = validate_pin(pin_id, purpose=purpose)
        profile = config.ACTIVE_PROFILE
        valid_adc = profile.get("valid_adc_pins", ())
        if valid_adc and self.pin_id not in valid_adc:
            raise ValueError(
                "Pin %s is not a valid ADC pin on %s (valid: %s)"
                % (str(self.pin_id), profile["name"], str(valid_adc))
            )
        self.ref_mv = float(profile.get("adc_ref_mv", 3300))
        self._adc = None
        if machine is not None:
            pin_obj = machine.Pin(self.pin_id)
            self._adc = machine.ADC(pin_obj)
            # On ESP32 ports, configure full ~3.3V range when ATTN_11DB exists.
            if hasattr(self._adc, "atten") and hasattr(machine.ADC, "ATTN_11DB"):
                try:
                    self._adc.atten(machine.ADC.ATTN_11DB)
                except Exception:
                    pass

    def read_u16(self):
        """Read raw 16-bit ADC value (0 .. 65535)."""
        if self._adc is None:
            return 0
        if hasattr(self._adc, "read_u16"):
            return self._adc.read_u16()
        # Fallback for older 12-bit ESP32 builds
        return int(self._adc.read()) << 4

    def read_mv(self):
        """Return measured voltage in millivolts."""
        if self._adc is not None and hasattr(self._adc, "read_uv"):
            try:
                return self._adc.read_uv() / 1000.0
            except Exception:
                pass
        return (self.read_u16() / 65535.0) * self.ref_mv

    def read_volts(self):
        """Return measured voltage in Volts."""
        return self.read_mv() / 1000.0
