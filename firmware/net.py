"""Connects to WiFi and keeps the connection alive."""
import asyncio
import gc
import network

import config
import secrets

from display import update_display


async def keep_connected(wlan):
    network.hostname(config.HOSTNAME)
    while wlan is None:
        try:
            gc.collect()
            wlan = network.WLAN(network.STA_IF)
            wlan.active(True)
            wlan.config(pm=wlan.PM_NONE)
        except OSError as error:
            print("WiFi init error:", error)
            gc.collect()
            await asyncio.sleep(1)
    was_connected = False
    ticks = 0

    while True:
        if ticks % 30 == 0:          # keep long-run fragmentation down
            gc.collect()
        ticks += 1
        if wlan.isconnected():
            if not was_connected:
                print("WiFi up: ws://%s:%d/ws/control  (or %s.local)"
                      % (wlan.ifconfig()[0], config.PORT, config.HOSTNAME))
                await update_display("WiFi up...:smile:", page_time=1)
                was_connected = True
        else:
            was_connected = False
            print("WiFi connecting...")
            await update_display("WiFi connecting...:sad:", page_time=1)
            try:
                wlan.disconnect()
                wlan.connect(secrets.WIFI_SSID, secrets.WIFI_PASSWORD)
            except OSError as error:
                print("WiFi error:", error)
            for _ in range(config.WIFI_RETRY_S):
                if wlan.isconnected():
                    break
                await asyncio.sleep(1)
        await asyncio.sleep(1)
