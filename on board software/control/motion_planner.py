"""
control/motion_planner.py - Smooth trapezoidal velocity profile planner (AUTO)
and acceleration-limited manual jog planner (MANUAL).

Features:
- Per-joint max velocity and max acceleration enforced from config.py.
- Synchronized multi-axis moves (`start_multi_move`) sharing a single duration
  so all joints start and finish together.
- Manual jog pipeline with deadzone, mild exponential curve, precision scaling,
  acceleration limiting, and soft-limit stopping without overshoot.
- Pure Python (no MicroPython-only imports) so host unit tests run directly.
"""

import math
import config
from control.safety import SafetyGuard


def apply_manual_curve(raw_val, deadzone, exponent):
    """Apply symmetric deadzone and exponential response curve to [-1.0, 1.0]."""
    v = max(-1.0, min(1.0, float(raw_val)))
    mag = abs(v)
    if mag <= deadzone:
        return 0.0
    norm = (mag - deadzone) / max(1e-6, 1.0 - deadzone)
    shaped = math.pow(norm, exponent)
    return shaped if v >= 0.0 else -shaped


class MotionPlanner:
    """Generates smooth per-tick joint positions and velocities."""

    def __init__(self, safety=None, cfg=None):
        self.cfg = cfg if cfg is not None else config
        self.safety = safety if safety is not None else SafetyGuard(self.cfg)

        # Preallocated per-joint state dicts (avoid runtime heap churn)
        self.pos = {}
        self.vel = {}
        self.manual_cmd = {}
        self.manual_precision = {}
        self.j3_continuous_ms = 0

        # Active trapezoidal profile per joint (None when idle on that joint)
        self._prof = {}
        for j in self.cfg.JOINT_NAMES:
            jcfg = self.cfg.JOINTS[j]
            self.pos[j] = float(jcfg["assumed_boot_deg"])
            self.vel[j] = 0.0
            self.manual_cmd[j] = 0.0
            self.manual_precision[j] = False
            self._prof[j] = {
                "active": False,
                "start": self.pos[j],
                "target": self.pos[j],
                "dist": 0.0,
                "sign": 1.0,
                "v_cruise": 0.0,
                "a": 1.0,
                "t_acc": 0.0,
                "t_flat": 0.0,
                "t_total": 0.0,
                "elapsed": 0.0,
            }

        self.auto_speed_scale = 1.0

    def is_moving(self):
        """True if any joint has an active profile or non-zero velocity."""
        for j in self.cfg.JOINT_NAMES:
            if self._prof[j]["active"] or abs(self.vel[j]) > 0.05:
                return True
            if abs(self.manual_cmd[j]) > 0.001:
                return True
        return False

    def clear_manual_inputs(self):
        """Zero manual jog inputs (causes smooth deceleration to 0 velocity)."""
        for j in self.cfg.JOINT_NAMES:
            self.manual_cmd[j] = 0.0

    def cancel_auto_profiles(self):
        """Cancel active AUTO trajectories; joints decelerate cleanly via ramp."""
        for j in self.cfg.JOINT_NAMES:
            self._prof[j]["active"] = False

    def halt_immediately(self):
        """Drop all motion intent at the current pose (fault/estop freeze)."""
        self.clear_manual_inputs()
        self.cancel_auto_profiles()
        for j in self.cfg.JOINT_NAMES:
            self.vel[j] = 0.0
        self.j3_continuous_ms = 0

    def set_manual_jog(self, joint, value, rate_scale=1.0, precision=False):
        """Apply deadzone + response curve and queue manual velocity intent."""
        shaped = apply_manual_curve(
            value, self.cfg.MANUAL_DEADZONE, self.cfg.MANUAL_RESPONSE_EXPONENT
        )
        self.manual_cmd[joint] = shaped * float(rate_scale)
        self.manual_precision[joint] = bool(precision)

    def _compute_trap_params(self, dist, v_max, a_max):
        """Compute minimal-time trapezoidal (or triangular) profile parameters."""
        d = abs(dist)
        if d < 1e-4:
            return 0.0, 0.0, 0.0, 0.0
        # Distance needed to accelerate to v_max and decelerate back to 0: v^2 / a
        d_ramp = (v_max * v_max) / a_max
        if d >= d_ramp:
            t_acc = v_max / a_max
            d_flat = d - d_ramp
            t_flat = d_flat / v_max
            v_cruise = v_max
        else:
            # Triangular profile
            v_cruise = math.sqrt(d * a_max)
            t_acc = v_cruise / a_max
            t_flat = 0.0
        t_total = 2.0 * t_acc + t_flat
        return v_cruise, t_acc, t_flat, t_total

    def _scale_trap_to_duration(self, dist, a_max, target_duration):
        """
        Stretch a trapezoidal move to finish at `target_duration` using `a_max`.
        Solves v_cruise from: target_duration = d / v_cruise + v_cruise / a_max.
        """
        d = abs(dist)
        if d < 1e-4 or target_duration <= 0.0:
            return 0.0, 0.0, 0.0, 0.0
        disc = target_duration * target_duration - (4.0 * d) / a_max
        if disc < 0.0:
            return self._compute_trap_params(d, math.sqrt(d * a_max), a_max)
        v_cruise = 0.5 * a_max * (target_duration - math.sqrt(disc))
        t_acc = v_cruise / a_max
        t_flat = max(0.0, target_duration - 2.0 * t_acc)
        return v_cruise, t_acc, t_flat, target_duration

    def start_multi_move(self, targets, speed_scale=1.0, synchronize=True):
        """
        Plan a smooth trapezoidal move for one or more joints.
        When `synchronize=True`, all moved joints finish simultaneously.
        """
        scale = max(0.1, min(1.0, float(speed_scale) * self.auto_speed_scale))
        params = {}
        max_duration = 0.0

        for j, tgt in targets.items():
            safe_tgt = self.safety.clamp_target_angle(j, tgt)
            start = self.pos[j]
            dist = safe_tgt - start
            jcfg = self.cfg.JOINTS[j]
            v_max = jcfg["auto_max_vel_dps"] * scale
            a_max = jcfg["auto_max_accel_dps2"] * scale
            v_c, t_acc, t_flat, t_tot = self._compute_trap_params(dist, v_max, a_max)
            params[j] = (start, safe_tgt, dist, a_max, v_c, t_acc, t_flat, t_tot)
            if t_tot > max_duration:
                max_duration = t_tot

        for j, (start, safe_tgt, dist, a_max, v_c, t_acc, t_flat, t_tot) in params.items():
            p = self._prof[j]
            if abs(dist) < 1e-3:
                p["active"] = False
                self.vel[j] = 0.0
                continue
            if synchronize and max_duration > t_tot and t_tot > 0.0:
                v_c, t_acc, t_flat, t_tot = self._scale_trap_to_duration(dist, a_max, max_duration)
            p["active"] = True
            p["start"] = start
            p["target"] = safe_tgt
            p["dist"] = abs(dist)
            p["sign"] = 1.0 if dist >= 0.0 else -1.0
            p["v_cruise"] = v_c
            p["a"] = a_max
            p["t_acc"] = t_acc
            p["t_flat"] = t_flat
            p["t_total"] = t_tot
            p["elapsed"] = 0.0

        return max_duration

    def step_auto(self, dt_s):
        """
        Advance active AUTO trapezoidal trajectories by `dt_s`.
        Returns True while any joint is still moving.
        """
        any_active = False
        for j in self.cfg.JOINT_NAMES:
            p = self._prof[j]
            if not p["active"]:
                # Ramp down residual velocity safely if cancelled mid-move
                self._decelerate_joint(j, dt_s, self.cfg.JOINTS[j]["auto_max_accel_dps2"])
                if abs(self.vel[j]) > 0.05:
                    any_active = True
                continue

            p["elapsed"] += dt_s
            t = p["elapsed"]
            if t >= p["t_total"]:
                self.pos[j] = self.safety.clamp_target_angle(j, p["target"])
                self.vel[j] = 0.0
                p["active"] = False
                continue

            t_acc = p["t_acc"]
            t_flat = p["t_flat"]
            v_c = p["v_cruise"]
            a = p["a"]
            sign = p["sign"]

            if t < t_acc:
                s = 0.5 * a * t * t
                v = a * t
            elif t < (t_acc + t_flat):
                s_acc = 0.5 * a * t_acc * t_acc
                s = s_acc + v_c * (t - t_acc)
                v = v_c
            else:
                t_dec = p["t_total"] - t
                s = p["dist"] - 0.5 * a * t_dec * t_dec
                v = a * t_dec

            self.pos[j] = self.safety.clamp_target_angle(j, p["start"] + sign * s)
            self.vel[j] = sign * v
            any_active = True

        return any_active

    def _decelerate_joint(self, j, dt_s, a_max):
        v = self.vel[j]
        if abs(v) <= 1e-4:
            self.vel[j] = 0.0
            return
        dv = a_max * dt_s
        if abs(v) <= dv:
            self.vel[j] = 0.0
        elif v > 0.0:
            self.vel[j] = v - dv
        else:
            self.vel[j] = v + dv
        if self.cfg.JOINTS[j]["kind"] == "positional":
            self.pos[j] = self.safety.clamp_target_angle(j, self.pos[j] + self.vel[j] * dt_s)

    def step_manual(self, dt_s):
        """
        Advance MANUAL jog velocities with acceleration limiting and soft-limit
        stopping without overshoot.
        """
        for j in self.cfg.JOINT_NAMES:
            jcfg = self.cfg.JOINTS[j]
            v_max = (
                jcfg["manual_precision_vel_dps"]
                if self.manual_precision[j]
                else jcfg["manual_max_vel_dps"]
            )
            a_max = jcfg["manual_max_accel_dps2"]
            v_target = self.manual_cmd[j] * v_max

            # Prevent driving further past soft limits
            pos = self.pos[j]
            if pos <= jcfg["min_deg"] and v_target < 0.0:
                v_target = 0.0
            elif pos >= jcfg["max_deg"] and v_target > 0.0:
                v_target = 0.0

            # Compute stopping distance check so positional joints stop at soft limit
            if v_target > 0.0:
                rem = jcfg["max_deg"] - pos
                v_stop_cap = math.sqrt(max(0.0, 2.0 * a_max * rem))
                if v_target > v_stop_cap:
                    v_target = v_stop_cap
            elif v_target < 0.0:
                rem = pos - jcfg["min_deg"]
                v_stop_cap = math.sqrt(max(0.0, 2.0 * a_max * rem))
                if v_target < -v_stop_cap:
                    v_target = -v_stop_cap

            # Acceleration limiting
            dv = v_target - self.vel[j]
            max_dv = a_max * dt_s
            if dv > max_dv:
                self.vel[j] += max_dv
            elif dv < -max_dv:
                self.vel[j] -= max_dv
            else:
                self.vel[j] = v_target

            if jcfg["kind"] == "positional":
                next_pos = pos + self.vel[j] * dt_s
                clamped = self.safety.clamp_target_angle(j, next_pos)
                if clamped != next_pos:
                    self.vel[j] = 0.0
                self.pos[j] = clamped

    def step_ramp_to_halt(self, dt_s):
        """Decelerate all joints smoothly to 0 velocity (used on deadman/stop/mode switch)."""
        self.clear_manual_inputs()
        self.cancel_auto_profiles()
        moving = False
        for j in self.cfg.JOINT_NAMES:
            self._decelerate_joint(j, dt_s, self.cfg.JOINTS[j]["manual_max_accel_dps2"])
            if abs(self.vel[j]) > 0.05:
                moving = True
        return moving
