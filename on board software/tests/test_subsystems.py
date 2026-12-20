"""Host unit tests for config.SUBSYSTEMS and no-op hardware stubs.

These tests verify that disabling subsystems/components produces working
no-op objects instead of attempting hardware access. No hardware required.
"""

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import config
from drivers.stubs import NullPump, NullSensor, NullServo


class TestSubsystemConfigHelper(unittest.TestCase):
    """Tests for config.subsystem_enabled() semantics."""

    def setUp(self):
        self.original = copy.deepcopy(config.SUBSYSTEMS)

    def tearDown(self):
        config.SUBSYSTEMS.clear()
        config.SUBSYSTEMS.update(self.original)

    def test_master_switch_off_disables_all_components(self):
        config.SUBSYSTEMS["actuation"]["enabled"] = False
        config.SUBSYSTEMS["actuation"]["servos"] = True
        self.assertFalse(config.subsystem_enabled("actuation"))
        self.assertFalse(config.subsystem_enabled("actuation", "servos"))

    def test_master_switch_on_respects_component_flags(self):
        config.SUBSYSTEMS["actuation"]["enabled"] = True
        config.SUBSYSTEMS["actuation"]["servos"] = True
        config.SUBSYSTEMS["actuation"]["pump"] = False
        self.assertTrue(config.subsystem_enabled("actuation"))
        self.assertTrue(config.subsystem_enabled("actuation", "servos"))
        self.assertFalse(config.subsystem_enabled("actuation", "pump"))

    def test_missing_section_or_component_returns_false(self):
        self.assertFalse(config.subsystem_enabled("nonexistent"))
        self.assertFalse(config.subsystem_enabled("actuation", "nonexistent"))

    def test_component_query_without_component_checks_master_only(self):
        config.SUBSYSTEMS["sensing"]["enabled"] = True
        self.assertTrue(config.subsystem_enabled("sensing"))


class TestNullStubs(unittest.TestCase):
    """Tests that stubs mirror real interfaces without touching hardware."""

    def test_null_pump_reports_safe_defaults(self):
        pump = NullPump()
        self.assertEqual(pump.target_duty, 0.0)
        self.assertEqual(pump.current_duty, 0.0)
        self.assertFalse(pump.has_valve())

        duty, fault = pump.update(0.9, 20, 1000)
        self.assertEqual(duty, 0.0)
        self.assertIsNone(fault)

        pump.emergency_off()
        self.assertEqual(pump.current_duty, 0.0)

    def test_null_sensor_never_reports_stale_or_faults(self):
        sensor = NullSensor()
        value, stale = sensor.poll(1000)
        self.assertEqual(value, 0.0)
        self.assertFalse(stale)
        self.assertFalse(sensor.object_detected())
        self.assertFalse(sensor.is_overloaded())
        self.assertEqual(sensor.backend_name(), "disabled")
        self.assertIsNone(sensor.read_raw_blocking())

    def test_null_servo_accepts_all_commands(self):
        servo = NullServo("J1", config.JOINTS["J1"])
        servo.attach()
        self.assertTrue(servo.attached)
        servo.detach()
        self.assertFalse(servo.attached)

        servo.write_us(1500)
        servo.write_deg(90.0)
        servo.write_speed(0.5, 0.02, 1000)
        servo.stop()

        self.assertEqual(servo.commanded_speed, 0.0)
        self.assertGreaterEqual(servo.current_us, 500)
        self.assertLessEqual(servo.current_us, 2500)

    def test_null_servo_rezero_updates_estimate(self):
        servo = NullServo("J3", config.JOINTS["J3"])
        servo.rezero(45.0, 2000)
        self.assertEqual(servo.estimated_deg, 45.0)
        self.assertEqual(servo.last_rezero_ms, 2000)


class TestControllerWithDisabledSubsystems(unittest.TestCase):
    """Verify RobotController uses stubs when subsystems are disabled."""

    def setUp(self):
        self.original = copy.deepcopy(config.SUBSYSTEMS)

    def tearDown(self):
        config.SUBSYSTEMS.clear()
        config.SUBSYSTEMS.update(self.original)

    def _disable_all(self):
        for section in config.SUBSYSTEMS.values():
            section["enabled"] = False

    def test_controller_boots_with_all_hardware_disabled(self):
        self._disable_all()
        from control.controller import RobotController

        controller = RobotController()
        self.assertFalse(controller.actuation_enabled)
        self.assertFalse(controller.sensing_enabled)

        self.assertIsInstance(controller.pump, NullPump)
        self.assertIsInstance(controller.pressure_sensor, NullSensor)
        self.assertIsInstance(controller.loadcell, NullSensor)
        for servo in controller.servos.values():
            self.assertIsInstance(servo, NullServo)

        status = controller.subsystem_status()
        self.assertFalse(status["actuation"])
        self.assertFalse(status["sensing"])
        self.assertIn("subsystems", controller.telemetry)

    def test_controller_partial_actuation_uses_stubs_only_for_disabled(self):
        # Enable actuation but disable pump + valve, keep servos
        config.SUBSYSTEMS["actuation"]["enabled"] = True
        config.SUBSYSTEMS["actuation"]["servos"] = True
        config.SUBSYSTEMS["actuation"]["pump"] = False
        config.SUBSYSTEMS["actuation"]["valve"] = False
        config.SUBSYSTEMS["sensing"]["enabled"] = False

        from control.controller import RobotController

        controller = RobotController()
        self.assertTrue(controller.servos_enabled)
        self.assertFalse(controller.pump_enabled)
        self.assertIsInstance(controller.pump, NullPump)
        self.assertFalse(controller.pump.has_valve())

    def test_controller_sensing_disabled_uses_null_sensors(self):
        config.SUBSYSTEMS["actuation"]["enabled"] = False
        config.SUBSYSTEMS["sensing"]["enabled"] = False

        from control.controller import RobotController

        controller = RobotController()
        self.assertIsInstance(controller.pressure_sensor, NullSensor)
        self.assertIsInstance(controller.loadcell, NullSensor)

        vac, vac_stale = controller.pressure_sensor.poll(1000)
        load, load_stale = controller.loadcell.poll(1000)
        self.assertEqual(vac, 0.0)
        self.assertEqual(load, 0.0)
        self.assertFalse(vac_stale)
        self.assertFalse(load_stale)


if __name__ == "__main__":
    unittest.main()
