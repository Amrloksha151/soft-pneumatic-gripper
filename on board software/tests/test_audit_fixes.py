"""Host regression tests for the highest-risk firmware audit fixes."""

import asyncio
import copy
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import config
from comms import tcp_server
from control.vacuum_controller import VacuumController
from drivers import pump as pump_module
from drivers.continuous_servo import ContinuousServo
from drivers.stubs import NullPump
from hal import timebase


class FakePWM:
    def __init__(self, *args, **kwargs):
        self.duty = 0

    def disable(self):
        pass

    def set_duty_u16(self, duty):
        self.duty = duty

    def set_duty_ns(self, duty):
        self.duty = duty


class FakeSwitch:
    def __init__(self, value=1):
        self.value = value

    def read(self):
        return self.value


class FakeWriter:
    def __init__(self, alive=True):
        self.lines = []
        self.closed = False
        self.alive = alive

    def write(self, data):
        self.lines.append(data)

    async def drain(self):
        if not self.alive:
            raise OSError("closed")

    def close(self):
        self.closed = True

    def get_extra_info(self, name):
        return "127.0.0.1:1234"


class FakeServo:
    def __init__(self, deg=90.0):
        self.estimated_deg = deg
        self.current_us = 1500
        self.attached = False
        self.writes = 0

    def us_to_deg(self, us):
        return 90.0

    def attach(self):
        self.attached = True

    def stop(self):
        self.writes += 1

    def detach(self):
        self.attached = False


class FakePump(NullPump):
    def __init__(self):
        super().__init__()
        self.emergency_off_calls = 0
        self.update_calls = 0
        self.valve_state = False

    def set_valve(self, open_valve):
        self.valve_state = bool(open_valve)

    def emergency_off(self):
        self.emergency_off_calls += 1
        self.target_duty = 0.0
        self.current_duty = 0.0

    def update(self, requested_duty, dt_ms, now_ms):
        self.update_calls += 1
        return 0.0, None


