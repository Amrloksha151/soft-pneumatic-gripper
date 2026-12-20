"""
selftest.py - Interactive low-power on-device hardware self-test.

Run from MicroPython REPL (`import selftest; selftest.run()`).
Prompts for operator confirmation before energizing servos or the pump.
"""

import time
import config
from hal.board import StatusLED, get_firmware_version_str, get_pin_id
from drivers.servo import PositionalServo
from drivers.continuous_servo import ContinuousServo
from drivers.pump import VacuumPump
from drivers.pressure_sensor import PressureSensor
from drivers.loadcell import LoadCell


def _sleep_ms(ms):
    if hasattr(time, "sleep_ms"):
        time.sleep_ms(ms)
    else:
        time.sleep(ms / 1000.0)


def run():
    print("=== GATE HARDWARE SELF-TEST ===")
    print("Board:", config.ACTIVE_PROFILE["name"])
    print("Firmware:", get_firmware_version_str())
    print("WARNING: Ensure servos are DETACHED from the arm linkage and pump intake is clear.")
    ans = input("Type 'YES' to start low-power self-test: ").strip()
    if ans != "YES":
        print("Aborted.")
        return

    led = StatusLED()

    # Resolve enabled subsystems once (respects config.SUBSYSTEMS).
    pump_enabled = config.subsystem_enabled("actuation", "pump")
    valve_enabled = config.subsystem_enabled("actuation", "valve") and config.HAS_RELEASE_VALVE
    servos_enabled = config.subsystem_enabled("actuation", "servos")
    pressure_enabled = config.subsystem_enabled("sensing", "pressure")
    loadcell_enabled = config.subsystem_enabled("sensing", "loadcell")
    status_led_enabled = config.subsystem_enabled("system", "status_led")

    pump = None
    if pump_enabled:
        valve_pin = get_pin_id("release_valve", required=False) if valve_enabled else None
        pump = VacuumPump(get_pin_id("pump_pwm"), valve_pin, valve_enabled=valve_enabled)
        pump.emergency_off()

    servos = {}
    if servos_enabled:
        for j in config.JOINT_NAMES:
            jcfg = config.JOINTS[j]
            pin_id = get_pin_id(jcfg["pin_key"])
            if jcfg["kind"] == "positional":
                servos[j] = PositionalServo(j, pin_id, jcfg)
            else:
                servos[j] = ContinuousServo(j, pin_id, jcfg)

    try:
        # 1. LED check
        if status_led_enabled:
            print("\n[1/5] Blinking status LED...")
            for _ in range(4):
                led.toggle()
                _sleep_ms(200)
            led.set(False)
        else:
            print("\n[1/5] Status LED subsystem disabled - skipped.")

        # 2. Sensors check
        if pressure_enabled or loadcell_enabled:
            print("[2/5] Reading enabled sensors...")
            if pressure_enabled:
                ps = PressureSensor()
                p_raw = ps.read_raw_blocking(timeout_ms=500)
                print("  Pressure raw:", p_raw)
                if p_raw is None:
                    print("  WARN: Pressure sensor timed out; check wiring/pull-ups.")
            else:
                print("  Pressure sensor disabled - skipped.")
            if loadcell_enabled:
                lc = LoadCell()
                print("  LoadCell driver backend:", lc.backend_name())
                l_raw = lc.read_raw_blocking(timeout_ms=500)
                print("  LoadCell raw:", l_raw)
                if l_raw is None:
                    print("  WARN: Load cell timed out; check wiring/pull-ups.")
            else:
                print("  Load cell disabled - skipped.")
        else:
            print("[2/5] Sensing subsystem disabled - skipped.")

        # 3. Low-power pump pulse
        if pump is not None:
            print("[3/5] Low-power pump test (25% duty for 500 ms)...")
            pump.update(0.25, 250, 250)
            _sleep_ms(500)
            pump.emergency_off()
            print("  Pump OFF.")
        else:
            print("[3/5] Pump subsystem disabled - skipped.")

        # 4. Optional release valve
        if pump is not None and valve_enabled:
            print("[4/5] Pulsing release valve for 250 ms...")
            pump.set_valve(True)
            _sleep_ms(250)
            pump.set_valve(False)
        else:
            print("[4/5] Release valve disabled - skipped.")

        # 5. Gentle servo wiggle
        if servos_enabled:
            print("[5/5] Gentle servo test (+/- 5 deg / low speed)...")
            for j in config.JOINT_NAMES:
                jcfg = config.JOINTS[j]
                drv = servos[j]
                print("  Testing", j)
                if jcfg["kind"] == "positional":
                    home = jcfg["home_deg"]
                    drv.attach(home)
                    _sleep_ms(200)
                    drv.write_deg(home + 5.0)
                    _sleep_ms(300)
                    drv.write_deg(home - 5.0)
                    _sleep_ms(300)
                    drv.write_deg(home)
                    _sleep_ms(250)
                    drv.detach()
                else:
                    drv.attach()
                    _sleep_ms(150)
                    drv.write_speed(0.15, 0.02, 0)
                    _sleep_ms(300)
                    drv.stop()
                    _sleep_ms(150)
                    drv.detach()
        else:
            print("[5/5] Servo subsystem disabled - skipped.")

        print("\nSelf-test complete. All enabled actuators de-energized.")
    finally:
        if pump is not None:
            pump.emergency_off()
            pump.set_valve(False)
        for drv in servos.values():
            drv.detach()


if __name__ == "__main__":
    run()
