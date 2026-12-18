# Gate On-Board MicroPython Firmware

Production-quality MicroPython firmware for a 4-joint robotic arm + vacuum (suction) gripper.

- **Primary board:** Raspberry Pi Pico 2 W (`RP2350`, built-in CYW43 WiFi)
- **Secondary board:** ESP32-S3
- **Board switching:** Change `BOARD = "PICO2_W"` or `"ESP32_S3"` in [`config.py`](config.py) only.

## 1. Minimum Runtime & Dependencies

- **Pico 2 W minimum firmware:** MicroPython **v1.24.0+** (`RPI_PICO2_W` build with RP2350 + CYW43 WiFi support).
- **ESP32-S3 minimum firmware:** MicroPython **v1.24.0+** (`ESP32_GENERIC_S3`).
- Optional `mip` packages (see [`requirements.txt`](requirements.txt)):
  - `mpremote mip install github:robert-hh/hx711/hx711_pio.py` (PIO driver for RP2350; built-in PIO & bit-bang fallbacks are already included in [`drivers/hx711.py`](drivers/hx711.py))
  - `mpremote mip install requests` (optional)

> **PWM duty API verification:** Both `rp2` (RP2350) and `esp32` (ESP32-S3) in MicroPython v1.24+ support `duty_ns` and `duty_u16`. This firmware commits each channel to a single mode in [`hal/pwm.py`](hal/pwm.py): 50 Hz servos use `duty_ns`, while the 20 kHz pump uses `duty_u16`.
>
> **HX711 PIO on RP2350:** `robert-hh/hx711` (`hx711_pio.py`) runs on RP2350 PIO blocks (same PIO instruction set as RP2040). In [`drivers/hx711.py`](drivers/hx711.py), reads are guarded by `is_ready()` (`DOUT == 0`) so the 50 Hz control loop never blocks waiting for a 10/80 Hz ADC conversion, and RP2350-E9 internal pull-down erratum is avoided by never enabling `PULL_DOWN`.

---

## 2. Architecture & Task Data Flow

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

---

## 3. Fault vs. Offline Behavior Summary

| Scenario | Arm Motion | Vacuum Pump & Valve | Discovery & Recovery |
|---|---|---|---|
| **MANUAL + Link Lost** (TCP drop or `MANUAL_DEADMAN_MS` = 300 ms missed) | Smoothly ramps all joints to a halt | Pump stays safe under duty/runtime limits (or off via `stop`) | Fast 2 s UDP beacons resume for 30 s; client can reconnect & resume |
| **AUTO + Link Lost** (TCP or WiFi/Colab drop) | Continues finishing active move and all queued steps (`queue_sequence`) | Maintains closed-loop vacuum per queue or `OFFLINE_POLICY` (`"hold"` / `"park"`) | Replays up to 50 buffered events on reconnect; never resumes unqueued desktop motion |
| **ESTOP / FAULT** (Overload, over-vacuum, stale sensor, pump max runtime, ESTOP msg) | Immediately halts all servos (hold or detach per `ESTOP_HOLD_POSITION`) | Pump cut OFF immediately (`duty = 0`), valve closed | Beacon continues advertising `FAULT`/`ESTOP` so Gate app can connect and send `reset` |

---

## 4. Wiring Tables

### Common Power & Safety Rules
- **Servos:** Separate **5–6 V** supply capable of peak stall currents (> 4 A combined). Connect servo supply **GND** to MCU **GND** (common ground). **Never** power servos from the MCU 3V3 or Pico VBUS pin.
- **Pump (12 V):** Logic-level N-MOSFET low-side switch on `pump_pwm` with a **flyback diode** across the pump motor and an **external 10 kΩ pull-down** resistor from MOSFET gate to GND (mandatory on Pico 2 W due to RP2350-E9 erratum).
- **Optional Limit Switches:** Wire Normally-Open switches to **GND** (active-low) and enable `Pin.PULL_UP` (already configured in `ContinuousServo`). Never rely on internal pull-downs on RP2350.

