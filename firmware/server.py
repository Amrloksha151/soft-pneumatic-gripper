"""WebSocket server: one JSON command in, one JSON reply out."""
import asyncio
import json

from microdot import Microdot, Request, send_file
from microdot.websocket import WebSocket, with_websocket
from controller import handle_command as handle, stop as stop_all
from sensors import handle_sensor_command
from display import update_display

import config
import gripper

Request.max_body_length = 1024
WebSocket.max_message_length = 1024

app = Microdot()
control_clients = set()
sensor_clients = set()
_active_ws = None

STAT = {
    "mode": "web",
    "pc_connected": False,
    "ai_connected": False,
}


def _is_ai_request(request):
    return (request.headers.get("User-Agent") or "").strip() == config.AI_USER_AGENT


def _set_connected(mode, connected):
    if mode == "pc":
        STAT["pc_connected"] = connected
    elif mode == "ai":
        STAT["ai_connected"] = connected


async def disconnect_control():
    global _active_ws
    _active_ws = None
    STAT["pc_connected"] = False
    STAT["ai_connected"] = False
    stop_all()
    for connection in list(control_clients):
        try:
            await connection.close()
        except OSError:
            pass


# WebSocket endpoints
@app.route("/ws/control")
async def websocket_control(request):
    if STAT["mode"] == "ai" and not _is_ai_request(request):
        return {
            "ok": False,
            "error": "forbidden",
            "detail": "ai mode requires User-Agent: {}".format(config.AI_USER_AGENT),
        }, 403
    return await _websocket_control_session(request)


@with_websocket
async def _websocket_control_session(request, ws):
    global _active_ws
    conn_mode = STAT["mode"]
    if conn_mode == "ai" and not _is_ai_request(request):
        await ws.send(json.dumps({
            "ok": False,
            "error": "forbidden",
            "detail": "ai mode requires User-Agent: {}".format(config.AI_USER_AGENT),
        }))
        return
    if _active_ws is not None:
        await ws.send(json.dumps({"ok": False, "error": "already in use"}))
        return
    _active_ws = ws
    control_clients.add(ws)
    print("{} client connected".format(conn_mode.upper() if conn_mode != "web" else "Web"))
    _set_connected(conn_mode, True)
    try:
        while _active_ws is ws:
            text = await asyncio.wait_for(ws.receive(), config.LINK_TIMEOUT_S)
            if _active_ws is not ws:
                break
            await ws.send(json.dumps(handle(text)))
    except asyncio.TimeoutError:
        if _active_ws is ws:
            print("{} silent".format(conn_mode.upper() if conn_mode != "web" else "Web"))
    finally:
        control_clients.discard(ws)
        if _active_ws is ws:
            _active_ws = None
            stop_all()
            _set_connected(conn_mode, False)
            print("{} client disconnected".format(conn_mode.upper() if conn_mode != "web" else "Web"))

# Sensors endpoint

sensors = {}   # filled once by sample_sensors(), after WiFi is up

@app.route("/ws/sensors")
@with_websocket
async def websocket_sensors(request, ws):
    sensor_clients.add(ws)
    try:
        while True:
            text = await asyncio.wait_for(ws.receive(), config.LINK_TIMEOUT_S)
            await ws.send(json.dumps(handle_sensor_command(text, sensors)))
    except asyncio.TimeoutError:
        pass
    finally:
        sensor_clients.discard(ws)

# WEB Interface
@app.route("/", methods=["GET"])
def home(request):
    if request.method == "GET":
        return send_file("./web/index.html", content_type="text/html")

# API endpoints
@app.get("/api/status")
def status(request):
    return STAT

@app.post("/api/mode")
async def switch_mode(request):
    try:
        mode = json.loads(request.body)["mode"]
    except (ValueError, KeyError, TypeError):
        return {"ok": False, "error": "bad message"}

    if mode not in config.MODES:
        return {"ok": False, "error": "unknown mode"}

    if mode != STAT["mode"]:
        STAT["mode"] = mode
        await disconnect_control()
        await update_display("Mode: {}".format(mode), page_time=0.5)

    reply = {"ok": True}
    reply.update(STAT)
    return reply

@app.post("/api/stop")
def stop(request):
    stop_all()
    return {"ok": True}, 201

@app.post("/api/update_display")
async def api_update_display(request):
    try:
        text = json.loads(request.body)["text"]
    except (ValueError, KeyError, TypeError):
        return {"ok": False, "error": "bad message"}
    if type(text) is not str or not 1 <= len(text) <= 32:
        return {"ok": False, "error": "bad message"}

    await update_display(text)
    return {"ok": True}, 201
