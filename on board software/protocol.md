# Gate On-Board Communication Protocol (v1)

## 1. Transport Overview

- **Discovery (UDP):** Port `47800` (`config.DISCOVERY_PORT`), JSON datagrams.
- **Control & Telemetry (TCP):** Port `47801` (`config.TCP_PORT`), newline-delimited JSON (**NDJSON**, `\n`-terminated), max line length **512 bytes**.
- **Protocol version:** Every TCP message MUST carry `"proto": 1`. Mismatched versions are rejected with `PROTO_MISMATCH`.

---

## 2. UDP Discovery & Beacons (Port 47800)

### Broadcast Beacon (Board -> Subnet Broadcast + `255.255.255.255`)
Sent every **2 s** for the first **30 s** after boot, client disconnect, or WiFi IP change; then every **10 s** (`BEACON_INTERVAL_S`); slowed to **60 s** while a controlling client is connected. **Never contains secrets or tokens.**

Example packet bytes (UTF-8):
```text
7b 22 74 79 70 65 22 3a 22 62 65 61 63 6f 6e 22 ... 7d
```
Decoded JSON:
```json
{"type":"beacon","proto":1,"name":"gripper-arm-01","ip":"192.168.1.42","port":47801,"mode":"NONE","state":"IDLE","ts":12450}
```

### Unicast Discover Request (Desktop App -> Board / Broadcast)
```json
{"type":"discover"}
```
Board replies immediately via unicast to sender's `(ip, port)` with the exact same `beacon` JSON payload.

---

## 3. TCP Authentication Handshake (Port 47801)

No commands or telemetry are accepted before authentication completes.

### Step 1: Server sends `auth_challenge` immediately on connect
```json
{"proto":1,"type":"auth_challenge","id":"auth","ts":15010,"payload":{"nonce":"a1b2c3d4e5f60718293a4b5c6d7e8f90","device":"gripper-arm-01"}}\n
```

### Step 2: Client computes `SHA-256(nonce + AUTH_TOKEN)` (lowercase hex) and sends `auth_response`
Suppose `AUTH_TOKEN = "my-secret"`:
```text
digest = sha256("a1b2c3d4e5f60718293a4b5c6d7e8f90my-secret").hexdigest()
```
Client sends:
```json
{"proto":1,"type":"auth_response","id":"1","ts":100,"payload":{"digest":"<64-char-hex>"}}\n
```

### Step 3: Server replies `auth_ok` (or `error` `AUTH_FAILED` after 1.5 s delay)
```json
{"proto":1,"type":"auth_ok","id":"1","ts":15045,"payload":{"role":"controller","state":"IDLE","mode":"NONE","queue_len":0}}\n
```
- If another active controller is already connected, `role` is `"observer"` (read-only telemetry). Send `take_control` to request ownership when the current controller is disconnected or idle.

---

## 4. Envelope Schema

All TCP messages use:
```json
{
  "proto": 1,
  "type": "<message_type>",
  "id": "<string|int|null>",
  "ts": 123456,
  "payload": {}
}
```

---

## 5. Client -> Board Commands

| `type` | Mode | `payload` | Notes |
|---|---|---|---|
| `set_mode` | Any operational | `{"mode": "IDLE" \| "AUTO" \| "MANUAL"}` | Ramps motion to halt before switching |
| `heartbeat` | Any | `{}` | ~100 ms in MANUAL (`MANUAL_DEADMAN_MS=300`), ~1-2 s in AUTO |
| `get_state` | Any | `{}` | Returns current `state` snapshot |
| `take_control` | Observer | `{}` | Succeeds only if current controller disconnected or idle |
| `estop` | Any | `{"reason": "..."}` | Immediate safe stop; requires `reset` |
| `reset` | `FAULT`/`ESTOP` | `{}` | Clears fault/ESTOP -> `IDLE` |
| `stop` | `AUTO`/`MANUAL` | `{}` | Clears queue / stops motion |
| `cancel` | `AUTO` | `{}` | Cancels active + queued AUTO commands |
| `jog` | `MANUAL` | `{"joint":"J1","value":0.65,"rate_scale":1.0,"precision":false}` | Also accepts `direction: -1\|0\|1` |
| `vacuum` | `MANUAL` | `{"level": 75}` or `{"on": true}` | `level` 0..100% |
| `vacuum_toggle` | `MANUAL` | `{}` | Toggles manual vacuum |
| `move_abs` | `AUTO` | `{"targets":{"J1":90,"J2":100},"speed_scale":0.8}` | Trapezoidal profile |
| `move_rel` | `AUTO` | `{"deltas":{"J2":15},"speed_scale":0.5}` | Validated against projected limits |
| `move_multi` | `AUTO` | `{"targets":{"J1":90,"J2":80,"J4":110},"speed_scale":1.0}` | Shared duration sync |
| `grip` | `AUTO` | `{"target_vacuum_kpa":25.0,"timeout_ms":4000}` | Closed-loop vacuum acquire |
| `release` | `AUTO` | `{"mode":"vent" \| "pulse"}` | Stops pump + opens valve if fitted |
| `home` | `AUTO` | `{}` | Synchronized move to `home_deg` |
| `set_speed_profile` | `AUTO` | `{"speed_scale":0.5}` | Scales future AUTO moves (0.1..1.0) |
| `queue_sequence` | `AUTO` | `{"steps":[{"cmd":"move_multi","payload":{...}},{"cmd":"grip","payload":{...}}]}` | Whole list validated by `safety.py` at upload |

---

## 6. Board -> Client Messages

### `ack`
```json
{"proto":1,"type":"ack","id":"42","ts":20100,"payload":{"status":"accepted","detail":"Accepted"}}
```

### `error`
```json
{"proto":1,"type":"error","id":"42","ts":20101,"payload":{"code":"OUT_OF_RANGE","message":"J1 target 185.00 deg outside soft limits [10.0, 170.0]"}}
```

Common error codes:
- `PROTO_MISMATCH`, `MALFORMED_JSON`, `LINE_TOO_LONG`, `INVALID_ENVELOPE`
- `AUTH_REQUIRED`, `AUTH_FAILED`, `AUTH_TIMEOUT`, `READ_ONLY`, `CONTROL_LOCKED`
- `WRONG_MODE`, `FAULT_ACTIVE`, `INVALID_JOINT`, `INVALID_VALUE`, `OUT_OF_RANGE`
- `QUEUE_FULL`, `QUEUE_LIMIT`, `UNKNOWN_CMD`, `NOT_IN_FAULT`, `MOTION_ACTIVE`

### `telemetry` (streamed at `TELEMETRY_HZ`, default 15 Hz)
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
    "free_mem": 148200
  }
}
```

### `event` and `offline_event`
Events emitted asynchronously (`cmd_done`, `cmd_failed`, `grip_acquired`, `grip_timeout`, `seal_lost`, `fault`, `estop`, `reset`) are sent live while connected, or stored in a 50-entry ring buffer and replayed as `type: "offline_event"` with original timestamps upon controller reconnect.
