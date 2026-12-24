import asyncio

import config
import controller
import gripper          # imported early so the pump is off at once
import net
import server


async def main():
    await asyncio.gather(
        net.keep_connected(),
        server.app.start_server(port=config.PORT),
        controller.run(),
    )


try:
    asyncio.run(main())
finally:
    gripper.off()
