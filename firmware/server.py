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
clients = set()
_busy = False

STAT = {
    "mode": "web",
    "pc_connected": False
}

async def disconnect_all():
    stop_all()
    for connection in list(clients):
        try:
            await connection.close()
        except OSError:
            pass

# WebSocket endpoints
@app.route("/ws/control")
@with_websocket
async def websocket_control(request, ws):
    global _busy
    if _busy:
        await ws.send(json.dumps({"ok": False, "error": "already in use"}))
        return
    _busy = True
    clients.add(ws)
    if STAT["mode"] == "web":
        print("Web client connected")
        STAT["pc_connected"] = False
    else:
        print("PC client connected")
        STAT["pc_connected"] = True
    try:
        while True:
            text = await asyncio.wait_for(ws.receive(), config.LINK_TIMEOUT_S)
            await ws.send(json.dumps(handle(text)))
    except asyncio.TimeoutError:
        print("PC silent")
    finally:
        clients.discard(ws)
        _busy = False
        stop_all()
        if STAT["mode"] == "web":
            print("Web client disconnected")
        else:
            print("PC client disconnected")
            STAT["pc_connected"] = False

# Sensors endpoint

sensors = {}   # filled once by sample_sensors(), after WiFi is up

@app.route("/ws/sensors")
@with_websocket
async def websocket_sensors(request, ws):
    clients.add(ws)
    try:
        while True:
            text = await asyncio.wait_for(ws.receive(), config.LINK_TIMEOUT_S)
            await ws.send(json.dumps(handle_sensor_command(text, sensors)))
    except asyncio.TimeoutError:
        pass
    finally:
        clients.discard(ws)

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
    
    if mode not in ["web", "pc"]:
        return {"ok": False, "error": "unknown mode"}

    if mode == "pc":
        if STAT["pc_connected"]:
            return {"ok": False, "error": "PC already connected"}
        else:
            await disconnect_all()

    if mode == "web" and STAT["pc_connected"]:
        await disconnect_all()
    
    STAT["mode"] = mode
    await update_display("Mode: {}".format(mode), page_time=0.5)
    return {"ok": True, "mode": mode}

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
