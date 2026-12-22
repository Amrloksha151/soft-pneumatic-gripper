<div align="center">

<img src="docs/assets/emblem.png" alt="GATE emblem" width="110">

# The Wire Protocol

### *"Say hello, prove you're you, then never stop talking."*

<img src="docs/assets/badges.png" alt="MicroPython v1.24+, 50 Hz control, RP2350 / ESP32-S3, UDP 47800, TCP 47801, protocol v1" width="740">

</div>

---

GATE listens on two ports and speaks one language: **newline-delimited JSON**. One port shouts "I'm here!" into the network; the other carries the actual conversation — authenticated commands down, 15 Hz telemetry up.

<img src="docs/assets/data-flow.gif" alt="Animated: commands travel from the app to the board to the arm, telemetry returns" width="720">

> **Golden rule:** every TCP message carries `"proto": 1`. Get it wrong and the board replies `PROTO_MISMATCH` — no exceptions, no favors.

---

## 1. Transport overview

| Channel | Port | Config key | Format | Personality |
|---|---|---|---|---|
| **Discovery** (UDP) | `47800` | `config.DISCOVERY_PORT` | JSON datagrams | Loud, periodic, secret-free |
| **Control + telemetry** (TCP) | `47801` | `config.TCP_PORT` | **NDJSON** (`\n`-terminated), ≤ **512 bytes** per line | Authenticated, stateful, chatty |

---

## 2. UDP discovery & beacons

### Broadcast beacon — board → subnet broadcast + `255.255.255.255`

**When:** every **2 s** for the first **30 s** after boot, client disconnect, or WiFi IP change. Then every **10 s** (`BEACON_INTERVAL_S`), slowing to **60 s** while a controlling client is connected.

**Never contains secrets or tokens.**

Example packet bytes (UTF-8):

```text
7b 22 74 79 70 65 22 3a 22 62 65 61 63 6f 6e 22 ... 7d
```

Decoded JSON:

```json
{"type":"beacon","proto":1,"name":"gripper-arm-01","ip":"192.168.1.42","port":47801,"mode":"NONE","state":"IDLE","ts":12450}
```

### Unicast discover request — desktop app → board / broadcast

```json
{"type":"discover"}
```

The board replies immediately via unicast to the sender's `(ip, port)` with the exact same `beacon` payload.

---

## 3. TCP authentication handshake

> No commands and no telemetry before this dance completes. Think of it as a bouncer with a SHA-256 guest list.

### Step 1 — server sends `auth_challenge` on connect

```json
{"proto":1,"type":"auth_challenge","id":"auth","ts":15010,"payload":{"nonce":"a1b2c3d4e5f60718293a4b5c6d7e8f90","device":"gripper-arm-01"}}\n
```

### Step 2 — client computes `SHA-256(nonce + AUTH_TOKEN)` (lowercase hex)

For `AUTH_TOKEN = "my-secret"`:

```text
digest = sha256("a1b2c3d4e5f60718293a4b5c6d7e8f90my-secret").hexdigest()
```

Client sends:

```json
{"proto":1,"type":"auth_response","id":"1","ts":100,"payload":{"digest":"<64-char-hex>"}}\n
```

### Step 3 - server replies `auth_ok` (or `error: AUTH_FAILED` / `BUSY` after a 1.5 s delay)

```json
{"proto":1,"type":"auth_ok","id":"1","ts":15045,"payload":{"role":"controller","state":"IDLE","mode":"NONE","queue_len":0}}\n
```

- **One concurrent TCP session (hard cap).** A second live connection is rejected before auth with `error` code `BUSY` and closed. After the active session disconnects, a client may reconnect (unlimited reconnects).
- The accepted session is the controller (`role: "controller"`). `observer` role is reserved for safety/future use; normal operation has no second session.
- `take_control` is effectively self-only under the cap (or recovery of a dead controller slot). `estop` remains accepted from any authenticated session.

---

## 4. Envelope schema

Every TCP message — both directions — wears the same uniform:

```json
{
  "proto": 1,
  "type": "<message_type>",
  "id": "<string|int|null>",
  "ts": 123456,
  "payload": {}
}
```

| Field | Meaning |
|---|---|
| `proto` | Protocol version. Must be `1`. |
| `type` | Message type (`auth_challenge`, `telemetry`, `estop`, …). |
| `id` | Client-supplied correlation ID; echoed in `ack` / `error`. |
| `ts` | Board tick timestamp in ms. |
| `payload` | Type-specific body. |

---

## 5. Client → board commands

