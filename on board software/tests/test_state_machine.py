"""Host unit tests for control/state_machine.py."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from control.state_machine import StateMachine


class TestStateMachine(unittest.TestCase):
    def test_boot_and_mode_transitions(self):
        fsm = StateMachine()
        self.assertEqual(fsm.state, StateMachine.BOOT)
        ok, _, _ = fsm.request_mode(StateMachine.MANUAL, motion_stopped=True)
        self.assertFalse(ok)

        fsm.mark_boot_complete()
        self.assertEqual(fsm.state, StateMachine.IDLE)

        ok, _, _ = fsm.request_mode(StateMachine.MANUAL, motion_stopped=True)
        self.assertTrue(ok)
        self.assertEqual(fsm.state, StateMachine.MANUAL)

    def test_mode_switch_deferred_until_motion_stopped(self):
        fsm = StateMachine()
        fsm.mark_boot_complete()
        fsm.request_mode(StateMachine.AUTO, motion_stopped=True)

        ok, code, _ = fsm.request_mode(StateMachine.MANUAL, motion_stopped=False)
        self.assertTrue(ok)
        self.assertEqual(code, "RAMPING_TO_HALT")
        self.assertEqual(fsm.state, StateMachine.AUTO)
        self.assertEqual(fsm.pending_mode, StateMachine.MANUAL)

        fsm.complete_pending_mode(motion_stopped=True)
        self.assertEqual(fsm.state, StateMachine.MANUAL)

    def test_estop_requires_explicit_reset(self):
        fsm = StateMachine()
        fsm.mark_boot_complete()
        fsm.request_mode(StateMachine.AUTO, motion_stopped=True)
        fsm.trigger_estop("Button pressed")
        self.assertEqual(fsm.state, StateMachine.ESTOP)

        ok, _, _ = fsm.request_mode(StateMachine.AUTO, motion_stopped=True)
        self.assertFalse(ok)

        ok, _, _ = fsm.reset(motion_stopped=False)
        self.assertFalse(ok)

        ok, _, _ = fsm.reset(motion_stopped=True)
        self.assertTrue(ok)
        self.assertEqual(fsm.state, StateMachine.IDLE)


if __name__ == "__main__":
    unittest.main()
