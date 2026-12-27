import asyncio
import gc
import json

from drivers.hx711 import HX711
from drivers.hx710b import HX710B
from config import HX711_DT_PIN, HX711_SCK_PIN, HX710B_OUT_PIN, HX710B_SCK_PIN

CALIBRATION_FILE = "calibration.json"

# protocol name -> (sensor key, driver read method, unit)
CHANNELS = {
    "force": ("hx711", "read_grams", "g"),
    "pressure": ("hx710b", "read_kpa", "kPa"),
}


def _load_calibration():
    try:
        with open(CALIBRATION_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_calibration(sensors):
    data = {}
    for key, sensor in sensors.items():
        if sensor.scale is not None:
            data[key] = {"scale": sensor.scale}
    try:
        with open(CALIBRATION_FILE, "w") as f:
            json.dump(data, f)
    except OSError as error:
        print("calibration save failed:", error)


def init_sensors():
    """Create and tare the fitted sensors. A silent one is left out."""
    saved = _load_calibration()
    sensors = {}
    for key, driver, dout, sck in (
            ("hx711", HX711, HX711_DT_PIN, HX711_SCK_PIN),
            ("hx710b", HX710B, HX710B_OUT_PIN, HX710B_SCK_PIN)):
        if dout is None or sck is None:
            continue
        try:
            sensor = driver(dout, sck)
            sensor.fill()
            sensor.tare()  # offset is always fresh at startup
            scale = saved.get(key, {}).get("scale")
            if type(scale) in (int, float) and scale != 0:
                sensor.scale = scale
            sensors[key] = sensor
        except OSError as error:
            print(error)
    return sensors


async def sample_sensors(sensors):
    """Background task: collects samples as they become ready."""
    sensors.update(init_sensors())
    gc.collect()
    while True:
        for sensor in sensors.values():
            sensor.update()
        await asyncio.sleep(0.005)


def _error(code, detail):
    return {"ok": False, "error": code, "detail": detail}


def _run(message, sensors):
    cmd = message.get("cmd")
    name = message.get("sensor")
    if cmd == "ping":
        return {"ok": True, "reply": "pong"}
    if cmd not in ("read", "tare", "calibrate"):
        return _error("unknown_command", str(cmd))
    if name not in (None, "force", "pressure"):
        return _error("out_of_range", "sensor: force or pressure")
    if name is None and cmd == "calibrate":
        return _error("bad_message", "calibrate needs a sensor")

    names = [n for n in ([name] if name else CHANNELS)
             if CHANNELS[n][0] in sensors]
    if not names:
        return _error("no_sensor", name or "none available")

    data, units = {}, {}
    for n in names:
        key, read, unit = CHANNELS[n]
        sensor = sensors[key]
        if cmd == "tare":
            sensor.tare()  # offset stays in memory only
        elif cmd == "calibrate":
            value = message.get("value")
            if type(value) not in (int, float) or not value > 0:
                return _error("out_of_range", "value must be a number above 0")
            sensor.calibrate(value)
            _save_calibration(sensors)
        else:
            # null means not calibrated yet
            data[n] = getattr(sensor, read)() if sensor.scale else None
            units[n] = unit
    if cmd == "read":
        return {"ok": True, "data": data, "units": units}
    return {"ok": True}


def handle_sensor_command(command, sensors):
    """Takes JSON text, returns a reply dict. Never raises on bad input."""
    try:
        message = json.loads(command)
    except (ValueError, TypeError):
        message = None
    if not isinstance(message, dict):
        return _error("bad_message", "expected a JSON object")
    try:
        reply = _run(message, sensors)
    except Exception as error:      # driver or wiring fault
        reply = _error("sensor_error", str(error))
    if "id" in message:
        reply["id"] = message["id"]
    return reply