"""
comms/tcp_server.py - Async NDJSON TCP control & telemetry server (port 47801).

Features:
- Max line length 512 bytes; drops oversized/malformed lines cleanly.
- Challenge-response SHA-256(nonce + AUTH_TOKEN) handshake with brute-force
  delay and failure counter. No commands accepted before authentication.
- Single controlling client at a time; extra authenticated clients receive
  read-only telemetry. Explicit `take_control` allowed when current controller
  is disconnected or idle.
- Application-level heartbeat supervision (missed N heartbeats -> disconnect).
- Streams telemetry at TELEMETRY_HZ and replays offline events on reconnect.
"""

import os
import time
import config
from logger import get_logger
from comms.protocol import (
    encode_line,
    make_ack,
    make_error,
    make_message,
    parse_and_validate_line,
    sha256_hex,
)

try:
    import asyncio
except ImportError:
    import uasyncio as asyncio

try:
    import binascii
except ImportError:
    binascii = None


def _ticks_ms():
    return time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.monotonic() * 1000)


def _random_nonce():
    try:
        raw = os.urandom(16)
        if binascii is not None:
            return binascii.hexlify(raw).decode("ascii")
    except Exception:
        pass
    return "%08x%08x" % (_ticks_ms(), id(object()))


class ClientSession:
    """Represents one connected TCP client (controller or read-only observer)."""

    def __init__(self, reader, writer, peer):
        self.reader = reader
        self.writer = writer
        self.peer = peer
        self.authenticated = False
        self.is_controller = False
        self.last_rx_ms = _ticks_ms()
        self.alive = True


