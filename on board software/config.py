"""
config.py - Single source of truth for board selection, pin maps, hardware
capabilities, safety limits, motion tuning, vacuum control, and networking.

Switch target boards ONLY by changing BOARD below to "PICO2_W" or "ESP32_S3".
No other module should hardcode GPIO numbers or board-specific conditionals.
"""

# ---------------------------------------------------------------------------
# 1. ACTIVE BOARD SELECTION
# ---------------------------------------------------------------------------
# Valid values: "PICO2_W", "ESP32_S3"
BOARD = "PICO2_W"

DEVICE_NAME = "gripper-arm-01"
PROTOCOL_VERSION = 1

# ---------------------------------------------------------------------------
# 2. BOARD PROFILES (Pin Maps, PWM Slices, Hardware Quirks)
# ---------------------------------------------------------------------------
# Pico 2 W (RP2350) PWM slice table (slice = (gpio >> 1) & 7):
#   Slice 0: GP0(A), GP1(B)  | GP16(A), GP17(B)
#   Slice 1: GP2(A), GP3(B)  | GP18(A), GP19(B)   <- J1 Base (GP2), J2 Shoulder (GP3) @ 50 Hz
#   Slice 2: GP4(A), GP5(B)  | GP20(A), GP21(B)   <- J3 Middle (GP4), J4 Wrist (GP5) @ 50 Hz
#   Slice 3: GP6(A), GP7(B)  | GP22(A), GP23(B*)  <- Pump PWM (GP6) @ 20 kHz, Release Valve (GP7)
#   Slice 4: GP8(A), GP9(B)  | GP24(A*), GP25(B*) <- Reserved/UART; GP24/25 are CYW43 internal!
#   Slice 5: GP10(A),GP11(B) | GP26(A), GP27(B)   <- HX710B Pressure (GP10/11); ADC0/1 (GP26/27)
#   Slice 6: GP12(A),GP13(B) | GP28(A), GP29(B*)  <- HX711 Load Cell (GP12/13); ADC2 (GP28)
#   Slice 7: GP14(A),GP15(B)                      <- Optional J3 endstops (active-low + pull-up)
#   * GP23, GP24, GP25, GP29 are internal to CYW43 WiFi/power on Pico 2 W - NEVER ASSIGN.

