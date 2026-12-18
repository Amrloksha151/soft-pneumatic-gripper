"""
control/state_machine.py - Explicit, testable Finite State Machine (FSM).

States:
  BOOT   -> initial startup state before hardware/safety init completes
  IDLE   -> safe stationary state, ready to enter AUTO or MANUAL
  AUTO   -> autonomous command queue / Colab AI control
  MANUAL -> continuous desktop/controller intent with strict deadman timer
  FAULT  -> safety fault triggered; actuators safe, requires explicit `reset`
  ESTOP  -> emergency stop; actuators safe, requires explicit `reset`
"""


class StateMachine:
    """Explicit FSM enforcing valid mode/state transitions."""

    BOOT = "BOOT"
    IDLE = "IDLE"
    AUTO = "AUTO"
    MANUAL = "MANUAL"
    FAULT = "FAULT"
    ESTOP = "ESTOP"

    VALID_STATES = (BOOT, IDLE, AUTO, MANUAL, FAULT, ESTOP)

    def __init__(self):
        self.state = self.BOOT
        self.fault_code = None
        self.fault_message = ""
        self.pending_mode = None  # Requested mode waiting for motion halt

    def mode_name(self):
        """Return logical operating mode ('AUTO', 'MANUAL', or 'NONE')."""
        if self.state in (self.AUTO, self.MANUAL):
            return self.state
        return "NONE"

    def is_operational(self):
        return self.state in (self.IDLE, self.AUTO, self.MANUAL)

    def is_safe_halted(self):
        return self.state in (self.BOOT, self.IDLE, self.FAULT, self.ESTOP)

    def mark_boot_complete(self):
        """Transition BOOT -> IDLE once hardware init succeeds."""
        if self.state != self.BOOT:
            return False, "INVALID_TRANSITION", "Not in BOOT state"
        self.state = self.IDLE
        return True, None, "Boot complete"

    def trigger_estop(self, reason="Operator ESTOP"):
        """Transition ANY state -> ESTOP immediately."""
        self.pending_mode = None
        self.state = self.ESTOP
        self.fault_code = "ESTOP"
        self.fault_message = str(reason)
        return True

    def trigger_fault(self, code, message):
        """Transition non-ESTOP state -> FAULT (ESTOP remains dominant)."""
        self.pending_mode = None
        if self.state == self.ESTOP:
            return False
        self.state = self.FAULT
        self.fault_code = str(code)
        self.fault_message = str(message)
        return True

    def reset(self, motion_stopped=True):
        """Explicit reset from FAULT or ESTOP -> IDLE (only if motion is stopped)."""
        if self.state not in (self.FAULT, self.ESTOP):
            return False, "NOT_IN_FAULT", "Reset only valid in FAULT or ESTOP"
        if not motion_stopped:
            return False, "MOTION_ACTIVE", "Wait until all motion has stopped before reset"
        self.fault_code = None
        self.fault_message = ""
        self.pending_mode = None
        self.state = self.IDLE
        return True, None, "Reset to IDLE"

    def request_mode(self, target_mode, motion_stopped=True):
        """
        Request transition to IDLE, AUTO, or MANUAL.
        Mode switching is only allowed when all motion is stopped; if motion is
        currently active, stores `pending_mode` so the controller can ramp to a
        halt first and then call `complete_pending_mode(True)`.
        """
        if target_mode not in (self.IDLE, self.AUTO, self.MANUAL):
            return False, "INVALID_MODE", "Unknown target mode: " + str(target_mode)
        if self.state in (self.FAULT, self.ESTOP):
            return False, "FAULT_ACTIVE", "Clear FAULT/ESTOP via reset first"
        if self.state == self.BOOT:
            return False, "BOOTING", "System still booting"
        if self.state == target_mode:
            self.pending_mode = None
            return True, None, "Already in " + target_mode

        if not motion_stopped:
            self.pending_mode = target_mode
            return True, "RAMPING_TO_HALT", "Ramping motion to halt before switching to " + target_mode

        self.pending_mode = None
        self.state = target_mode
        return True, None, "Switched to " + target_mode

    def complete_pending_mode(self, motion_stopped):
        """Finalize a deferred mode switch once motion has ramped to zero."""
        if self.pending_mode is None or not motion_stopped:
            return False
        if self.state in (self.FAULT, self.ESTOP, self.BOOT):
            self.pending_mode = None
            return False
        self.state = self.pending_mode
        self.pending_mode = None
        return True
