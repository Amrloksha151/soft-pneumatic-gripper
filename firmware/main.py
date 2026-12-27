"""Boot: claim WiFi's RAM before importing the heavy modules."""
import gc
import network

import config
import gripper          # imported early so the pump is off at once

try:
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.config(pm=wlan.PM_NONE)
except OSError as error:
    print("WiFi init error:", error)
    wlan = None
gc.collect()

import asyncio
import controller
import net
import server
import display

from server import sensors
from sensors import sample_sensors


async def main():
    await display.update_display("Gripper Starting...:smile:")
    await asyncio.gather(
        net.keep_connected(wlan),
        server.app.start_server(port=config.PORT),
        controller.run(),
        sample_sensors(sensors),
        display.show_status(sensors),
    )


try:
    asyncio.run(main())
finally:
    controller.stop()
