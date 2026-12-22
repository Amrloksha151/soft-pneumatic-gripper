"""
comms/discovery.py - Non-blocking UDP discovery & beacon service (port 47800).

- Broadcasts JSON beacon to subnet broadcast AND 255.255.255.255 when no
  controlling client is connected (2 s fast interval for 30 s, then 10 s;
  slows to 60 s while a client is connected).
- Replies unicast immediately when receiving `{"type": "discover"}`.
- Never includes tokens, passwords, or secrets in beacons.
"""

import json
import config
from logger import get_logger

try:
    import asyncio
except ImportError:
    import uasyncio as asyncio

try:
    import socket
except ImportError:
    import usocket as socket


from hal.timebase import ticks_add, ticks_diff, ticks_ms

_ticks_ms = ticks_ms


class DiscoveryService:
    """Async UDP beacon broadcaster and unicast discover responder."""

    def __init__(self, controller, wifi):
        self.log = get_logger()
        self.controller = controller
        self.wifi = wifi
        self._sock = None
        self._fast_until_ms = ticks_add(_ticks_ms(), config.BEACON_FAST_WINDOW_S * 1000)
        self._last_beacon_ms = 0

    def trigger_fast_beacons(self):
        """Enter 2 s fast-beacon burst for 30 s (on boot, disconnect, or WiFi IP change)."""
        self._fast_until_ms = ticks_add(_ticks_ms(), config.BEACON_FAST_WINDOW_S * 1000)
        self._last_beacon_ms = 0

    def _build_beacon_bytes(self):
        payload = {
            "type": "beacon",
            "proto": config.PROTOCOL_VERSION,
            "name": config.DEVICE_NAME,
            "ip": self.wifi.ip,
            "port": config.TCP_PORT,
            "mode": self.controller.fsm.mode_name(),
            "state": self.controller.fsm.state,
            "ts": self.controller.uptime_ms(),
        }
        return json.dumps(payload).encode("utf-8")

    def _open_socket(self):
        if self._sock is not None:
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except Exception:
            pass
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except Exception:
            pass
        s.setblocking(False)
        s.bind(("0.0.0.0", config.DISCOVERY_PORT))
        self._sock = s
        self.log.info("DISC", "Listening UDP discovery on port %d" % config.DISCOVERY_PORT)

    def _send_beacon(self):
        if not self.wifi.connected or self._sock is None:
            return
        data = self._build_beacon_bytes()
        targets = [self.wifi.broadcast_ip]
        if "255.255.255.255" not in targets:
            targets.append("255.255.255.255")
        for addr in targets:
            try:
                self._sock.sendto(data, (addr, config.DISCOVERY_PORT))
            except OSError:
                pass

    def _poll_rx(self):
        if self._sock is None:
            return
        for _ in range(4):
            try:
                data, peer = self._sock.recvfrom(256)
            except OSError:
                break
            try:
                msg = json.loads(data.decode("utf-8"))
                if isinstance(msg, dict) and msg.get("type") == "discover":
                    self._sock.sendto(self._build_beacon_bytes(), peer)
            except Exception:
                pass

    async def run(self):
        """Run non-blocking UDP recv + periodic beacon task."""
        self._open_socket()
        while True:
            self._poll_rx()
            now_ms = _ticks_ms()

            if self.wifi.connected:
                if self.controller.client_connected:
                    interval_ms = config.BEACON_CONNECTED_INTERVAL_S * 1000
                elif ticks_diff(now_ms, self._fast_until_ms) < 0:
                    interval_ms = config.BEACON_FAST_INTERVAL_S * 1000
                else:
                    interval_ms = config.BEACON_INTERVAL_S * 1000

                if ticks_diff(now_ms, self._last_beacon_ms) >= interval_ms:
                    self._send_beacon()
                    self._last_beacon_ms = now_ms

            await asyncio.sleep_ms(100)
