"""Commands from the WebSocket (/ws/control)."""
import asyncio
import json
import time

import arm
import config
import gripper

TICK_MS = 20
ACTIVE_ONLY = ("move", "move_by", "home", "spin", "grip")


class CommandError(Exception):
    pass


def handle_command(message):
    """Takes JSON text, returns a dict."""
    command_id = None
    try:
        try:
            message = json.loads(message)
        except (ValueError, TypeError):
            raise CommandError("bad_message", "not JSON")
        if not isinstance(message, dict) or "cmd" not in message:
            raise CommandError("bad_message", "missing cmd")
        command_id = message.get("id")
        reply = {"ok": True}
        reply.update(_run(message) or {})
    except CommandError as error:
        code, detail = error.args
        reply = {"ok": False, "error": code, "detail": detail}
    if command_id is not None:
        reply["id"] = command_id
    return reply


def _run(message):
    cmd = message["cmd"]
    if cmd == "ping":
        return {"reply": "pong"}
    if cmd == "status":
        return {"angles": arm.angles(),
                "base_moving": arm.base_moving(), "pump": gripper.power()}
    if cmd == "stop":
        return stop()
    if cmd not in ACTIVE_ONLY:
        raise CommandError("unknown_command", str(cmd))

    if cmd in ("move", "move_by"):
        _move(message, relative=cmd == "move_by")
    elif cmd == "home":
        for name, s in config.JOINTS.items():
            arm.move(name, s["home"], s["max_speed"])
    elif cmd == "spin":
        limit = config.BASE["max_speed"]
        speed = _number(message.get("speed"), -limit, limit, "speed")
        ms = _number(message.get("ms"), 1, config.BASE["max_run_ms"], "ms")
        arm.spin(speed, int(ms))
    else:
        _grip(message)

def _grip(message):
    state = message.get("state")
    if state == "close":
        power = message.get("power", config.PUMP_DEFAULT_POWER)
        gripper.close(_number(power, config.PUMP_MIN_POWER, 100, "power"))
    elif state == "open":
        gripper.open()
    elif state == "hold":
        gripper.off()
    else:
        raise CommandError("out_of_range", "state: close, open or hold")

def _number(value, low, high, label):
    if type(value) not in (int, float) or not low <= value <= high:
        raise CommandError("out_of_range", "%s: %s..%s" % (label, low, high))
    return value


def _move(message, relative):
    joints = message.get("joints")
    if not isinstance(joints, dict) or not joints:
        raise CommandError("bad_message", "joints must be a non-empty object")
    moves = []
    for name, value in joints.items():          # check everything first
        if name not in config.JOINTS:
            raise CommandError("out_of_range", "unknown joint: %s" % name)
        s = config.JOINTS[name]
        if relative:
            # delta from the current target, so repeated steps add up
            base = arm.target(name)
            value = base + _number(value, s["min_angle"] - base,
                                   s["max_angle"] - base, name + " delta")
        else:
            value = _number(value, s["min_angle"], s["max_angle"], name)
        speed = message.get("speed", s["max_speed"])
        moves.append((name, value,
                      _number(speed, 1, s["max_speed"], "speed")))
    for move in moves:                          # then move
        arm.move(*move)


def stop():
    arm.stop()
    gripper.off()


async def run():
    """Control loop: ramps the joints and ends timed actions."""
    last = time.ticks_ms()
    while True:
        await asyncio.sleep(TICK_MS / 1000)
        now = time.ticks_ms()
        arm.update(time.ticks_diff(now, last))
        gripper.update()
        last = now
        