BOARD_PROFILES = {
    "PICO2_W": {
        "name": "Raspberry Pi Pico 2 W (RP2350)",
        "mcu": "RP2350",
        "min_micropython": "1.24.0",
        "led_pin": "LED",                 # CYW43 virtual LED pin
        "forbidden_pins": (23, 24, 25, 29),
        "valid_adc_pins": (26, 27, 28),
        "forbid_internal_pulldown": True,  # RP2350-E9 erratum: avoid internal PULL_DOWN
        "wdt_max_ms": 8388,               # RP2350 hardware WDT max ~8.388 s
        "adc_ref_mv": 3300,
        "hx711_backend": "pio",           # PIO state machine (robert-hh hx711_pio or built-in PIO)
        "hx711_pio_sm_loadcell": 0,
        "hx711_pio_sm_pressure": 1,
        "wifi_has_country": True,
        "wifi_has_pm": True,
        "wifi_pm_default": "PM_NONE",     # Low-latency default for manual control
        "pins": {
            "j1_servo": 2,                # PWM Slice 1 A (50 Hz)
            "j2_servo": 3,                # PWM Slice 1 B (50 Hz)
            "j3_servo": 4,                # PWM Slice 2 A (50 Hz)
            "j4_servo": 5,                # PWM Slice 2 B (50 Hz)
            "pump_pwm": 6,                # PWM Slice 3 A (20 kHz) - isolated from servo slices!
            "release_valve": 7,           # Digital MOSFET out (Slice 3 B)
            "pressure_dout": 10,          # HX710B DOUT (input, no internal pull-down)
            "pressure_sck": 11,           # HX710B SCK
            "pressure_adc": 26,           # ADC0 fallback if PRESSURE_SENSOR_TYPE == "analog"
            "loadcell_dout": 12,          # HX711 DOUT (input, no internal pull-down)
            "loadcell_sck": 13,           # HX711 SCK
            "j3_limit_min": None,         # Set to e.g. 14 if active-low endstop fitted
            "j3_limit_max": None,         # Set to e.g. 15 if active-low endstop fitted
        },
        "pwm_slice_notes": {
            "servos_50hz": "GP2/GP3 (Slice 1), GP4/GP5 (Slice 2)",
            "pump_20khz": "GP6 (Slice 3 A)",
        },
    },
    "ESP32_S3": {
        "name": "ESP32-S3 DevKit",
        "mcu": "ESP32-S3",
        "min_micropython": "1.24.0",
        "led_pin": 48,                    # Common onboard LED on ESP32-S3 DevKitC (set None if absent)
        "forbidden_pins": (0, 3, 19, 20, 26, 27, 28, 29, 30, 31, 32, 45, 46),
        "valid_adc_pins": (1, 2, 8, 9),   # ADC1 channels safe alongside WiFi (avoid ADC2!)
        "forbid_internal_pulldown": False,
        "wdt_max_ms": 30000,
        "adc_ref_mv": 3300,
        "hx711_backend": "bitbang",       # Portable interrupt-guarded bit-bang
        "hx711_pio_sm_loadcell": None,
        "hx711_pio_sm_pressure": None,
        "wifi_has_country": False,
        "wifi_has_pm": False,
        "wifi_pm_default": None,
        "pins": {
            "j1_servo": 4,
            "j2_servo": 5,
            "j3_servo": 6,
            "j4_servo": 7,
            "pump_pwm": 15,
            "release_valve": 16,
            "pressure_dout": 10,
            "pressure_sck": 11,
            "pressure_adc": 1,            # ADC1_CH0 fallback
            "loadcell_dout": 12,
            "loadcell_sck": 13,
            "j3_limit_min": None,
            "j3_limit_max": None,
        },
        "pwm_slice_notes": {
            "servos_50hz": "GPIO4-7 (LEDC timer auto-allocated at 50 Hz)",
            "pump_20khz": "GPIO15 (LEDC separate timer at 20 kHz)",
        },
    },
}

if BOARD not in BOARD_PROFILES:
    raise ValueError("Unsupported BOARD in config.py: " + str(BOARD))

ACTIVE_PROFILE = BOARD_PROFILES[BOARD]

# ---------------------------------------------------------------------------
# 3. ACTUATOR & HARDWARE CONFIGURATION
# ---------------------------------------------------------------------------
SERVO_PWM_FREQ_HZ = 50
PUMP_PWM_FREQ_HZ = 20000                  # ~20 kHz avoids audible pump motor whine
HAS_RELEASE_VALVE = False                 # Set True if second MOSFET solenoid valve is fitted
RELEASE_VALVE_ACTIVE_HIGH = True
RELEASE_PULSE_MS = 250                    # Pulse duration when release mode == "pulse"

# Startup & ESTOP servo behavior
SEQUENTIAL_ATTACH_ENABLED = True
SEQUENTIAL_ATTACH_DELAY_MS = 120
ESTOP_HOLD_POSITION = False               # False = disable PWM (de-energize); True = hold current pose

# ---------------------------------------------------------------------------
# 4. JOINT DEFINITIONS & SAFETY LIMITS (CALIBRATE BEFORE USE!)
# ---------------------------------------------------------------------------
# WARNING: Defaults are conservative (10 deg - 170 deg) and MUST be calibrated
# with the servos detached from the arm linkage before production operation.
JOINT_NAMES = ("J1", "J2", "J3", "J4")