class TestAuditFixes(unittest.TestCase):
    def test_j3_endstop_blocks_motion_through_write_speed(self):
        with patch.object(pump_module, "PWMChannel", FakePWM):
            servo = ContinuousServo("J3", 1, config.JOINTS["J3"])
        servo._limit_min = FakeSwitch(0)  # active-low hit
        servo._limit_max = FakeSwitch(1)
        servo.estimated_deg = 40.0

        applied = servo.write_speed(-0.8, 0.02, 1000)
        self.assertEqual(applied, 0.0)
        self.assertEqual(servo.commanded_speed, 0.0)
        self.assertEqual(servo.estimated_deg, float(config.JOINTS["J3"]["min_deg"]))
        self.assertEqual(servo.current_us, int(config.JOINTS["J3"]["neutral_us"]))

    def test_pump_cooldown_survives_fault_reset(self):
        with patch.object(pump_module, "PWMChannel", FakePWM):
            pump = pump_module.VacuumPump(1, valve_enabled=False)
        now = 1000
        dt = config.PUMP_MAX_CONTINUOUS_RUN_MS
        duty, fault = pump.update(0.8, dt, now)
        self.assertEqual(duty, 0.0)
        self.assertEqual(fault, "PUMP_MAX_RUNTIME")
        self.assertTrue(pump.in_cooldown)

        pump.reset_fault_state(now + 10)
        self.assertTrue(pump.in_cooldown)
        duty, fault = pump.update(0.8, 20, now + 10)
        self.assertEqual(duty, 0.0)
        self.assertIsNone(fault)

        pump.reset_fault_state(now + config.PUMP_COOLDOWN_MS + 1)
        self.assertFalse(pump.in_cooldown)
        self.assertEqual(pump.average_duty(), 0.0)

    def test_seal_loss_stops_pump_and_keeps_valve_closed(self):
        pump = FakePump()
        vacuum = VacuumController(pump)
        vacuum.start_grip(25.0, 4000, 1000)
        vacuum.grip_state = VacuumController.HOLDING

        event, fault = vacuum.update(10.0, True, 20, 1020)
        self.assertEqual(event, "seal_lost")
        self.assertIsNone(fault)
        self.assertEqual(pump.emergency_off_calls, 1)
        self.assertEqual(pump.current_duty, 0.0)
        self.assertFalse(pump.valve_state)
        self.assertEqual(pump.update_calls, 0)

    def test_fault_and_reset_keep_reached_pose(self):
        self.original_subs = copy.deepcopy(config.SUBSYSTEMS)
        for section in config.SUBSYSTEMS.values():
            section["enabled"] = False
        try:
            from control.controller import RobotController

            ctrl = RobotController()
            ctrl.servos = {j: FakeServo() for j in config.JOINT_NAMES}
            ctrl.planner.vel["J1"] = 0.5
            ctrl._ramping_to_halt = True
            ctrl.trigger_fault("TEST", "fault")
            self.assertFalse(ctrl._ramping_to_halt)
            self.assertEqual(ctrl.planner.vel["J1"], 0.0)
            self.assertEqual(ctrl.fsm.state, ctrl.fsm.FAULT)

            ctrl.reset_fault()
            for servo in ctrl.servos.values():
                self.assertTrue(servo.attached)
            self.assertEqual(ctrl.planner.vel["J1"], 0.0)
        finally:
            config.SUBSYSTEMS.clear()
            config.SUBSYSTEMS.update(self.original_subs)

    def _make_server(self):
        from control.controller import RobotController

        ctrl = RobotController()
        return tcp_server.TcpControlServer(ctrl, type("Secrets", (), {"AUTH_TOKEN": "test-token"}))

    def test_event_outbox_is_bounded_and_flushed(self):
        server = self._make_server()
        session = tcp_server.ClientSession(None, FakeWriter(), "peer")
        session.authenticated = True
        server._sessions.append(session)

        for idx in range(tcp_server.EVENT_OUTBOX_MAX + 3):
            server._on_controller_event("fault", {"n": idx}, idx)
        self.assertEqual(len(session.event_outbox), tcp_server.EVENT_OUTBOX_MAX)
        self.assertIn(b'"n": 3', session.event_outbox[0])

        asyncio.run(server._flush_outbox(session))
        self.assertEqual(len(session.writer.lines), tcp_server.EVENT_OUTBOX_MAX)
        self.assertEqual(session.event_outbox, [])

    def test_second_live_session_rejected_with_busy(self):
        server = self._make_server()
        existing = tcp_server.ClientSession(None, FakeWriter(), "first")
        existing.authenticated = True
        server._sessions.append(existing)

        busy_writer = FakeWriter()
        asyncio.run(server._handle_client(None, busy_writer))
        self.assertEqual(len(server._sessions), 1)
        self.assertIn(b'"BUSY"', busy_writer.lines[0])
        self.assertTrue(busy_writer.closed)

    def test_takeover_notifies_previous_controller(self):
        server = self._make_server()
        old = tcp_server.ClientSession(None, FakeWriter(), "old")
        new = tcp_server.ClientSession(None, FakeWriter(), "new")
        old.authenticated = new.authenticated = True
        server._sessions.extend([old, new])
        asyncio.run(server._grant_controller(old))
        asyncio.run(server._grant_controller(new))

        self.assertTrue(new.is_controller)
        self.assertFalse(old.is_controller)
        self.assertIn(b'"role_changed"', old.writer.lines[0])
        self.assertIn(b'"observer"', old.writer.lines[0])

    def test_wrap_safe_ticks_and_heartbeat_expiry(self):
        mask = (1 << 30) - 1
        half = 1 << 29

        class MicroPythonTicks:
            def ticks_ms(self):
                return 0

            def ticks_us(self):
                return 0

            def ticks_diff(self, a, b):
                return ((a - b + half) & mask) - half

            def ticks_add(self, a, b):
                return (a + b) & mask

        with patch.object(timebase, "time", MicroPythonTicks()):
            self.assertEqual(timebase.ticks_diff(10, mask - 90), 101)
            self.assertEqual(timebase.ticks_add(mask - 50, 100), 49)
            self.assertFalse(tcp_server.heartbeat_expired(10, mask - 90, 500))
            self.assertTrue(tcp_server.heartbeat_expired(600, mask - 90, 500))


if __name__ == "__main__":
    unittest.main()
