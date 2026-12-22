"""
control/safety.py - Single authoritative safety gate.

Every incoming command, target angle, velocity, servo pulse, vacuum request,
and sensor limit check passes through this module. No host-external hardware
dependencies so it can be unit-tested directly on a PC.
"""

import math
import config


def is_finite_number(val):
    """True for int/float (excluding bool) that are neither NaN nor Inf."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return not (math.isnan(val) or math.isinf(val))


class SafetyGuard:
    """Centralized safety validator and runtime limiter."""

    def __init__(self, cfg=None):
        self.cfg = cfg if cfg is not None else config

    # ------------------------------------------------------------------
    # Joint & Motion Validation (reject bad inputs with explicit codes)
    # ------------------------------------------------------------------
    def validate_joint_name(self, joint):
        if not isinstance(joint, str) or joint not in self.cfg.JOINTS:
            return False, "INVALID_JOINT", "Unknown joint: " + str(joint)
        return True, None, None

    def validate_target_angle(self, joint, deg):
        """Validate absolute joint target against configured soft limits."""
        ok, code, msg = self.validate_joint_name(joint)
        if not ok:
            return False, code, msg
        if not is_finite_number(deg):
            return False, "INVALID_VALUE", "%s target must be a finite number" % joint
        jcfg = self.cfg.JOINTS[joint]
        d = float(deg)
        if d < jcfg["min_deg"] or d > jcfg["max_deg"]:
            return (
                False,
                "OUT_OF_RANGE",
                "%s target %.2f deg outside soft limits [%.1f, %.1f]"
                % (joint, d, jcfg["min_deg"], jcfg["max_deg"]),
            )
        return True, None, d

    def clamp_target_angle(self, joint, deg):
        """Clamp angle safely within [min_deg, max_deg] (for internal planners)."""
        jcfg = self.cfg.JOINTS[joint]
        d = float(deg)
        if d < jcfg["min_deg"]:
            return float(jcfg["min_deg"])
        if d > jcfg["max_deg"]:
            return float(jcfg["max_deg"])
        return d

    def validate_speed_scale(self, scale):
        """Validate AUTO speed scale in [0.10, 1.00] (10% to 100%)."""
        if scale is None:
            return True, None, 1.0
        if not is_finite_number(scale):
            return False, "INVALID_VALUE", "speed_scale must be a finite number"
        s = float(scale)
        if s < 0.1 or s > 1.0:
            return False, "OUT_OF_RANGE", "speed_scale must be within [0.1, 1.0]"
        return True, None, s

    def validate_move_abs(self, payload):
        """Validate `move_abs` or `move_multi` payload `{targets: {J1: deg, ...}, speed_scale?}`."""
        if not isinstance(payload, dict):
            return False, "INVALID_PAYLOAD", "Payload must be an object"
        targets = payload.get("targets")
        if not isinstance(targets, dict) or not targets:
            return False, "INVALID_PAYLOAD", "targets must be a non-empty map"
        ok, code, scale = self.validate_speed_scale(payload.get("speed_scale"))
        if not ok:
            return False, code, scale
        cleaned = {}
        for j, val in targets.items():
            ok, code, res = self.validate_target_angle(j, val)
            if not ok:
                return False, code, res
            cleaned[j] = res
        return True, None, {"targets": cleaned, "speed_scale": scale}

    def validate_move_rel(self, payload, current_positions):
        """Validate `move_rel` deltas against current pose + soft limits."""
        if not isinstance(payload, dict):
            return False, "INVALID_PAYLOAD", "Payload must be an object"
        deltas = payload.get("deltas")
        if not isinstance(deltas, dict) or not deltas:
            return False, "INVALID_PAYLOAD", "deltas must be a non-empty map"
        ok, code, scale = self.validate_speed_scale(payload.get("speed_scale"))
        if not ok:
            return False, code, scale
        resolved = {}
        for j, delta in deltas.items():
            ok, code, msg = self.validate_joint_name(j)
            if not ok:
                return False, code, msg
            if not is_finite_number(delta):
                return False, "INVALID_VALUE", "%s delta must be a finite number" % j
            target = float(current_positions[j]) + float(delta)
            ok, code, res = self.validate_target_angle(j, target)
            if not ok:
                return False, code, res
            resolved[j] = res
        return True, None, {"targets": resolved, "speed_scale": scale}

    def validate_manual_jog(self, payload):
        """Validate MANUAL `jog` command `{joint, value, rate_scale?, precision?}`."""
        if not isinstance(payload, dict):
            return False, "INVALID_PAYLOAD", "Jog payload must be an object"
        ok, code, msg = self.validate_joint_name(payload.get("joint"))
        if not ok:
            return False, code, msg
        joint = payload["joint"]

        # Accept either `value` (-1.0..1.0) or `direction` (-1|0|1)
        raw_val = payload.get("value", payload.get("direction"))
        if not is_finite_number(raw_val):
            return False, "INVALID_VALUE", "Jog value/direction must be a finite number"
        val = float(raw_val)
        if val < -1.0 or val > 1.0:
            return False, "OUT_OF_RANGE", "Jog value must be within [-1.0, 1.0]"

        rate_scale = payload.get("rate_scale", 1.0)
        if not is_finite_number(rate_scale):
            return False, "INVALID_VALUE", "rate_scale must be finite"
        rs = float(rate_scale)
        if rs < 0.05 or rs > 1.0:
            return False, "OUT_OF_RANGE", "rate_scale must be within [0.05, 1.0]"

        precision = bool(payload.get("precision", False))
        return True, None, {"joint": joint, "value": val, "rate_scale": rs, "precision": precision}

    # ------------------------------------------------------------------
    # Vacuum & Sequence Validation
    # ------------------------------------------------------------------
    def validate_vacuum_target_kpa(self, kpa):
        """Validate target vacuum magnitude (0 <= kpa <= PRESSURE_HARD_CUTOFF_KPA)."""
        if not is_finite_number(kpa):
            return False, "INVALID_VALUE", "target_vacuum_kpa must be a finite number"
        v = float(kpa)
        if v < 0.0 or v > self.cfg.PRESSURE_HARD_CUTOFF_KPA:
            return (
                False,
                "OUT_OF_RANGE",
                "target_vacuum_kpa %.2f outside [0.0, %.1f]"
                % (v, self.cfg.PRESSURE_HARD_CUTOFF_KPA),
            )
        return True, None, v

    def validate_grip_payload(self, payload):
        """Validate AUTO `grip` command."""
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            return False, "INVALID_PAYLOAD", "grip payload must be an object"
        kpa = payload.get("target_vacuum_kpa", self.cfg.VACUUM_DEFAULT_TARGET_KPA)
        ok, code, res = self.validate_vacuum_target_kpa(kpa)
        if not ok:
            return False, code, res
        timeout_ms = payload.get("timeout_ms", self.cfg.VACUUM_DEFAULT_TIMEOUT_MS)
        if not is_finite_number(timeout_ms) or timeout_ms <= 0 or timeout_ms > 30000:
            return False, "OUT_OF_RANGE", "timeout_ms must be in (0, 30000]"
        return True, None, {"target_vacuum_kpa": res, "timeout_ms": int(timeout_ms)}

    def validate_release_payload(self, payload):
        """Validate AUTO `release` command `{mode: 'vent' | 'pulse'}`."""
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            return False, "INVALID_PAYLOAD", "release payload must be an object"
        mode = payload.get("mode", "vent")
        if mode not in ("vent", "pulse"):
            return False, "INVALID_VALUE", "release mode must be 'vent' or 'pulse'"
        return True, None, {"mode": mode}

    def validate_sequence(self, steps, assumed_pose):
        """
        Validate an entire `queue_sequence` step list up front at upload time.
        Simulates relative moves across steps so offline sequences cannot drift
        past soft limits later.
        """
        if not isinstance(steps, list) or not steps:
            return False, "INVALID_PAYLOAD", "steps must be a non-empty list"
        if len(steps) > self.cfg.AUTO_QUEUE_MAX_LEN:
            return (
                False,
                "QUEUE_LIMIT",
                "Sequence exceeds max length (%d)" % self.cfg.AUTO_QUEUE_MAX_LEN,
            )

        sim_pose = dict(assumed_pose)
        validated = []
        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                return False, "INVALID_PAYLOAD", "Step %d must be an object" % idx
            cmd = step.get("cmd")
            pl = step.get("payload", {})
            if cmd in ("move_abs", "move_multi"):
                ok, code, cleaned = self.validate_move_abs(pl)
                if not ok:
                    return False, code, "Step %d: %s" % (idx, cleaned)
                for j, tgt in cleaned["targets"].items():
                    sim_pose[j] = tgt
                validated.append({"cmd": cmd, "payload": cleaned})
            elif cmd == "move_rel":
                ok, code, cleaned = self.validate_move_rel(pl, sim_pose)
                if not ok:
                    return False, code, "Step %d: %s" % (idx, cleaned)
                for j, tgt in cleaned["targets"].items():
                    sim_pose[j] = tgt
                validated.append({"cmd": "move_multi", "payload": cleaned})
            elif cmd == "grip":
                ok, code, cleaned = self.validate_grip_payload(pl)
                if not ok:
                    return False, code, "Step %d: %s" % (idx, cleaned)
                validated.append({"cmd": "grip", "payload": cleaned})
            elif cmd == "release":
                ok, code, cleaned = self.validate_release_payload(pl)
                if not ok:
                    return False, code, "Step %d: %s" % (idx, cleaned)
                validated.append({"cmd": "release", "payload": cleaned})
            elif cmd == "home":
                for j in self.cfg.JOINT_NAMES:
                    sim_pose[j] = self.cfg.JOINTS[j]["home_deg"]
                validated.append({"cmd": "home", "payload": {}})
            elif cmd == "wait":
                ms = pl.get("ms", 0) if isinstance(pl, dict) else 0
                if not is_finite_number(ms) or ms < 0 or ms > 30000:
                    return False, "OUT_OF_RANGE", "Step %d: wait ms must be 0..30000" % idx
                validated.append({"cmd": "wait", "payload": {"ms": int(ms)}})
            else:
                return False, "UNKNOWN_CMD", "Step %d: unsupported sequence cmd '%s'" % (idx, str(cmd))

        return True, None, validated

    # ------------------------------------------------------------------
    # Runtime Slew, Continuous-Servo & Sensor Fault Enforcement
    # ------------------------------------------------------------------
    def clamp_pulse_slew(self, joint, prev_us, desired_us):
        """Hard pulse-width slew limiter + physical pulse bounds per control tick."""
        jcfg = self.cfg.JOINTS[joint]
        max_step = int(jcfg["max_pulse_slew_us_per_tick"])
        delta = int(round(desired_us)) - int(round(prev_us))
        if delta > max_step:
            next_us = int(round(prev_us)) + max_step
        elif delta < -max_step:
            next_us = int(round(prev_us)) - max_step
        else:
            next_us = int(round(desired_us))

        pmin = int(jcfg.get("physical_min_us", 500))
        pmax = int(jcfg.get("physical_max_us", 2500))
        if next_us < pmin:
            next_us = pmin
        elif next_us > pmax:
            next_us = pmax
        return next_us

    def enforce_j3_limits(self, estimated_deg, speed_norm, continuous_run_ms):
        """
        Enforce soft limits on estimated J3 angle and max continuous run duration.
        Returns `(safe_speed, fault_code)`.
        """
        jcfg = self.cfg.JOINTS["J3"]
        s = max(-1.0, min(1.0, float(speed_norm)))
        if estimated_deg <= jcfg["min_deg"] and s < 0.0:
            s = 0.0
        elif estimated_deg >= jcfg["max_deg"] and s > 0.0:
            s = 0.0

        if abs(s) > 0.01 and continuous_run_ms > jcfg.get("max_continuous_run_ms", 8000):
            return 0.0, "J3_MAX_CONTINUOUS_RUN"
        return s, None

    def check_sensors_and_vacuum(self, pressure_kpa, pressure_stale, load_kg, load_stale, pressure_required):
        """
        Evaluate sensor health, pressure ceiling, and load cell overload.
        Pressure is required while pumping, closed-loop holding, or holding an object.
        Returns `(fault_code, fault_msg)` or `(None, None)`.
        """
        if pressure_stale and pressure_required:
            return "PRESSURE_SENSOR_FAIL", "Pressure sensor stale while pressure is needed"
        if load_stale:
            return "LOADCELL_SENSOR_FAIL", "Load cell sensor read failed/stale"
        if pressure_kpa >= self.cfg.PRESSURE_HARD_CUTOFF_KPA and pressure_required:
            return (
                "OVER_VACUUM",
                "Vacuum %.2f kPa reached safety ceiling %.1f kPa"
                % (pressure_kpa, self.cfg.PRESSURE_HARD_CUTOFF_KPA),
            )
        if abs(load_kg) >= self.cfg.LOADCELL_OVERLOAD_KG:
            return (
                "LOAD_OVERLOAD",
                "Load %.2f kg exceeded overload threshold %.1f kg"
                % (load_kg, self.cfg.LOADCELL_OVERLOAD_KG),
            )
        return None, None
