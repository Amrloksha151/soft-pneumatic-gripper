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
    pump = VacuumPump(
        get_pin_id("pump_pwm"),
        get_pin_id("release_valve", required=False),
    )
    pump.emergency_off()

    servos = {}
    for j in config.JOINT_NAMES:
        jcfg = config.JOINTS[j]
        pin_id = get_pin_id(jcfg["pin_key"])
        if jcfg["kind"] == "positional":
            servos[j] = PositionalServo(j, pin_id, jcfg)
        else:
            servos[j] = ContinuousServo(j, pin_id, jcfg)

    try:
        # 1. LED check
        print("\n[1/5] Blinking status LED...")
        for _ in range(4):
            led.toggle()
            _sleep_ms(200)
        led.set(False)

        # 2. Sensors check
        print("[2/5] Reading pressure sensor & load cell...")
        ps = PressureSensor()
        lc = LoadCell()
        print("  LoadCell driver backend:", lc.backend_name())
        p_raw = ps.read_raw_blocking(timeout_ms=500)
        l_raw = lc.read_raw_blocking(timeout_ms=500)
        print("  Pressure raw:", p_raw, "| LoadCell raw:", l_raw)
        if p_raw is None or l_raw is None:
            print("  WARN: One or more sensors timed out; check wiring/pull-ups.")

        # 3. Low-power pump pulse
        print("[3/5] Low-power pump test (25% duty for 500 ms)...")
        pump.update(0.25, 250, 250)
        _sleep_ms(500)
        pump.emergency_off()
        print("  Pump OFF.")

        # 4. Optional release valve
        if config.HAS_RELEASE_VALVE:
            print("[4/5] Pulsing release valve for 250 ms...")
            pump.set_valve(True)
            _sleep_ms(250)
            pump.set_valve(False)
        else:
            print("[4/5] Release valve disabled (HAS_RELEASE_VALVE=False).")

        # 5. Gentle servo wiggle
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

        print("\nSelf-test complete. All actuators de-energized.")
    finally:
        pump.emergency_off()
        pump.set_valve(False)
        for drv in servos.values():
            drv.detach()


if __name__ == "__main__":
    run()
