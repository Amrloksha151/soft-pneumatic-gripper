"""
calibrate.py - Interactive calibration utility saved to `calib.json` with CRC32.

Run from MicroPython REPL (`import calibrate; calibrate.run()`).
Always perform initial servo calibration with linkages DISCONNECTED.
"""

import time
import config
from calib_store import load_calibration, save_calibration
from hal.board import get_pin_id
from drivers.servo import PositionalServo
from drivers.continuous_servo import ContinuousServo
from drivers.pressure_sensor import PressureSensor
from drivers.loadcell import LoadCell


def _avg_sensor(sensor, samples=10):
    vals = []
    for _ in range(samples):
        v = sensor.read_raw_blocking(timeout_ms=400)
        if v is not None:
            vals.append(v)
        if hasattr(time, "sleep_ms"):
            time.sleep_ms(20)
        else:
            time.sleep(0.02)
    if not vals:
        return None
    return sum(vals) / len(vals)


def _calibrate_positional(jname, data):
    jcfg = config.JOINTS[jname]
    drv = PositionalServo(jname, get_pin_id(jcfg["pin_key"]), jcfg)
    print("\n--- Calibrating positional joint %s ---" % jname)
    print("Enter pulse width in us (500..2500) to jog, or commands:")
    print("  min <us>, max <us>, home <deg>, inv <0|1>, done")
    entry = data["joints"].setdefault(jname, {})
    try:
        drv.attach(jcfg["home_deg"])
        while True:
            cmd = input("%s> " % jname).strip().split()
            if not cmd:
                continue
            if cmd[0] == "done":
                break
            elif cmd[0].isdigit():
                us = int(cmd[0])
                print("Applied %d us" % drv.write_us(us))
            elif cmd[0] == "min" and len(cmd) == 2:
                entry["min_us"] = max(500, min(2500, int(cmd[1])))
                print("Saved min_us =", entry["min_us"])
            elif cmd[0] == "max" and len(cmd) == 2:
                entry["max_us"] = max(500, min(2500, int(cmd[1])))
                print("Saved max_us =", entry["max_us"])
            elif cmd[0] == "home" and len(cmd) == 2:
                entry["home_deg"] = float(cmd[1])
                print("Saved home_deg =", entry["home_deg"])
            elif cmd[0] == "inv" and len(cmd) == 2:
                entry["inverted"] = bool(int(cmd[1]))
                print("Saved inverted =", entry["inverted"])
            else:
                print("Unknown command.")
    finally:
        drv.detach()


def _calibrate_j3(data):
    jcfg = config.JOINTS["J3"]
    drv = ContinuousServo("J3", get_pin_id(jcfg["pin_key"]), jcfg)
    entry = data["joints"].setdefault("J3", {})
    print("\n--- Calibrating J3 continuous servo ---")
    print("Commands: us <val> | neutral <us> | deadband <us> | speed <norm> <dps> | done")
    table = list(entry.get("speed_table", jcfg["speed_table"]))
    try:
        drv.attach()
        while True:
            cmd = input("J3> ").strip().split()
            if not cmd:
                continue
            if cmd[0] == "done":
                break
            elif cmd[0] == "us" and len(cmd) == 2:
                drv.write_us(int(cmd[1]))
            elif cmd[0] == "neutral" and len(cmd) == 2:
                entry["neutral_us"] = int(cmd[1])
                drv.write_us(entry["neutral_us"])
                print("Saved neutral_us =", entry["neutral_us"])
            elif cmd[0] == "deadband" and len(cmd) == 2:
                entry["deadband_us"] = int(cmd[1])
                print("Saved deadband_us =", entry["deadband_us"])
            elif cmd[0] == "speed" and len(cmd) == 3:
                s = float(cmd[1])
                dps = float(cmd[2])
                table = [p for p in table if abs(p[0] - s) > 1e-3]
                table.append([s, dps])
                table.sort(key=lambda x: x[0])
                entry["speed_table"] = table
                print("Updated speed_table:", table)
            else:
                print("Unknown command.")
    finally:
        drv.detach()