JOINTS = {
    "J1": {
        "kind": "positional",
        "pin_key": "j1_servo",
        "min_deg": 10.0,                  # CALIBRATE BEFORE USE
        "max_deg": 170.0,                 # CALIBRATE BEFORE USE
        "home_deg": 90.0,
        "assumed_boot_deg": 90.0,
        "min_us": 600,                    # Conservative pulse range (500-2500 us max span)
        "max_us": 2400,
        "physical_min_us": 500,
        "physical_max_us": 2500,
        "inverted": False,
        # Lower limits for J1/J2 (highest mechanical inertia/load)
        "manual_max_vel_dps": 40.0,
        "manual_precision_vel_dps": 15.0,
        "manual_max_accel_dps2": 150.0,
        "auto_max_vel_dps": 90.0,
        "auto_max_accel_dps2": 300.0,
        "max_pulse_slew_us_per_tick": 30, # Hard slew limiter per 20 ms tick
    },
    "J2": {
        "kind": "positional",
        "pin_key": "j2_servo",
        "min_deg": 15.0,                  # CALIBRATE BEFORE USE
        "max_deg": 165.0,                 # CALIBRATE BEFORE USE
        "home_deg": 90.0,
        "assumed_boot_deg": 90.0,
        "min_us": 600,
        "max_us": 2400,
        "physical_min_us": 500,
        "physical_max_us": 2500,
        "inverted": False,
        "manual_max_vel_dps": 40.0,
        "manual_precision_vel_dps": 15.0,
        "manual_max_accel_dps2": 150.0,
        "auto_max_vel_dps": 90.0,
        "auto_max_accel_dps2": 300.0,
        "max_pulse_slew_us_per_tick": 30,
    },
    "J3": {
        "kind": "continuous",             # 360-deg continuous rotation, no encoder
        "pin_key": "j3_servo",
        "min_deg": -180.0,                # Estimated soft limit (drifts!) - CALIBRATE BEFORE USE
        "max_deg": 180.0,                 # Estimated soft limit (drifts!) - CALIBRATE BEFORE USE
        "home_deg": 0.0,
        "assumed_boot_deg": 0.0,
        "neutral_us": 1500,               # Calibrated stop pulse width
        "deadband_us": 20,                # +/- around neutral treated as stopped
        "min_us": 1000,                   # Full reverse speed pulse
        "max_us": 2000,                   # Full forward speed pulse
        "physical_min_us": 500,
        "physical_max_us": 2500,
        "inverted": False,
        "manual_max_vel_dps": 50.0,
        "manual_precision_vel_dps": 18.0,
        "manual_max_accel_dps2": 180.0,
        "auto_max_vel_dps": 100.0,
        "auto_max_accel_dps2": 320.0,
        "max_pulse_slew_us_per_tick": 35,
        # Speed-to-deg/s calibration points (normalized speed -1.0..+1.0 -> deg/s).
        # Positive speeds correspond to pulses > neutral_us (unless inverted=True).
        "speed_table": (
            (-1.0, -120.0),
            (-0.5, -58.0),
            (-0.15, -14.0),
            (0.0, 0.0),
            (0.15, 14.0),
            (0.5, 58.0),
            (1.0, 120.0),
        ),
        "max_continuous_run_ms": 8000,    # Max continuous J3 spin without re-zero or heartbeat
        "endstop_active_low": True,
    },
    "J4": {
        "kind": "positional",             # Wrist (lightest load -> higher allowed speed)
        "pin_key": "j4_servo",
        "min_deg": 10.0,                  # CALIBRATE BEFORE USE
        "max_deg": 170.0,                 # CALIBRATE BEFORE USE
        "home_deg": 90.0,
        "assumed_boot_deg": 90.0,
        "min_us": 600,
        "max_us": 2400,
        "physical_min_us": 500,
        "physical_max_us": 2500,
        "inverted": False,
        "manual_max_vel_dps": 60.0,
        "manual_precision_vel_dps": 20.0,
        "manual_max_accel_dps2": 200.0,
        "auto_max_vel_dps": 120.0,
        "auto_max_accel_dps2": 400.0,
        "max_pulse_slew_us_per_tick": 40,
    },
}

# ---------------------------------------------------------------------------
# 5. MANUAL MODE TUNING (PS4 CONTROLLER / GILRS)
# ---------------------------------------------------------------------------
MANUAL_DEADMAN_MS = 300                   # Missed heartbeat/jog timeout -> controlled stop
MANUAL_DEADZONE = 0.12                    # Stick deadzone [0.0 .. 1.0]
MANUAL_RESPONSE_EXPONENT = 1.6            # Mild exponential curve (1.0 = linear)

