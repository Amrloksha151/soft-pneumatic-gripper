<div align="center">

# 🦾 Smart Robotic Arm

**A WiFi-controlled robotic arm with a pneumatic gripper, force and pressure sensing, and AI-assisted fruit handling.**

![Raspberry Pi Pico W](https://img.shields.io/badge/Raspberry_Pi_Pico_W-A22846?style=for-the-badge&logo=raspberrypi&logoColor=white)
![MicroPython](https://img.shields.io/badge/MicroPython-2B2728?style=for-the-badge&logo=micropython&logoColor=white)
![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![WebSocket](https://img.shields.io/badge/WebSocket-010101?style=for-the-badge&logo=socketdotio&logoColor=white)
![Microdot](https://img.shields.io/badge/Microdot-4B8BBE?style=for-the-badge)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=white)
![jQuery](https://img.shields.io/badge/jQuery-0769AD?style=for-the-badge&logo=jquery&logoColor=white)
![Pygame](https://img.shields.io/badge/Pygame-3B7D3B?style=for-the-badge)
![YOLO](https://img.shields.io/badge/YOLO-111F68?style=for-the-badge)
![Random Forest](https://img.shields.io/badge/Random_Forest-2E7D32?style=for-the-badge)

[PHOTO OF THE COMPLETE PROTOTYPE, ARM AND GRIPPER IN VIEW]

</div>

## 📑 Contents
- [Overview](#-overview)
- [Hardware](#-hardware)
- [Modes and usage](#-modes-and-usage)
- [Communication](#-communication)
- [Automation](#-automation)
- [Installation](#-installation)
- [Credits](#-credits)

## 🔍 Overview
A Raspberry Pi Pico W runs MicroPython firmware that drives the arm, reads its sensors and serves a web page on the local network. A computer can take over through WebSockets, using a script, a DualShock 4 controller or an AI pipeline.

```mermaid
flowchart LR
    Web[Web page] -->|web mode| Pico[Pico W]
    PC[PC script / gamepad / AI] -->|PC mode: /ws/control| Pico
    Client[Any client] <-->|/ws/sensors| Pico
    Pico --> Arm[Servos and pneumatic gripper]
    Sensors[Load cell and pressure sensor] --> Pico
    Pico --> LCD[LCD]
```

## 🔩 Hardware

| Part | Details | Default GPIO |
|---|---|---|
| Base | 360° continuous servo | 4 |
| Shoulder, elbow, wrist | 180° servos | 5, 6, 7 |
| Gripper | Pneumatic, 12 V pump through a MOSFET | 15 |
| Release valve | Optional | not set |
| Force | Load cell with HX711 | set in `config.py` |
| Pressure | HX710B sensor | set in `config.py` |
| Display | I2C character LCD | set in `config.py` |

> [!WARNING]
> Power the servos and pump from their own supply, never from the Pico, and connect all grounds. A servo may jump on its first move, so keep clear.

[WIRING DIAGRAM]

[CLOSE-UP OF THE PNEUMATIC GRIPPER AND SENSORS]

[PHOTO OF THE LCD SHOWING LIVE DATA]

## 🎮 Modes and usage
Open `http://gripper.local` to choose who controls the arm.

| Mode | Who moves the arm | Outside clients on `/ws/control` |
|---|---|---|
| **Web** (default) | The web interface | Disconnected |
| **PC** | A script, gamepad or AI pipeline | Allowed to connect |

The arm can be controlled in both modes, but never by both sides at once. Switching modes stops the base and pump, and **Stop** works in either mode. To use the tools below, select **PC** mode first.

[SCREENSHOT OF THE WEB PAGE IN WEB MODE]

[SCREENSHOT OF THE WEB PAGE IN PC MODE]

### PC console
```bash
pip install websockets
python pc/control.py
```

[SCREENSHOT OF THE PC CONSOLE WITH SAMPLE COMMANDS]

### DualShock 4
```bash
pip install pygame websockets
python pc/pad_control.py
```

| Control | Action |
|---|---|
| Left stick ↔ / ↕ | Spin base / shoulder |
| Right stick | Aim base (estimated, no position sensor) |
| R2 / L2 | Elbow |
| R1 / L1 | Wrist |
| Cross / Circle | Close / open gripper |
| Square (hold) | Precision |
| Triangle | Home |
| Options | Stop |
| Share | Set current base direction as forward |

[PHOTO OR DIAGRAM OF THE CONTROLLER BUTTON LAYOUT]

## 📡 Communication
Messages are JSON objects, one per WebSocket message. Add an optional `id` and it is returned in the reply.

```json
{"cmd": "move", "joints": {"elbow": 120}, "speed": 30, "id": 1}
```
```json
{"ok": true, "id": 1}
```

### Arm: `ws://gripper.local/ws/control`
Available to outside clients in PC mode, one at a time. The web interface has its own control in web mode. Send a message at least every 3 seconds, such as `ping`.

| Command | Example | Effect |
|---|---|---|
| `ping` | `{"cmd":"ping"}` | Keeps the link alive |
| `status` | `{"cmd":"status"}` | Mode, angles, base and pump state |
| `stop` | `{"cmd":"stop"}` | Stops base and pump, joints hold |
| `move` | `{"cmd":"move","joints":{"elbow":120}}` | Moves to an angle |
| `move_by` | `{"cmd":"move_by","joints":{"wrist":-10}}` | Moves by a delta |
| `home` | `{"cmd":"home"}` | Returns joints to home |
| `spin` | `{"cmd":"spin","speed":20,"ms":300}` | Turns the base for a set time |
| `grip` | `{"cmd":"grip","state":"close"}` | `close` or `open` |

Switching to web mode disconnects outside clients. Default limits: joints 20–160°, joint speed 1–45°/s, base speed ±30 %, spin time 1–2000 ms. Values outside them are rejected.

### Sensors: `ws://gripper.local/ws/sensors`
Open to any client, at any time, in either mode.

| Command | Example | Effect |
|---|---|---|
| `ping` | `{"cmd":"ping"}` | Checks the link |
| `read` | `{"cmd":"read"}` | Reads all, or one with `"sensor"` |
| `tare` | `{"cmd":"tare","sensor":"force"}` | Zeroes one, or all |
| `calibrate` | `{"cmd":"calibrate","sensor":"force","value":500}` | Calibrates with a known reference |

```json
{"ok": true, "data": {"force": 152.4, "pressure": null}, "units": {"force": "g", "pressure": "kPa"}}
```
`null` means the sensor is not calibrated.

### Errors
```json
{"ok": false, "error": "out_of_range", "detail": "elbow: 20..160"}
```
`bad_message` · `unknown_command` · `out_of_range` · `no_sensor` · `sensor_error`

### Web page endpoints
`GET /api/status` · `POST /api/mode` · `POST /api/stop`

## 🤖 Automation
AI models on the computer work together with an internal algorithm to handle fruit:

1. **YOLO** identifies the fruit type from the camera image.
2. **Random Forest** models determine the suitable pressure.
3. The **decision algorithm** chooses how to move the gripper.

```mermaid
flowchart LR
    Cam[Camera] --> YOLO --> RF[Random Forest] --> Algo[Decision algorithm] --> Arm
    Sensors --> Algo
```

[SCREENSHOT OF YOLO DETECTING FRUIT WITH LABELS]

[PHOTO OR GIF OF THE ARM PICKING UP A FRUIT]

## ⚙️ Installation
1. Flash [MicroPython](https://micropython.org/download/) 1.29.0 on the board (`.uf2` on Pico 2 W via BOOTSEL, `.bin` on ESP32-S3 via `esptool.py`).
2. Create `firmware/secrets.py` from `firmware/secrets.example.py` with your 2.4 GHz WiFi name and password. It is gitignored.
3. Check pins and physical limits in `firmware/config.py`.

### Upload to the board
`firmware/` is the board image: copy its contents to the board root `/`. The layout is `main.py` + app `.py` files, `web/index.html`, `lib/drivers/*.py` and `lib/microdot/*.mpy` (precompiled Microdot for MicroPython 1.29.0, `.mpy` v6.3). Your own firmware stays `.py` so you can keep editing it.

With **mpremote** (replace `COM3` with your port). Delete old `.py` copies of Microdot first, because MicroPython loads `foo.py` before `foo.mpy`:
```bash
mpremote connect COM3 rm -r :lib/microdot
mpremote connect COM3 cp -r firmware/* :
mpremote connect COM3 soft-reset
```

With **Thonny**: open the `firmware/` folder in the local file pane, select its contents (except `secrets.example.py`), and choose **Upload to /**. `.mpy` files upload as-is. In the device pane, delete any old `/lib/microdot/*.py` and old `/lib/` copies of `emoji_lcd.py`, `lcd_api.py`, `machine_i2c_lcd.py` if present.

> [!NOTE]
> `.mpy` bytecode must match the MicroPython version on the board. After a MicroPython upgrade, recompile `vendor/microdot/*.py` with the matching `mpy-cross` into `firmware/lib/microdot/`.

Then open `http://gripper.local`, or the IP address printed on the serial console.

> [!NOTE]
> The web page loads Tailwind, jQuery and fonts online, so the viewing device needs internet access.

> [!CAUTION]
> There is no authentication. Use it only on a trusted network, and keep `secrets.py` out of Git.

[SCREENSHOT OF THONNY SHOWING THE FILES ON THE BOARD]

## 🙏 Credits
This project builds on the work of these authors. Thank you.

| Module | Author | Repository |
|---|---|---|
| Microdot | Miguel Grinberg ([@miguelgrinberg](https://github.com/miguelgrinberg)) | [miguelgrinberg/microdot](https://github.com/miguelgrinberg/microdot) |
| `lcd_api.py`, `machine_i2c_lcd.py` | Dave Hylands ([@dhylands](https://github.com/dhylands)) | [dhylands/python_lcd](https://github.com/dhylands/python_lcd) |

Both are MIT-licensed. Their copyright and licence notices remain with their authors.