| `type` | Mode | `payload` | Notes |
|---|---|---|---|
| `set_mode` | Any operational | `{"mode": "IDLE" \| "AUTO" \| "MANUAL"}` | Ramps motion to a halt before switching |
| `heartbeat` | Any | `{}` | ~100 ms in MANUAL (`MANUAL_DEADMAN_MS=300`), ~1–2 s in AUTO |
| `get_state` | Any | `{}` | Returns current `state` snapshot |
| `take_control` | Observer | `{}` | Succeeds only if current controller disconnected or idle |
| `estop` | Any | `{"reason": "..."}` | Immediate safe stop; requires `reset` |
| `reset` | `FAULT`/`ESTOP` | `{}` | Clears fault/ESTOP → `IDLE` |
| `stop` | `AUTO`/`MANUAL` | `{}` | Clears queue / stops motion |
| `cancel` | `AUTO` | `{}` | Cancels active + queued AUTO commands |
| `jog` | `MANUAL` | `{"joint":"J1","value":0.65,"rate_scale":1.0,"precision":false}` | Also accepts `direction: -1\|0\|1` |
| `vacuum` | `MANUAL` | `{"level": 75}` or `{"on": true}` | `level` 0–100 % |
| `vacuum_toggle` | `MANUAL` | `{}` | Toggles manual vacuum |
| `move_abs` | `AUTO` | `{"targets":{"J1":90,"J2":100},"speed_scale":0.8}` | Trapezoidal profile |
| `move_rel` | `AUTO` | `{"deltas":{"J2":15},"speed_scale":0.5}` | Validated against projected limits |
| `move_multi` | `AUTO` | `{"targets":{"J1":90,"J2":80,"J4":110},"speed_scale":1.0}` | Shared duration sync |
| `grip` | `AUTO` | `{"target_vacuum_kpa":25.0,"timeout_ms":4000}` | Closed-loop vacuum acquire |
| `release` | `AUTO` | `{"mode":"vent" \| "pulse"}` | Stops pump + opens valve if fitted |
| `home` | `AUTO` | `{}` | Synchronized move to `home_deg` |
| `set_speed_profile` | `AUTO` | `{"speed_scale":0.5}` | Scales future AUTO moves (0.1–1.0) |
| `queue_sequence` | `AUTO` | `{"steps":[{"cmd":"move_multi","payload":{...}},{"cmd":"grip","payload":{...}}]}` | Whole list validated by `safety.py` at upload |

---

## 6. Board → client messages

### `ack` — "got it"

```json
{"proto":1,"type":"ack","id":"42","ts":20100,"payload":{"status":"accepted","detail":"Accepted"}}
```

### `error` — "nope, and here's why"

```json
{"proto":1,"type":"error","id":"42","ts":20101,"payload":{"code":"OUT_OF_RANGE","message":"J1 target 185.00 deg outside soft limits [10.0, 170.0]"}}
```

**Common error codes:**

| Family | Codes |
|---|---|
| Envelope | `PROTO_MISMATCH`, `MALFORMED_JSON`, `LINE_TOO_LONG`, `INVALID_ENVELOPE` |
| Auth & roles | `AUTH_REQUIRED`, `AUTH_FAILED`, `AUTH_TIMEOUT`, `READ_ONLY`, `CONTROL_LOCKED` |
| State & values | `WRONG_MODE`, `FAULT_ACTIVE`, `INVALID_JOINT`, `INVALID_VALUE`, `OUT_OF_RANGE` |
| Queue & motion | `QUEUE_FULL`, `QUEUE_LIMIT`, `UNKNOWN_CMD`, `NOT_IN_FAULT`, `MOTION_ACTIVE` |

### `telemetry` — streamed at `TELEMETRY_HZ` (default **15 Hz**)

```json
{
  "proto": 1,
  "type": "telemetry",
  "id": null,
  "ts": 31000,
  "payload": {
    "mode": "AUTO",
    "state": "AUTO",
    "joints": {"J1": 90.0, "J2": 90.0, "J3": 12.4, "J4": 90.0},
    "targets": {"J1": 90.0, "J2": 90.0, "J3": 12.4, "J4": 90.0},
    "j3_estimated": true,
    "j3_drifts": true,
    "vacuum_kpa": 24.85,
    "vacuum_target_kpa": 25.0,
    "pump_duty": 0.42,
    "load_kg": 0.315,
    "grip_state": "HOLDING",
    "object_held": true,
    "fault_code": null,
    "fault_msg": "",
    "queue_len": 2,
    "wifi_rssi": -54,
    "camera_url": "http://192.168.1.99:81/stream",
    "uptime_ms": 31000,
    "free_mem": 148200,
    "subsystems": {
      "actuation": true,
      "servos": true,
      "pump": true,
      "valve": false,
      "sensing": true,
      "pressure": true,
      "loadcell": true
    }
  }
}
```

> **`subsystems`** is the live snapshot of [`config.SUBSYSTEMS`](README.md#25-subsystem-enable--disable-flags). Clients can see exactly which actuators and sensors are active without guessing.

### `event` and `offline_event` — nothing gets lost

Events (`cmd_done`, `cmd_failed`, `grip_acquired`, `grip_timeout`, `seal_lost`, `fault`, `estop`, `reset`) are sent live while connected. Disconnected? They're held in a **50-entry ring buffer** and replayed as `type: "offline_event"` with their *original* timestamps the moment a controller reconnects.

---

<div align="center">

**Beacons that never leak secrets. Auth that never bluffs. Telemetry that never lies.**

*Back to the [README](README.md). Docs artwork regenerated with `python docs/assets/_generate_visuals.py`.*

</div>
