"""Host unit tests for control/motion_planner.py (plain Python, no hardware)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import config
from control.motion_planner import MotionPlanner, apply_manual_curve
from control.safety import SafetyGuard


class TestMotionPlanner(unittest.TestCase):
    def setUp(self):
        self.safety = SafetyGuard(config)
        self.planner = MotionPlanner(self.safety, config)

    def test_trapezoidal_move_reaches_target_within_bounds(self):
        self.planner.pos["J1"] = 40.0
        dur = self.planner.start_multi_move({"J1": 130.0}, speed_scale=1.0)
        self.assertGreater(dur, 0.5)

        dt = 0.02
        steps = 0
        while self.planner.step_auto(dt) and steps < 1000:
            self.assertLessEqual(
                abs(self.planner.vel["J1"]),
                config.JOINTS["J1"]["auto_max_vel_dps"] + 1e-3,
            )
            steps += 1
        self.assertAlmostEqual(self.planner.pos["J1"], 130.0, places=2)
        self.assertAlmostEqual(self.planner.vel["J1"], 0.0, places=2)

    def test_synchronized_multi_axis_finishes_together(self):
        self.planner.pos["J1"] = 20.0
        self.planner.pos["J4"] = 80.0
        self.planner.start_multi_move({"J1": 140.0, "J4": 100.0}, synchronize=True)

        t1 = self.planner._prof["J1"]["t_total"]
        t4 = self.planner._prof["J4"]["t_total"]
        self.assertAlmostEqual(t1, t4, places=3)

    def test_manual_deadzone_and_exponential_curve(self):
        self.assertEqual(apply_manual_curve(0.05, 0.12, 1.6), 0.0)
        self.assertEqual(apply_manual_curve(-0.10, 0.12, 1.6), 0.0)
        mid = apply_manual_curve(0.56, 0.12, 1.6)
        self.assertGreater(mid, 0.0)
        self.assertLess(mid, 0.5)
        self.assertAlmostEqual(apply_manual_curve(1.0, 0.12, 1.6), 1.0, places=5)

    def test_manual_jog_stops_cleanly_at_soft_limit(self):
        self.planner.pos["J1"] = config.JOINTS["J1"]["max_deg"] - 2.0
        self.planner.set_manual_jog("J1", 1.0, rate_scale=1.0, precision=False)
        for _ in range(100):
            self.planner.step_manual(0.02)
            self.assertLessEqual(self.planner.pos["J1"], config.JOINTS["J1"]["max_deg"])
        self.assertAlmostEqual(self.planner.pos["J1"], config.JOINTS["J1"]["max_deg"], places=2)

    def test_releasing_jog_holds_reached_pose(self):
        self.planner.pos["J1"] = 90.0
        self.planner.set_manual_jog("J1", 1.0, rate_scale=1.0, precision=False)
        for _ in range(20):
            self.planner.step_manual(0.02)
        reached = self.planner.pos["J1"]
        self.assertGreater(reached, 90.0)

        self.planner.clear_manual_inputs()
        while self.planner.step_ramp_to_halt(0.02):
            pass
        held = self.planner.pos["J1"]
        self.assertAlmostEqual(self.planner.vel["J1"], 0.0, places=4)
        for _ in range(25):
            self.planner.step_manual(0.02)
            self.assertAlmostEqual(self.planner.pos["J1"], held, places=4)


if __name__ == "__main__":
    unittest.main()