# ---------------------------------------------------------------------------
# 6. VACUUM PUMP & SENSORS
# ---------------------------------------------------------------------------
# Pressure sensor selection: "hx710b" (MPS20N0040D bridge + HX710B) or "analog"
PRESSURE_SENSOR_TYPE = "hx710b"
PRESSURE_RATED_MAX_KPA = 40.0             # MPS20N0040D rated ceiling (gauge vacuum magnitude)
PRESSURE_HARD_CUTOFF_KPA = 38.0           # Hard safety cutoff below 40 kPa sensor ceiling
PRESSURE_ZERO_OFFSET = 0.0                # Raw counts (HX710B) or mV (analog) at 0 kPa gauge
PRESSURE_SCALE_KPA_PER_UNIT = 0.000025    # Calibrated conversion -> kPa vacuum magnitude (positive)
PRESSURE_ANALOG_V_AT_ZERO = 0.5           # Analog fallback offset (V)
PRESSURE_ANALOG_KPA_PER_V = 20.0          # Analog fallback slope

# Load cell (10 kg + HX711)
LOADCELL_TARE_OFFSET = 0.0
LOADCELL_SCALE_COUNTS_PER_KG = 21000.0    # CALIBRATE BEFORE USE
LOADCELL_GRIP_THRESHOLD_KG = 0.05         # Weight above this indicates object held
LOADCELL_OVERLOAD_KG = 9.0                # Fault threshold (10 kg rated cell)

# Sensor filtering & fault thresholds
SENSOR_MEDIAN_WINDOW = 3
SENSOR_EMA_ALPHA = 0.35
SENSOR_MAX_STALE_MS = 1000                # Consecutive failed/stale reads -> FAULT

# Pump limits & closed-loop vacuum control
PUMP_MIN_EFFECTIVE_DUTY = 0.25            # Minimum duty when active to overcome pump stall
PUMP_MAX_DUTY = 0.95                      # Max allowed PWM duty (0.0 .. 1.0)
PUMP_SOFT_START_RATE_PER_S = 1.5          # Max duty ramp up per second (0 -> 1 in ~0.67 s)
PUMP_MAX_CONTINUOUS_RUN_MS = 60000        # 60 s max continuous pump run
PUMP_COOLDOWN_MS = 15000                  # 15 s mandatory cooldown after max run time
PUMP_DUTY_WINDOW_MS = 120000              # Rolling window for average duty monitoring
PUMP_MAX_AVG_DUTY = 0.85                  # Rolling window average duty ceiling -> FAULT

VACUUM_HYSTERESIS_KPA = 1.5
VACUUM_KP = 0.045                         # Proportional gain (duty / kPa error)
VACUUM_KI = 0.015                         # Integral gain (duty / (kPa * s))
VACUUM_DEFAULT_TARGET_KPA = 25.0          # Safe default inside 40 kPa sensor range
VACUUM_SEAL_LOSS_MIN_DROP_KPA = 5.0       # Vacuum drop below target while load > threshold
VACUUM_DEFAULT_TIMEOUT_MS = 4000

# ---------------------------------------------------------------------------
# 7. CONTROL LOOP, WATCHDOG & CALIBRATION STORAGE
# ---------------------------------------------------------------------------
CONTROL_LOOP_HZ = 50                      # 50 Hz = 20 ms fixed timestep (matches 50 Hz servos)
CONTROL_LOOP_PERIOD_MS = 1000 // CONTROL_LOOP_HZ
WDT_ENABLED = True
WDT_TIMEOUT_MS = 4000                     # Clamped to board's wdt_max_ms in hal/wdt.py
CALIB_FILE_PATH = "calib.json"
LOG_LEVEL = "INFO"                        # "DEBUG", "INFO", "WARN", "ERROR"
LOG_TO_FILE = False
LOG_FILE_PATH = "gate_fw.log"
LOG_MAX_BYTES = 32768
LOG_ROTATIONS = 2