### Raspberry Pi Pico 2 W (`BOARD = "PICO2_W"`)
*Forbidden CYW43 pins (`GP23`, `GP24`, `GP25`, `GP29`) are enforced in `config.py` / `hal/board.py`.*

| Signal | Pico 2 W Pin | PWM Slice / Peripheral | Notes |
|---|---|---|---|
| **J1 Base Servo** | `GP2` | PWM Slice 1 A (50 Hz) | `duty_ns` |
| **J2 Shoulder Servo** | `GP3` | PWM Slice 1 B (50 Hz) | `duty_ns` |
| **J3 Continuous Servo** | `GP4` | PWM Slice 2 A (50 Hz) | `duty_ns` |
| **J4 Wrist Servo** | `GP5` | PWM Slice 2 B (50 Hz) | `duty_ns` |
| **Pump MOSFET Gate** | `GP6` | PWM Slice 3 A (20 kHz) | Separate slice from servos; external 10 kΩ pull-down |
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

## 5. First-Power-On & Calibration Procedure

1. **Copy secrets:** Copy `secrets.example.py` to `secrets.py` and set `WIFI_SSID`, `WIFI_PASSWORD` (non-empty WPA2+), `WIFI_COUNTRY`, and `AUTH_TOKEN`.
2. **Disconnect linkages:** **Detach all servo horns** from the arm mechanics and leave the vacuum intake open to air.
3. **Upload files** (e.g. via `mpremote cp -r . :` excluding `tests/`).
4. **Run self-test:** Open REPL and run:
   ```python
   import selftest
   selftest.run()
   ```
   Confirm sensor raw counts change when pressing the cup / load cell, pump pulses gently, and each servo wiggles ±5°.
5. **Run calibration utility:**
   ```python
   import calibrate
   calibrate.run()
   ```
   - Calibrate `J1`, `J2`, `J4` safe pulse endpoints (`min_us`, `max_us`) and `home_deg`.
   - Calibrate `J3` `neutral_us` (where rotation stops cleanly), `deadband_us`, and `speed_table` (`speed <norm> <deg_per_s>`).
   - Zero the pressure sensor at atmosphere and optionally calibrate scale with a known vacuum gauge.
   - Tare the load cell unloaded and calibrate `scale_counts_per_kg` with a known test mass (e.g., 0.5 kg).
   - Save (`7`) to write CRC32-verified `calib.json`.
6. **Reattach linkages** at `home_deg`, verify soft limits (`10°–170°` defaults) manually at low speed (`precision=True`), and update `config.py` / `calib.json`.

---

## 6. Test Plan

### Host Unit Tests (no hardware required)
Run from `on board software/`:
```bash
python -m unittest discover -s tests -v
```
Covers:
- `tests/test_safety.py`: NaN/Inf/bool rejection, soft-limit checks, slew limiter, sequence simulation drift, vacuum cutoff, overload, J3 continuous limit.
- `tests/test_motion_planner.py`: Trapezoidal profiles, multi-axis synchronization, deadzone + exponential curve, manual soft-limit stop without overshoot.
- `tests/test_state_machine.py`: FSM boot, deferred mode switch until stopped, ESTOP & reset interlocks.

### On-Device Integration Tests
1. **Deadman test:** Enter `MANUAL`, hold jog, kill TCP client -> confirm motion ramps to halt within `MANUAL_DEADMAN_MS` (300 ms) and fast beacons resume.
2. **Offline AUTO test:** Enter `AUTO`, send `queue_sequence`, disconnect WiFi/TCP mid-run -> confirm sequence finishes, `OFFLINE_POLICY` activates, and `offline_event` items replay upon reconnect.
3. **Fault test:** Trigger load cell > `9.0 kg` (or disconnect HX711 DOUT) -> confirm immediate `FAULT`, pump cut OFF, and recovery requires explicit `reset`.
