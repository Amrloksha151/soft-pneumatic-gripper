"""
comms/colab_client.py - Cooperative async HTTP/HTTPS client for Colab AI.

Uses `asyncio.open_connection` + `asyncio.wait_for` rather than blocking
`urequests` so a slow or unreachable Colab server NEVER stalls the 50 Hz
control loop or starves the hardware watchdog.
"""

import json
import config
from logger import get_logger

try:
    import asyncio
except ImportError:
    import uasyncio as asyncio


def _parse_url(url):
    """Parse http(s)://host[:port]/path into `(use_ssl, host, port, path)`."""
    use_ssl = False
    rest = url.strip()
    if rest.startswith("https://"):
        use_ssl = True
        rest = rest[8:]
    elif rest.startswith("http://"):
        rest = rest[7:]
    else:
        raise ValueError("URL must start with http:// or https://")

    slash = rest.find("/")
    if slash == -1:
        hostport = rest
        path = "/"
    else:
        hostport = rest[:slash]
        path = rest[slash:]

    if ":" in hostport:
        host, pstr = hostport.split(":", 1)
        port = int(pstr)
    else:
        host = hostport
        port = 443 if use_ssl else 80
    return use_ssl, host, port, path


class ColabClient:
    """Non-blocking async Colab polling client with backoff and schema checks."""

    def __init__(self, controller, wifi, secrets_mod):
        self.log = get_logger()
        self.controller = controller
        self.wifi = wifi
        self.url = getattr(secrets_mod, "COLAB_URL", "")
        self.token = getattr(secrets_mod, "COLAB_TOKEN", "")
        self.enabled = bool(config.COLAB_ENABLED and self.url)

    async def _post_once_async(self, telemetry_snapshot):
        """Perform cooperative async HTTP/1.1 POST with strict timeout."""
        use_ssl, host, port, path = _parse_url(self.url)
        body_bytes = json.dumps({
            "device": config.DEVICE_NAME,
            "proto": config.PROTOCOL_VERSION,
            "telemetry": telemetry_snapshot,
        }).encode("utf-8")

        headers = (
            "POST %s HTTP/1.1\r\n"
            "Host: %s\r\n"
            "Content-Type: application/json\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n"
        ) % (path, host, len(body_bytes))
        if self.token:
            headers += "Authorization: Bearer %s\r\n" % self.token
        req_bytes = (headers + "\r\n").encode("utf-8") + body_bytes

        reader = None
        writer = None
        try:
            conn_coro = asyncio.open_connection(host, port, ssl=use_ssl)
            reader, writer = await asyncio.wait_for(conn_coro, timeout=config.COLAB_TIMEOUT_S)
            writer.write(req_bytes)
            await asyncio.wait_for(writer.drain(), timeout=config.COLAB_TIMEOUT_S)

            raw = await asyncio.wait_for(reader.read(4096), timeout=config.COLAB_TIMEOUT_S)
            if not raw:
                return None
            sep = raw.find(b"\r\n\r\n")
            if sep == -1:
                return None
            head = raw[:sep].decode("utf-8", "ignore")
            body = raw[sep + 4:].decode("utf-8", "ignore").strip()
            status_line = head.split("\r\n", 1)[0]
            if " 200 " not in status_line:
                self.log.warn("COLAB", "HTTP status: " + status_line)
                return None
            return json.loads(body)
        finally:
            if writer is not None:
                try:
                    writer.close()
                except Exception:
                    pass

    def _handle_response(self, data):
        if not isinstance(data, dict):
            self.log.warn("COLAB", "Malformed reply (expected JSON object)")
            return

        cmds = data.get("commands")
        if cmds is None and "cmd" in data:
            cmds = [data]
        if not isinstance(cmds, list):
            return

        for idx, item in enumerate(cmds):
            if not isinstance(item, dict):
                continue
            cmd_name = item.get("cmd")
            cmd_id = item.get("id", "colab-%d-%d" % (self.controller.uptime_ms(), idx))
            payload = item.get("payload", {})
            ok, code, detail = self.controller.enqueue_auto_command(cmd_id, cmd_name, payload)
            if not ok:
                self.log.warn(
                    "COLAB",
                    "Rejected command %s (%s: %s)" % (str(cmd_name), str(code), str(detail)),
                )

    async def run(self):
        """Poll Colab while in AUTO mode and WiFi is up; never block or crash."""
        if not self.enabled:
            return

        backoff_ms = config.COLAB_POLL_INTERVAL_MS
        while True:
            if (
                self.wifi.connected
                and self.controller.fsm.state == self.controller.fsm.AUTO
                and self.controller.telemetry["queue_len"] == 0
            ):
                try:
                    reply = await self._post_once_async(self.controller.telemetry)
                    if reply is not None:
                        self._handle_response(reply)
                        backoff_ms = config.COLAB_POLL_INTERVAL_MS
                    else:
                        backoff_ms = min(config.COLAB_RETRY_BACKOFF_MAX_S * 1000, backoff_ms * 2)
                except Exception as exc:
                    self.log.warn("COLAB", "Poll error: " + str(exc))
                    backoff_ms = min(config.COLAB_RETRY_BACKOFF_MAX_S * 1000, backoff_ms * 2)
            else:
                backoff_ms = config.COLAB_POLL_INTERVAL_MS

            await asyncio.sleep_ms(backoff_ms)
