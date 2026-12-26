from drivers.emoji_lcd import EmojiLcd
from config import LCD_SDA_PIN, LCD_SCL_PIN
from server import sensors
import asyncio

lcd = EmojiLcd(sda=LCD_SDA_PIN, scl=LCD_SCL_PIN)

display_lock = asyncio.Lock()
unpaused = asyncio.Event()
unpaused.set()

def format_reading(value, unit):
    return "--" if value is None else "{:.2f} {}".format(value, unit)

async def show_status():
    while True:
        await unpaused.wait()
        if sensors.get("hx710b").scale == None or sensors.get("hx711").scale == None:
            lcd.show("Sensors not calibrated:sad:")
            await asyncio.sleep(2)
        else:
            pressure = sensors.get("hx710b").read_kpa() if "hx710b" in sensors else None
            force = sensors.get("hx711").read_grams() if "hx711" in sensors else None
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
