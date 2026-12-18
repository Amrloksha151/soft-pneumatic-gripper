"""
comms/wifi.py - Non-blocking WiFi station manager with WPA2+ enforcement,
country code & low-latency PM_NONE setup, and exponential backoff reconnect.
"""

import time
import config
from logger import get_logger

try:
    import asyncio
except ImportError:
    import uasyncio as asyncio

try:
    import network
except ImportError:
    network = None


def _compute_subnet_broadcast(ip_str, mask_str):
    """Compute directed subnet broadcast IPv4 string from IP and netmask."""
    try:
        ip_parts = [int(x) for x in ip_str.split(".")]
        mask_parts = [int(x) for x in mask_str.split(".")]
        if len(ip_parts) != 4 or len(mask_parts) != 4:
            return "255.255.255.255"
        bcast = [(ip_parts[i] & mask_parts[i]) | (255 ^ mask_parts[i]) for i in range(4)]
        return "%d.%d.%d.%d" % (bcast[0], bcast[1], bcast[2], bcast[3])
    except Exception:
        return "255.255.255.255"


class WiFiManager:
    """Async WiFi station supervisor; never blocks the control loop."""

    def __init__(self, secrets_mod, on_reconnect_cb=None):
        self.log = get_logger()
        self.secrets = secrets_mod
        self.on_reconnect_cb = on_reconnect_cb

        # Enforce WPA2+ non-empty password policy
        ssid = getattr(self.secrets, "WIFI_SSID", "")
        pwd = getattr(self.secrets, "WIFI_PASSWORD", "")
        if not ssid or not pwd:
            raise ValueError(
                "Refusing to start WiFi: WIFI_SSID and non-empty WPA2 WIFI_PASSWORD required in secrets.py"
            )

        self.ssid = ssid
        self.password = pwd
        self.country = getattr(self.secrets, "WIFI_COUNTRY", "US")
        self._wlan = None
        self.connected = False
        self.ip = "0.0.0.0"
        self.netmask = "255.255.255.0"
        self.broadcast_ip = "255.255.255.255"
        self.rssi = 0

        self._init_wlan()

    def _init_wlan(self):
        if network is None:
            return
        profile = config.ACTIVE_PROFILE
        if profile.get("wifi_has_country", False) and hasattr(network, "country"):
            try:
                network.country(self.country)
            except Exception as exc:
                self.log.warn("WIFI", "Failed to set country: " + str(exc))

        if hasattr(network, "hostname"):
            try:
                network.hostname(config.WIFI_HOSTNAME)
            except Exception:
                pass

        self._wlan = network.WLAN(network.STA_IF)
        self._wlan.active(True)

        if profile.get("wifi_has_pm", False):
            pm_name = profile.get("wifi_pm_default", "PM_NONE")
            pm_val = getattr(self._wlan, pm_name, getattr(network.WLAN, pm_name, None)) if pm_name else None
            if pm_val is not None:
                try:
                    self._wlan.config(pm=pm_val)
                except Exception as exc:
                    self.log.warn("WIFI", "Failed to set PM mode: " + str(exc))

        if config.WIFI_STATIC_IP is not None:
            try:
                self._wlan.ifconfig(config.WIFI_STATIC_IP)
            except Exception as exc:
                self.log.warn("WIFI", "Failed to apply static IP: " + str(exc))

    def _refresh_status(self):
        if self._wlan is None:
            return False
        is_up = self._wlan.isconnected()
        if is_up:
            cfg = self._wlan.ifconfig()
            new_ip = cfg[0]
            new_mask = cfg[1]
            ip_changed = (new_ip != self.ip) or (not self.connected)
            self.ip = new_ip
            self.netmask = new_mask
            self.broadcast_ip = _compute_subnet_broadcast(new_ip, new_mask)
            try:
                self.rssi = int(self._wlan.status("rssi"))
            except Exception:
                self.rssi = 0
            self.connected = True
            if ip_changed and self.on_reconnect_cb is not None:
                self.on_reconnect_cb(self.ip)
            return True
        self.connected = False
        self.rssi = 0
        return False

    async def run(self):
        """Background reconnection loop with exponential backoff (capped at 30 s)."""
        if self._wlan is None:
            return
        backoff = config.WIFI_BACKOFF_MIN_S
        while True:
            if self._refresh_status():
                backoff = config.WIFI_BACKOFF_MIN_S
                await asyncio.sleep(2)
                continue

            self.log.info("WIFI", "Connecting to SSID '%s'..." % self.ssid)
            try:
                self._wlan.connect(self.ssid, self.password)
            except Exception as exc:
                self.log.warn("WIFI", "connect() error: " + str(exc))

            deadline_s = config.WIFI_CONNECT_TIMEOUT_S
            waited = 0.0
            while waited < deadline_s:
                if self._refresh_status():
                    self.log.info("WIFI", "Connected IP=%s RSSI=%d" % (self.ip, self.rssi))
                    backoff = config.WIFI_BACKOFF_MIN_S
                    break
                await asyncio.sleep_ms(500)
                waited += 0.5

            if not self.connected:
                self.log.warn("WIFI", "Connect failed; retrying in %d s" % backoff)
                try:
                    self._wlan.disconnect()
                except Exception:
                    pass
                await asyncio.sleep(backoff)
                backoff = min(config.WIFI_BACKOFF_MAX_S, backoff * 2)
