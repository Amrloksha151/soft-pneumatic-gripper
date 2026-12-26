import asyncio

import config
import controller
import gripper          # imported early so the pump is off at once
import net
import server
import display

from server import sensors
from sensors import sample_sensors

async def main():
    await display.update_display("Gripper Starting...:smile:")
    await asyncio.gather(
        net.keep_connected(),
        server.app.start_server(port=config.PORT),
        controller.run(),
        sample_sensors(sensors),
        display.show_status(sensors),
    )


try:
    asyncio.run(main())
finally:
    controller.stop()