# ---------------------------------------------------------------------------
# 8. NETWORKING, DISCOVERY, TELEMETRY & OFFLINE AUTONOMY
# ---------------------------------------------------------------------------
WIFI_HOSTNAME = DEVICE_NAME
WIFI_STATIC_IP = None                     # Or tuple ("192.168.1.50", "255.255.255.0", "192.168.1.1", "8.8.8.8")
WIFI_CONNECT_TIMEOUT_S = 15
WIFI_BACKOFF_MIN_S = 1
WIFI_BACKOFF_MAX_S = 30

DISCOVERY_PORT = 47800
BEACON_FAST_INTERVAL_S = 2
BEACON_FAST_WINDOW_S = 30
BEACON_INTERVAL_S = 10
BEACON_CONNECTED_INTERVAL_S = 60          # Slow beacon while a client is connected

TCP_PORT = 47801
TCP_MAX_LINE_BYTES = 512
TCP_MAX_AUTH_FAILURES = 5
TCP_AUTH_FAIL_DELAY_MS = 1500
TCP_AUTO_HEARTBEAT_TIMEOUT_MS = 4500      # 3 missed 1.5s heartbeats in AUTO
TCP_MISSED_HEARTBEATS_LIMIT = 3
TELEMETRY_HZ = 15                         # 10-20 Hz configurable telemetry rate

# Offline / Colab autonomy
OFFLINE_POLICY = "hold"                   # "hold" or "park"
OFFLINE_SAFE_PARK_POSE = {"J1": 90.0, "J2": 60.0, "J4": 90.0}
OFFLINE_SAFE_RELEASE_ZONE = False         # Only release on park if explicitly configured True
AUTO_QUEUE_MAX_LEN = 32
OFFLINE_EVENT_RING_SIZE = 50

# Colab outbound HTTP/HTTPS polling
COLAB_ENABLED = False                     # Enable once COLAB_URL is set in secrets.py
COLAB_POLL_INTERVAL_MS = 1000
COLAB_TIMEOUT_S = 5
COLAB_RETRY_BACKOFF_MAX_S = 30

# ESP32-CAM metadata (stored & relayed in telemetry; no video processing on MCU)
CAMERA_STREAM_URL = ""

# ---------------------------------------------------------------------------
# 9. SUBSYSTEM ENABLE / DISABLE FLAGS (early-development testability)
# ---------------------------------------------------------------------------
# One central dictionary to turn whole subsystems on/off, or individual
# components within a subsystem. Disabled hardware is replaced with no-op stubs
# so the control loop keeps running without touching absent hardware. That lets
# you bring subsystems up one at a time without the whole firmware breaking.
#
# Hierarchy: SUBSYSTEMS[section]["enabled"] is the master switch for that
# section. Individual component flags are only consulted when the section is
# enabled. Set a flag to False to skip hardware init for that component.
#
# Example: to test only the arm with no pump, valve, sensors or network:
#   SUBSYSTEMS["actuation"]["pump"] = False
#   SUBSYSTEMS["actuation"]["valve"] = False
#   SUBSYSTEMS["sensing"]["enabled"] = False
#   SUBSYSTEMS["ai"]["enabled"] = False
#   SUBSYSTEMS["communication"]["enabled"] = False
SUBSYSTEMS = {
    "actuation": {
        "enabled": True,
        "servos": True,      # J1/J2/J3/J4 positional + continuous servos
        "pump": True,        # 12 V vacuum pump PWM (GP6 / GPIO15)
        "valve": False,      # Release solenoid; also requires HAS_RELEASE_VALVE
    },
    "sensing": {
        "enabled": True,
        "pressure": True,    # HX710B / analog pressure sensor
        "loadcell": True,    # HX711 10 kg load cell
    },
    "ai": {
        "enabled": False,
        "colab": False,      # Outbound HTTP/HTTPS polling client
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


def subsystem_enabled(section, component=None):
    """Return True if a subsystem section (and optionally a component) is enabled.

    A section's ``enabled`` key is the master switch. If it is False, no
    component under that section is considered enabled. If ``component`` is
    None, only the master switch is checked.
    """
    sec = SUBSYSTEMS.get(section)
    if not isinstance(sec, dict):
        return False
    if not sec.get("enabled", False):
        return False
    if component is None:
        return True
    return bool(sec.get(component, False))