def _calibrate_pressure(data):
    ps = PressureSensor()
    print("\n--- Calibrating Pressure Sensor (%s) ---" % ps.sensor_type)
    input("Ensure gripper is vented to atmosphere (0 kPa), then press Enter...")
    zero = _avg_sensor(ps, 15)
    if zero is None:
        print("Sensor read timeout!")
        return
    print("Zero raw =", zero)
    pres = data.setdefault("pressure", {})
    pres["zero_offset"] = zero

    known_str = input("Optional: apply known vacuum (kPa) and enter value (or Enter to skip): ").strip()
    if known_str:
        known_kpa = float(known_str)
        raw_vac = _avg_sensor(ps, 15)
        if raw_vac is not None and abs(raw_vac - zero) > 1e-6:
            scale = known_kpa / (raw_vac - zero)
            pres["scale_kpa_per_unit"] = scale
            print("Saved scale_kpa_per_unit =", scale)


def _calibrate_loadcell(data):
    lc = LoadCell()
    print("\n--- Calibrating 10 kg Load Cell ---")
    input("Remove all weight from gripper, then press Enter to tare...")
    tare = _avg_sensor(lc, 15)
    if tare is None:
        print("Load cell read timeout!")
        return
    print("Tare raw =", tare)
    entry = data.setdefault("loadcell", {})
    entry["tare_offset"] = tare

    w_str = input("Place a known weight (kg, e.g. 0.5) and enter mass (or Enter to skip): ").strip()
    if w_str:
        mass_kg = float(w_str)
        raw_w = _avg_sensor(lc, 15)
        if raw_w is not None and mass_kg > 0:
            scale = (raw_w - tare) / mass_kg
            entry["scale_counts_per_kg"] = scale
            print("Saved scale_counts_per_kg =", scale)


def run():
    existing, status = load_calibration(config.CALIB_FILE_PATH)
    data = existing if status == "ok" and existing else {"joints": {}, "pressure": {}, "loadcell": {}}
    print("Loaded %s (status=%s)" % (config.CALIB_FILE_PATH, status))

    while True:
        print("\n=== GATE CALIBRATION MENU ===")
        print("1. Calibrate J1 (Base)")
        print("2. Calibrate J2 (Shoulder)")
        print("3. Calibrate J3 (Continuous Middle)")
        print("4. Calibrate J4 (Wrist)")
        print("5. Calibrate Pressure Sensor")
        print("6. Calibrate Load Cell")
        print("7. Save & Exit")
        print("0. Exit WITHOUT saving")
        choice = input("Select: ").strip()
        if choice in ("1", "2", "4"):
            jname = {"1": "J1", "2": "J2", "4": "J4"}[choice]
            if config.subsystem_enabled("actuation", "servos"):
                _calibrate_positional(jname, data)
            else:
                print("Servo subsystem disabled in config.SUBSYSTEMS - cannot calibrate", jname)
        elif choice == "3":
            if config.subsystem_enabled("actuation", "servos"):
                _calibrate_j3(data)
            else:
                print("Servo subsystem disabled in config.SUBSYSTEMS - cannot calibrate J3")
        elif choice == "5":
            if config.subsystem_enabled("sensing", "pressure"):
                _calibrate_pressure(data)
            else:
                print("Pressure sensor disabled in config.SUBSYSTEMS - cannot calibrate")
        elif choice == "6":
            if config.subsystem_enabled("sensing", "loadcell"):
                _calibrate_loadcell(data)
            else:
                print("Load cell disabled in config.SUBSYSTEMS - cannot calibrate")
        elif choice == "7":
            save_calibration(config.CALIB_FILE_PATH, data)
            print("Saved calibration with CRC32 to", config.CALIB_FILE_PATH)
            break
        elif choice == "0":
            print("Exited without saving.")
            break


if __name__ == "__main__":
    run()
