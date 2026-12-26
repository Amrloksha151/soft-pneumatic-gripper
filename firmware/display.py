from drivers.emoji_lcd import EmojiLcd
from config import LCD_SDA_PIN, LCD_SCL_PIN
import asyncio

lcd = EmojiLcd(sda=LCD_SDA_PIN, scl=LCD_SCL_PIN)

display_lock = asyncio.Lock()
unpaused = asyncio.Event()
unpaused.set()

def format_reading(value, unit):
    return "--" if value is None else "{:.2f} {}".format(value, unit)

def _reading(sensors, key, read):
    sensor = sensors.get(key)
    if sensor is None or not sensor.scale:
        return None
    try:
        return getattr(sensor, read)()
    except Exception:
        return None

async def show_status(sensors):
    while True:
        await unpaused.wait()
        pressure = _reading(sensors, "hx710b", "read_kpa")
        force = _reading(sensors, "hx711", "read_grams")
        lcd.show("Pressure: {}".format(format_reading(pressure, "kPa")))
        await asyncio.sleep(2)
        await unpaused.wait()
        lcd.show("Force: {}".format(format_reading(force, "g:cdot:wt")))
        await asyncio.sleep(2)


async def update_display(text, page_time=2):
    async with display_lock:
        unpaused.clear()
        try:
            lcd.show(text)
            await asyncio.sleep(page_time)
        finally:
            unpaused.set()
