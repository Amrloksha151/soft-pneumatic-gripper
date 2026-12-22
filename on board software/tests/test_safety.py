"""Host unit tests for control/safety.py (plain Python, no hardware needed)."""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import config
from control.safety import SafetyGuard


class TestSafetyGuard(unittest.TestCase):
    def setUp(self):
        self.safety = SafetyGuard(config)

    def test_rejects_nan_inf_bool_and_wrong_types(self):
        for bad in (float("nan"), float("inf"), True, "90", None):
            ok, code, _ = self.safety.validate_target_angle("J1", bad)
            self.assertFalse(ok)
            self.assertEqual(code, "INVALID_VALUE")

    def test_rejects_out_of_range_soft_limits(self):
        ok, code, _ = self.safety.validate_target_angle("J1", 5.0)
        self.assertFalse(ok)
        self.assertEqual(code, "OUT_OF_RANGE")

        ok, code, val = self.safety.validate_target_angle("J1", 90.0)
        self.assertTrue(ok)
        self.assertAlmostEqual(val, 90.0)

    def test_slew_limiter_prevents_instant_jump(self):
        next_us = self.safety.clamp_pulse_slew("J1", 1000, 2000)
        self.assertEqual(next_us, 1000 + config.JOINTS["J1"]["max_pulse_slew_us_per_tick"])

        next_down = self.safety.clamp_pulse_slew("J1", 1500, 500)
        self.assertEqual(next_down, 1500 - config.JOINTS["J1"]["max_pulse_slew_us_per_tick"])

    def test_sequence_validation_simulates_relative_drift(self):
        pose = {"J1": 100.0, "J2": 90.0, "J3": 0.0, "J4": 90.0}
        steps = [
            {"cmd": "move_rel", "payload": {"deltas": {"J1": 50.0}}},
            {"cmd": "move_rel", "payload": {"deltas": {"J1": 30.0}}},  # 180 > 170 max
        ]
        ok, code, _ = self.safety.validate_sequence(steps, pose)
        self.assertFalse(ok)
        self.assertEqual(code, "OUT_OF_RANGE")

    def test_vacuum_ceiling_and_load_overload(self):
        code, _ = self.safety.check_sensors_and_vacuum(
            pressure_kpa=config.PRESSURE_HARD_CUTOFF_KPA,
            pressure_stale=False,
            load_kg=0.2,
            load_stale=False,
            pressure_required=True,
        )
        self.assertEqual(code, "OVER_VACUUM")

        code, _ = self.safety.check_sensors_and_vacuum(
            pressure_kpa=10.0,
            pressure_stale=False,
            load_kg=config.LOADCELL_OVERLOAD_KG,
            load_stale=False,
            pressure_required=False,
        )
        self.assertEqual(code, "LOAD_OVERLOAD")

    def test_stale_pressure_faults_while_holding_with_zero_duty(self):
        # A held object still needs a valid pressure reading even with the pump idle.
        code, _ = self.safety.check_sensors_and_vacuum(
            pressure_kpa=20.0,
            pressure_stale=True,
            load_kg=0.2,
            load_stale=False,
            pressure_required=True,
        )
        self.assertEqual(code, "PRESSURE_SENSOR_FAIL")

    def test_j3_limits_and_max_continuous_run(self):
        spd, fault = self.safety.enforce_j3_limits(
            config.JOINTS["J3"]["max_deg"], 0.8, 1000
        )
        self.assertEqual(spd, 0.0)
        self.assertIsNone(fault)

        spd, fault = self.safety.enforce_j3_limits(
            0.0, 0.5, config.JOINTS["J3"]["max_continuous_run_ms"] + 500
        )
        self.assertEqual(spd, 0.0)
        self.assertEqual(fault, "J3_MAX_CONTINUOUS_RUN")


if __name__ == "__main__":
    unittest.main()
