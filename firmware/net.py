"""Connects to WiFi and keeps the connection alive."""
import asyncio
import network

import config
import secrets

from display import update_display


async def keep_connected():
    network.hostname(config.HOSTNAME)
    wlan = network.WLAN(network.STA_IF)
    while True:
        try:
            wlan.active(False)
            wlan.active(True)
            wlan.config(pm=wlan.PM_NONE)   # no power saving: lower, steadier latency
            break
        except OSError as error:
            print("WiFi init error:", error)
            await asyncio.sleep(1)
    was_connected = False

    while True:
        if wlan.isconnected():
            if not was_connected:
                print("WiFi up: ws://%s:%d/ws  (or %s.local)"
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
