<div align="center">

<img src="docs/assets/hero-banner.png" alt="GATE — AI Pneumatic Gripper firmware" width="880">

<img src="docs/assets/badges.png" alt="MicroPython v1.24+, 50 Hz control, RP2350 / ESP32-S3, UDP 47800, TCP 47801, protocol v1" width="760">

### A four-joint arm, a vacuum cup, and a nervous system that refuses to panic when the Wi-Fi dies.

</div>

---

## Meet GATE

<img src="docs/assets/emblem.png" alt="GATE emblem" width="150" align="right">

GATE is the firmware living inside a soft pneumatic gripper: a 4-joint robotic arm with a suction cup on the end. It runs on a **Raspberry Pi Pico 2 W** (or an **ESP32-S3**), talks to a desktop app over TCP, hunts for objects with a camera and AI, and — most importantly — keeps its cool when the connection vanishes mid-pick.

Think of it as a tiny, stubborn robot brain:

- **Fast:** a fixed **50 Hz** control loop. No jitter, no drama.
- **Safe:** hard vacuum ceilings, overload cutoffs, deadman switches, and an ESTOP that actually means stop.
- **Offline-capable:** lose the link in AUTO and it *finishes the job*, then replays every event when you reconnect.
- **Configurable:** flip one dictionary and bring subsystems up one at a time — no hardware? No problem.

> **Board switching:** set `BOARD = "PICO2_W"` or `"ESP32_S3"` in [`config.py`](config.py). Nothing else changes.

---

<details>
<summary><b>Table of contents</b> (click to expand)</summary>

