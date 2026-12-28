"""All pins, limits and settings. This is the file you edit."""

# --- Network ---
HOSTNAME = "gripper"      # reachable as gripper.local
PORT = 80
WIFI_RETRY_S = 15          # wait this long before retrying WiFi
LINK_TIMEOUT_S = 3         # drop the PC if it is silent this long
MODES = ("web", "pc", "ai")
AI_USER_AGENT = "grip.ai"  # required on /ws/control when mode is "ai"

# --- Pins (GPIO numbers) ---
PUMP_PIN = 13              # MOSFET input, high = pump on
VALVE_PIN = 40           # set to e.g. 16 if you have a release valve
LCD_SDA_PIN = 9            # I2C SDA
LCD_SCL_PIN = 10            # I2C SCL
HX711_DT_PIN = 4           # HX711 data pin
HX711_SCK_PIN = 5          # HX711 clock pin
HX710B_OUT_PIN = 6           # HX710B data pin
HX710B_SCK_PIN = 15           # HX710B clock pin

# --- Angle servos: physical limits ---
SERVO_DEFAULTS = {
    "min_angle": 20,       # deg, cautious until you measure the real range
    "max_angle": 160,      # deg
    "home": 90,            # deg, position at startup
    "max_speed": 45,       # deg per second
    "min_us": 500,         # pulse width at 0 deg
    "max_us": 2500,        # pulse width at 180 deg
    "invert": False,       # flip direction
}


def servo(pin, **overrides):
    """Defaults plus per-joint overrides, checked at boot."""
    unknown = [key for key in overrides if key not in SERVO_DEFAULTS]
    if unknown:
        raise ValueError("unknown servo setting: %s" % unknown)
    s = dict(SERVO_DEFAULTS)
    s.update(overrides)
    s["pin"] = pin
    if not 0 <= s["min_angle"] <= s["home"] <= s["max_angle"] <= 180:
        raise ValueError("bad angle limits on pin %d" % pin)
    if s["min_us"] >= s["max_us"] or s["max_speed"] <= 0:
        raise ValueError("bad pulse or speed limits on pin %d" % pin)
    return s


# Override per joint, e.g. servo(5, min_angle=40, max_angle=130)
JOINTS = {
    "shoulder": servo(18),
    "elbow": servo(16),
    "wrist": servo(7),
}

# --- Base (continuous 360 servo) ---
BASE = {
    "pin": 12,
    "stop_us": 1500,       # tune until the base does not creep
    "range_us": 500,       # offset from stop_us at 100 % speed
    "max_speed": 30,       # percent
    "max_run_ms": 2000,    # longest single move
    "invert": False,
}

# --- Gripper ---
PUMP_MAX_ON_S = 20         # pump is forced off after this
VALVE_OPEN_S = 1           # how long the release valve stays open 
PUMP_PWM_HZ = 1000
PUMP_MIN_POWER = 30
PUMP_DEFAULT_POWER = 100