class TcpControlServer:
    """Async TCP server managing auth, control ownership, commands, and telemetry."""

    def __init__(self, controller, secrets_mod, discovery=None):
        self.log = get_logger()
        self.controller = controller
        self.auth_token = getattr(secrets_mod, "AUTH_TOKEN", "")
        if not self.auth_token:
            raise ValueError("AUTH_TOKEN must be non-empty in secrets.py")
        self.discovery = discovery

        self._sessions = []
        self._controller_session = None
        self._auth_failures = 0
        self._server = None

        self.controller.add_event_listener(self._on_controller_event)

    def _on_controller_event(self, event_type, payload, ts_ms):
        msg = make_message("event", None, ts_ms, {"event": event_type, "data": payload})
        data = encode_line(msg)
        for s in list(self._sessions):
            if s.authenticated and s.alive:
                try:
                    s.writer.write(data)
                except Exception:
                    s.alive = False

    async def _send(self, session, msg_dict):
        if not session.alive:
            return
        try:
            session.writer.write(encode_line(msg_dict))
            await session.writer.drain()
        except Exception:
            session.alive = False

    async def _read_line_bounded(self, reader):
        """Read up to newline; drop oversized lines without allocating unbounded memory."""
        buf = bytearray()
        oversized = False
        limit = config.TCP_MAX_LINE_BYTES
        while True:
            ch = await reader.read(1)
            if not ch:
                return None, False  # EOF
            if ch == b"\n":
                return bytes(buf), oversized
            if ch == b"\r":
                continue
            if len(buf) < limit:
                buf.extend(ch)
            else:
                oversized = True

    def _configure_socket(self, writer):
        try:
            sock = writer.get_extra_info("socket")
            if sock is not None:
                import socket
                if hasattr(socket, "TCP_NODELAY"):
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                if hasattr(socket, "SO_KEEPALIVE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except Exception:
            pass

    async def _handle_client(self, reader, writer):
        peer = None
        try:
            peer = writer.get_extra_info("peername")
        except Exception:
            peer = "unknown"
        self._configure_socket(writer)

        session = ClientSession(reader, writer, peer)
        self._sessions.append(session)
        self.log.info("TCP", "Client connected: %s" % str(peer))

        try:
            # 1. Challenge-response auth handshake
            nonce = _random_nonce()
            await self._send(
                session,
                make_message(
                    "auth_challenge",
                    "auth",
                    self.controller.uptime_ms(),
                    {"nonce": nonce, "device": config.DEVICE_NAME},
                ),
            )

            try:
                raw, oversized = await asyncio.wait_for(self._read_line_bounded(reader), timeout=8)
            except Exception:
                raw, oversized = None, False

            if raw is None or oversized:
                await self._send(
                    session,
                    make_error("auth", self.controller.uptime_ms(), "AUTH_TIMEOUT", "Handshake failed"),
                )
                return

            msg, ecode, emsg = parse_and_validate_line(raw)
            if msg is None or msg["type"] != "auth_response":
                await self._send(
                    session,
                    make_error("auth", self.controller.uptime_ms(), ecode or "AUTH_REQUIRED", emsg or "Expected auth_response"),
                )
                return

            client_digest = msg["payload"].get("digest", "")
            expected_digest = sha256_hex(nonce + self.auth_token)
            if client_digest != expected_digest:
                self._auth_failures += 1
                await asyncio.sleep_ms(config.TCP_AUTH_FAIL_DELAY_MS)
                await self._send(
                    session,
                    make_error("auth", self.controller.uptime_ms(), "AUTH_FAILED", "Invalid auth token digest"),
                )
                self.log.warn("TCP", "Auth failed from %s (count=%d)" % (str(peer), self._auth_failures))
                return

            self._auth_failures = 0
            session.authenticated = True
            session.last_rx_ms = _ticks_ms()

            # Assign controller role if free, else read-only observer
            if self._controller_session is None or not self._controller_session.alive:
                self._grant_controller(session)
            else:
                session.is_controller = False

            await self._send(
                session,
                make_message(
                    "auth_ok",
                    msg.get("id"),
                    self.controller.uptime_ms(),
                    {
                        "role": "controller" if session.is_controller else "observer",
                        "state": self.controller.fsm.state,
                        "mode": self.controller.fsm.mode_name(),
                        "queue_len": self.controller.telemetry["queue_len"],
                    },
                ),
            )

            if session.is_controller:
                await self._replay_offline_events(session)

            # 2. Main NDJSON command loop
            while session.alive:
                raw, oversized = await self._read_line_bounded(reader)
                if raw is None:
                    break
                session.last_rx_ms = _ticks_ms()
                if oversized:
                    await self._send(
                        session,
                        make_error(None, self.controller.uptime_ms(), "LINE_TOO_LONG", "Line exceeded 512 bytes"),
                    )
                    continue

                msg, ecode, emsg = parse_and_validate_line(raw)
                if msg is None:
                    await self._send(
                        session,
                        make_error(None, self.controller.uptime_ms(), ecode, emsg),
                    )
                    continue

                await self._dispatch_message(session, msg)

        except Exception as exc:
            self.log.warn("TCP", "Client error (%s): %s" % (str(peer), str(exc)))
        finally:
            self._cleanup_session(session)

    def _grant_controller(self, session):
        if self._controller_session is not None and self._controller_session is not session:
            self._controller_session.is_controller = False
        session.is_controller = True
        self._controller_session = session
        self.controller.client_connected = True
        self.controller.last_heartbeat_ms = _ticks_ms()
        self.controller.last_manual_rx_ms = _ticks_ms()

    async def _replay_offline_events(self, session):
        events = self.controller.events.drain()
        for ev in events:
            await self._send(
                session,
                make_message("offline_event", None, ev["ts"], ev),
            )

    def _cleanup_session(self, session):
        session.alive = False
        if session in self._sessions:
            self._sessions.remove(session)
        if self._controller_session is session:
            self._controller_session = None
            self.controller.on_client_link_lost()
            if self.discovery is not None:
                self.discovery.trigger_fast_beacons()
        try:
            session.writer.close()
        except Exception:
            pass
        self.log.info("TCP", "Client disconnected: %s" % str(session.peer))

    async def _dispatch_message(self, session, msg):
        mtype = msg["type"]
        mid = msg.get("id")
        pl = msg.get("payload", {})
        ts = self.controller.uptime_ms()

        # Read-only queries allowed for observers & controller
        if mtype == "get_state":
            await self._send(session, make_message("state", mid, ts, self.controller.telemetry))
            return

        if mtype == "heartbeat":
            if session.is_controller:
                self.controller.last_heartbeat_ms = _ticks_ms()
                if self.controller.fsm.state == self.controller.fsm.MANUAL:
                    self.controller.last_manual_rx_ms = _ticks_ms()
            await self._send(session, make_ack(mid, ts, "ok"))
            return

        if mtype == "take_control":
            cur = self._controller_session
            can_take = (
                cur is None
                or not cur.alive
                or cur is session
                or (self.controller.fsm.is_safe_halted() and not self.controller.planner.is_moving())
            )
            if not can_take:
                await self._send(
                    session,
                    make_error(mid, ts, "CONTROL_LOCKED", "Another active controller holds lock"),
                )
                return
            self._grant_controller(session)
            await self._send(session, make_ack(mid, ts, "controller"))
            await self._replay_offline_events(session)
            return

        # ESTOP allowed from any authenticated session for safety!
        if mtype == "estop":
            reason = pl.get("reason", "TCP ESTOP") if isinstance(pl, dict) else "TCP ESTOP"
            self.controller.estop(reason)
            await self._send(session, make_ack(mid, ts, "estop"))
            return

        if not session.is_controller:
            await self._send(
                session,
                make_error(mid, ts, "READ_ONLY", "Observer connection cannot send control commands"),
            )
            return

        # Control commands from active controller
        self.controller.last_heartbeat_ms = _ticks_ms()

        if mtype == "reset":
            ok, code, detail = self.controller.reset_fault()
        elif mtype == "set_mode":
            mode = pl.get("mode") if isinstance(pl, dict) else None
            ok, code, detail = self.controller.set_mode(mode)
        elif mtype == "stop":
            self.controller.cancel_auto()
            self.controller.planner.clear_manual_inputs()
            ok, code, detail = True, None, "Stopping"
        elif mtype == "cancel":
            self.controller.cancel_auto()
            ok, code, detail = True, None, "Queue cancelled"
        elif mtype == "jog":
            ok, code, detail = self.controller.handle_manual_jog(pl)
        elif mtype in ("vacuum", "vacuum_toggle"):
            ok, code, detail = self.controller.handle_manual_vacuum(mtype, pl)
        elif mtype in ("move_abs", "move_rel", "move_multi", "grip", "release", "home", "set_speed_profile", "queue_sequence"):
            ok, code, detail = self.controller.enqueue_auto_command(mid, mtype, pl)
        else:
            ok, code, detail = False, "UNKNOWN_CMD", "Unknown message type: " + str(mtype)

        if ok:
            await self._send(session, make_ack(mid, ts, "accepted", detail))
        else:
            await self._send(session, make_error(mid, ts, code, detail))

    async def _telemetry_and_keepalive_loop(self):
        period_ms = max(50, int(1000 // config.TELEMETRY_HZ))
        while True:
            now_ms = _ticks_ms()

            # Application-level missed heartbeat check on active controller
            ctrl_s = self._controller_session
            if ctrl_s is not None and ctrl_s.alive:
                if self.controller.fsm.state == self.controller.fsm.MANUAL:
                    hb_limit = config.MANUAL_DEADMAN_MS * config.TCP_MISSED_HEARTBEATS_LIMIT
                else:
                    hb_limit = config.TCP_AUTO_HEARTBEAT_TIMEOUT_MS
                if (now_ms - self.controller.last_heartbeat_ms) > hb_limit:
                    self.log.warn("TCP", "Controller heartbeat timeout -> closing socket")
                    self._cleanup_session(ctrl_s)

            # Broadcast telemetry at TELEMETRY_HZ to authenticated clients
            if self._sessions:
                msg = make_message(
                    "telemetry",
                    None,
                    self.controller.uptime_ms(),
                    self.controller.telemetry,
                )
                line = encode_line(msg)
                for s in list(self._sessions):
                    if s.authenticated and s.alive:
                        try:
                            s.writer.write(line)
                            await s.writer.drain()
                        except Exception:
                            s.alive = False

            await asyncio.sleep_ms(period_ms)

    async def run(self):
        """Start TCP server and periodic telemetry/keepalive task."""
        self._server = await asyncio.start_server(self._handle_client, "0.0.0.0", config.TCP_PORT)
        self.log.info("TCP", "Listening NDJSON server on port %d" % config.TCP_PORT)
        await self._telemetry_and_keepalive_loop()