1. [Minimum runtime & dependencies](#1-minimum-runtime--dependencies)
2. [Architecture & task data flow](#2-architecture--task-data-flow)
   - [2.5 Subsystem enable/disable flags](#25-subsystem-enable--disable-flags)
3. [Fault vs. offline behavior](#3-fault-vs-offline-behavior)
4. [Wiring tables](#4-wiring-tables)
5. [First power-on & calibration](#5-first-power-on--calibration-procedure)
6. [Test plan](#6-test-plan)

</details>

---

## 1. Minimum runtime & dependencies

| Requirement | Minimum | Notes |
|---|---|---|
| Pico 2 W | MicroPython **v1.24.0+** | `RPI_PICO2_W` build with RP2350 + CYW43 WiFi support |
| ESP32-S3 | MicroPython **v1.24.0+** | `ESP32_GENERIC_S3` build |

Optional `mip` packages (see [`requirements.txt`](requirements.txt)):

```bash
mpremote mip install github:robert-hh/hx711/hx711_pio.py
mpremote mip install requests
```

> **PWM duty API:** Both `rp2` (RP2350) and `esp32` (ESP32-S3) support `duty_ns` and `duty_u16` in MicroPython v1.24+. This firmware commits each channel to one mode in [`hal/pwm.py`](hal/pwm.py): **50 Hz servos use `duty_ns`**, the **20 kHz pump uses `duty_u16`**.
>
> **HX711 PIO on RP2350:** `robert-hh/hx711` (`hx711_pio.py`) runs on RP2350 PIO blocks. Reads in [`drivers/hx711.py`](drivers/hx711.py) are guarded by `is_ready()` (`DOUT == 0`) so the 50 Hz loop never blocks on a 10/80 Hz conversion — and the RP2350-E9 internal pull-down erratum is sidestepped by never enabling `PULL_DOWN`.

---

## 2. Architecture & task data flow

Commands go down, telemetry comes up. The whole show runs on one cooperative `uasyncio` event loop:

<img src="docs/assets/data-flow.gif" alt="Animated diagram: commands flow from the desktop app to the Pico to the arm; telemetry flows back" width="720">

<details>
<summary>Text version of the diagram</summary>

```text
+-------------------------------------------------------------------------+
|                           uasyncio Event Loop                           |
|                                                                         |
|  +------------------+   +--------------------+   +-------------------+  |
|  | WiFiManager      |   | DiscoveryService   |   | ColabClient       |  |
|  | (STA + PM_NONE)  |-->| UDP 47800 Beacons  |   | Async HTTP/HTTPS  |  |
|  +------------------+   +--------------------+   +---------+---------+  |
|                                                            |            |
|  +------------------+                                      v            |
|  | TcpControlServer |----(Auth SHA-256)---->[ SafetyGuard ]             |
|  | NDJSON :47801    |<--- Telemetry (15Hz)   (safety.py)                |
|  +--------+---------+                             |                     |
|           |                                       v                     |
|           +--------------------------->[ RobotController (50 Hz) ]      |
|                                        |  - StateMachine (FSM)   |      |
|                                        |  - MotionPlanner        |      |
|                                        |  - VacuumController     |      |
|                                        |  - EventRingBuffer (50) |      |
|                                        +----+--------+--------+--+      |
+---------------------------------------------|--------|--------|---------+
                                              v        v        v
                                           Servos    Pump    Sensors
                                         (50Hz ns) (20k u16) (PIO/ADC)
```

</details>

The arm itself moves like this during an automated pick-and-place:

<img src="docs/assets/arm-sequence.gif" alt="Animated 4-joint arm performing approach, grip, lift, transfer, and release" width="720">

---

## 2.5 Subsystem enable/disable flags

**The Big Switchboard.** Every hardware and software subsystem is controlled from **one dictionary** in [`config.py`](config.py): `SUBSYSTEMS`. Each section has a master `enabled` switch plus individual component flags.

Disabled components are replaced with safe no-op stubs ([`drivers/stubs.py`](drivers/stubs.py)), so the control loop, telemetry, and command handlers keep running — they just don't touch absent hardware. Development becomes a "bring one thing online at a time" exercise instead of a fully-wired prerequisite.

```python
# config.py
SUBSYSTEMS = {
    "actuation": {
        "enabled": True,
        "servos": True,      # J1/J2/J3/J4 positional + continuous servos
        "pump": True,        # 12 V vacuum pump PWM
        "valve": False,      # Release solenoid (also requires HAS_RELEASE_VALVE)
    },
    "sensing": {
        "enabled": True,
        "pressure": True,    # HX710B / analog pressure sensor
        "loadcell": True,    # HX711 10 kg load cell
    },
    "ai": {
        "enabled": False,
        "colab": False,      # Colab HTTP/HTTPS polling client
    },
    "communication": {
        "enabled": True,
        "wifi": True,        # WiFi station manager
        "discovery": True,   # UDP beacons (port 47800)
        "tcp": True,         # NDJSON control server (port 47801)
    },
    "system": {
        "enabled": True,
        "watchdog": True,    # Hardware watchdog timer
        "status_led": True,  # Status LED blinking task
    },
}
```

### Recipes

<details>
<summary><b>Bench test: arm only</b> — no pump, no sensors, no network</summary>

```python
SUBSYSTEMS["actuation"]["pump"] = False
SUBSYSTEMS["actuation"]["valve"] = False
SUBSYSTEMS["sensing"]["enabled"] = False
SUBSYSTEMS["ai"]["enabled"] = False
SUBSYSTEMS["communication"]["enabled"] = False
```

</details>

<details>
<summary><b>Bench test: sensing only</b> — no actuators, no network</summary>

```python
SUBSYSTEMS["actuation"]["enabled"] = False
SUBSYSTEMS["communication"]["enabled"] = False
```

</details>

<details>
<summary><b>Check what's actually enabled</b></summary>

```python
config.subsystem_enabled("actuation")            # master switch
config.subsystem_enabled("actuation", "pump")    # individual component
controller.subsystem_status()                    # runtime snapshot
controller.telemetry["subsystems"]               # reported to clients
```

</details>

> `secrets.py` is only required when communication or AI is enabled — pure-hardware and host tests run without it. `SUBSYSTEMS` is read at startup, so restart the board after changing flags.

> **Pressure model:** this prototype's pump pushes air into a closed gripper, like inflating a thick balloon. Protocol names still say “vacuum” for compatibility; a seal loss means pressure dropped while the object was still held, so the pump stops and the valve stays closed.

---

## 3. Fault vs. offline behavior

> **The philosophy:** a dropped cable is not an emergency. A crushed object *is*.

| Scenario | Arm motion | Vacuum pump & valve | Discovery & recovery |
|---|---|---|---|
| **MANUAL + Link Lost** (TCP drop or `MANUAL_DEADMAN_MS` = 300 ms missed) | Smoothly ramps all joints to a halt | Pump stays safe under duty/runtime limits (or off via `stop`) | Fast 2 s UDP beacons resume for 30 s; client can reconnect & resume |
| **AUTO + Link Lost** (TCP or WiFi/Colab drop) | Continues finishing active move and all queued steps (`queue_sequence`) | Maintains closed-loop vacuum per queue or `OFFLINE_POLICY` (`"hold"` / `"park"`) | Replays up to 50 buffered events on reconnect; never resumes unqueued desktop motion |
| **ESTOP / FAULT** (Overload, over-vacuum, stale sensor, pump max runtime, ESTOP message) | Immediately halts all servos (hold or detach per `ESTOP_HOLD_POSITION`) | Pump cut OFF immediately (`duty = 0`), valve closed | Beacon keeps advertising `FAULT`/`ESTOP` so the Gate app can connect and send `reset` |

---

## 4. Wiring tables

### Common power & safety rules

- **Servos:** separate **5–6 V** supply capable of peak stall currents (> 4 A combined). Tie servo supply **GND** to MCU **GND**. **Never** power servos from the MCU 3V3 or Pico VBUS pin.
- **Pump (12 V):** logic-level N-MOSFET low-side switch on `pump_pwm`, a **flyback diode** across the motor, and an **external 10 kΩ pull-down** from MOSFET gate to GND — mandatory on Pico 2 W (RP2350-E9 erratum).
- **Optional limit switches:** Normally-Open switches to **GND** (active-low) with `Pin.PULL_UP` enabled (already configured in `ContinuousServo`). Never rely on internal pull-downs on RP2350.

### Raspberry Pi Pico 2 W (`BOARD = "PICO2_W"`)

*Forbidden CYW43 pins (`GP23`, `GP24`, `GP25`, `GP29`) are enforced in `config.py` / `hal/board.py`.*

| Signal | Pico 2 W Pin | PWM slice / peripheral | Notes |
|---|---|---|---|
| **J1 Base Servo** | `GP2` | PWM Slice 1 A (50 Hz) | `duty_ns` |
| **J2 Shoulder Servo** | `GP3` | PWM Slice 1 B (50 Hz) | `duty_ns` |
| **J3 Continuous Servo** | `GP4` | PWM Slice 2 A (50 Hz) | `duty_ns` |
| **J4 Wrist Servo** | `GP5` | PWM Slice 2 B (50 Hz) | `duty_ns` |
| **Pump MOSFET Gate** | `GP6` | PWM Slice 3 A (20 kHz) | Separate slice; external 10 kΩ pull-down |
| **Release Valve Gate** *(opt)* | `GP7` | Digital Out (`HAS_RELEASE_VALVE`) | External 10 kΩ pull-down |
| **Pressure HX710B DOUT** | `GP10` | PIO SM 1 / Digital In | No internal pull-down (RP2350-E9) |
| **Pressure HX710B SCK** | `GP11` | Digital Out | 3.3 V logic |
| **Pressure Analog** *(alt)* | `GP26` | `ADC0` | Used if `PRESSURE_SENSOR_TYPE = "analog"` |
| **Load Cell HX711 DOUT** | `GP12` | PIO SM 0 / Digital In | 3.3 V VCC on HX711 |
| **Load Cell HX711 SCK** | `GP13` | Digital Out | 3.3 V logic |
| **J3 Endstops** *(opt)* | `GP14` / `GP15` | Digital In (`PULL_UP`) | Set `j3_limit_min`/`max` in `config.py` |
| **Status LED** | `"LED"` | CYW43 virtual pin | Built-in onboard LED |

### ESP32-S3 (`BOARD = "ESP32_S3"`)

| Signal | ESP32-S3 Pin | Peripheral | Notes |
|---|---|---|---|
| **J1 Base Servo** | `GPIO4` | LEDC PWM (50 Hz) | `duty_ns` |
| **J2 Shoulder Servo** | `GPIO5` | LEDC PWM (50 Hz) | `duty_ns` |
| **J3 Continuous Servo** | `GPIO6` | LEDC PWM (50 Hz) | `duty_ns` |
| **J4 Wrist Servo** | `GPIO7` | LEDC PWM (50 Hz) | `duty_ns` |
| **Pump MOSFET Gate** | `GPIO15` | LEDC PWM (20 kHz) | Separate LEDC timer; external 10 kΩ pull-down |
| **Release Valve Gate** *(opt)* | `GPIO16` | Digital Out | `HAS_RELEASE_VALVE` |
| **Pressure HX710B DOUT** | `GPIO10` | Bit-bang Digital In | Interrupt-guarded |
| **Pressure HX710B SCK** | `GPIO11` | Digital Out | 3.3 V |
| **Pressure Analog** *(alt)* | `GPIO1` | `ADC1_CH0` | Safe alongside WiFi (ADC2 avoided) |
| **Load Cell HX711 DOUT** | `GPIO12` | Bit-bang Digital In | 3.3 V |
| **Load Cell HX711 SCK** | `GPIO13` | Digital Out | 3.3 V |
| **Status LED** | `GPIO48` | Digital Out | Set `None` if DevKit differs |

---

## 5. First power-on & calibration procedure

> **Before you plug anything in:** servo horns off, vacuum intake open to air. Future-you will thank present-you.

1. **Copy secrets:** `secrets.example.py` → `secrets.py`. Set `WIFI_SSID`, `WIFI_PASSWORD` (non-empty WPA2+), `WIFI_COUNTRY`, and `AUTH_TOKEN`.
2. **Detach linkages:** remove all servo horns from the arm mechanics; leave the cup open to air.
3. **Upload files** (e.g. `mpremote cp -r . :`, excluding `tests/`).
4. **Run self-test:** open the REPL and run:
   ```python
   import selftest
   selftest.run()
   ```
   Confirm sensor raw counts change when pressing the cup / load cell, the pump pulses gently, and each servo wiggles ±5°. Disabled subsystems are skipped with a clear message.
5. **Run calibration utility:**
   ```python
   import calibrate
   calibrate.run()
   ```
   - Calibrate `J1`, `J2`, `J4` safe pulse endpoints (`min_us`, `max_us`) and `home_deg`.
   - Calibrate `J3` `neutral_us` (clean stop), `deadband_us`, and `speed_table` (`speed <norm> <deg_per_s>`).
   - Zero pressure at atmosphere; optionally calibrate scale against a known vacuum gauge.
   - Tare the load cell unloaded; calibrate `scale_counts_per_kg` with a known mass (e.g. 0.5 kg).
   - Save (`7`) to write CRC32-verified `calib.json`.
6. **Reattach linkages** at `home_deg`, verify soft limits (`10°–170°` defaults) manually at low speed (`precision=True`), then update `config.py` / `calib.json`.

---

## 6. Test plan

### Host unit tests (no hardware required)

Run from `on board software/`:

```bash
python -m unittest discover -s tests -v
```

| Test file | What it beats on |
|---|---|
| `tests/test_safety.py` | NaN/Inf/bool rejection, soft limits, slew limiter, sequence drift simulation, vacuum cutoff, overload, J3 continuous limit |
| `tests/test_motion_planner.py` | Trapezoidal profiles, multi-axis sync, deadzone + exponential curve, soft-limit stop without overshoot |
| `tests/test_state_machine.py` | FSM boot, deferred mode switch until stopped, ESTOP & reset interlocks |
| `tests/test_subsystems.py` | Master/component toggle semantics, no-op stub interfaces, controller boot with all or partial subsystems disabled |

### On-device integration tests

1. **Deadman test:** enter `MANUAL`, hold a jog, kill the TCP client → motion ramps to a halt within `MANUAL_DEADMAN_MS` (300 ms) and fast beacons resume.
2. **Offline AUTO test:** enter `AUTO`, send `queue_sequence`, drop WiFi/TCP mid-run → the sequence finishes, `OFFLINE_POLICY` activates, and `offline_event` items replay on reconnect.
3. **Fault test:** push the load cell past `9.0 kg` (or disconnect HX711 DOUT) → immediate `FAULT`, pump cut OFF, and recovery requires an explicit `reset`.

---

<div align="center">

**Safety first. Offline autonomy. Live telemetry.**

*See also:* [Communication protocol v1](protocol.md) · [Wiring & pin maps](#4-wiring-tables) · [Configuration](config.py)

<sub>Docs artwork regenerated with `python docs/assets/_generate_visuals.py`.</sub>

</div>
