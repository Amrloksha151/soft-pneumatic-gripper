# Pneumonic Gate

Pneumonic Gate is the Tauri desktop operator console for the GATE pneumatic gripper. It discovers boards over UDP and uses the firmware's protocol v1 NDJSON TCP service for authenticated control and live telemetry.

## Included

- UDP beacon discovery on port `47800` and direct IPv4 address connection.
- SHA-256 challenge response using the board's `AUTH_TOKEN`.
- Controller and observer sessions, including `take_control` requests.
- Live telemetry, state, acknowledgements, errors, device events, and offline event replay.
- Manual mode selection, hold-to-jog, and hold-to-run vacuum control.
- Auto mode joint pose, home, grip, and vacuum release commands.
- Stop, cancel, reset, and an always-visible emergency-stop action.
- A pressure history view and subsystem/device state indicators.

The interface uses a bundled Spectral/Work Sans type system and an ink-on-parchment visual language: warm editorial grays, hairline rules, terracotta accents, and a dark “night reading” theme. Both themes are available from the top-right theme control, and the initial theme follows the operating system preference.

The firmware remains responsible for validating commands and enforcing hardware limits. The desktop app does not run image inference yet; automatic mode currently sends operator-entered pose and grip targets.

## DualSense controller

A DualSense controller connected by USB or Bluetooth is polled by the desktop app through `gilrs`. The **Controls** view shows whether a controller is detected and lets you explicitly activate or pause it. Press **R3** on the controller to toggle it as well. Controller commands are ignored until activation, and motion requires an active `controller` session with **L1** held.

Mapping:

- **L1** — deadman; hold for jog, release to stop.
- **Left stick / right stick** — jog `J1`/`J2` and `J3`/`J4`. Holding a stick repeats bounded jog commands.
- **R2 / L2** — vacuum on / vent.
- **Cross / Circle** — AUTO move to the console's current joint targets / home.
- **Square / Triangle** — grip at the console's vacuum target / vent the gripper.
- **Create / Options** — MANUAL / IDLE and stop.
- **L3 / R3** — reset / toggle controller.
- **Mute** — ESTOP when the platform exposes it as an extra controller button; the visible app ESTOP remains available regardless.

Releasing a stick, releasing L1, pausing the controller, losing window focus, disconnecting the device, or entering a fault sends zero jog and vacuum-off commands. The firmware then ramps velocity to zero and leaves positional joints at the pose already reached; Pneumonic Gate does not send `home` on release. J3 is a continuous servo with an estimated angle, so its absolute pose is approximate. The app stops J3 after 7.5 seconds of continuous jog; center the stick to reset that hold limit before the firmware's 8-second limit can fault.

Observer sessions stay read-only except for safety actions. ESTOP is accepted from any authenticated session.

## Development

- **Desktop:** Tauri v2 and Rust
- **Frontend:** React, TypeScript, and Vite

Run inside `gate/`:

- `npm install` — install frontend dependencies
- `npm run tauri dev` — launch the desktop application
- `npm run build` — type-check and build the frontend bundle
- `npm run tauri build` — build the release application

To connect, discover the board or enter its IPv4 address (the default TCP port is `47801`) and enter the same `AUTH_TOKEN` configured on the board. Discovery uses UDP port `47800` and may be limited by host or network firewall rules.

The Windows Tauri build requires the Rust toolchain and Microsoft C++ build tools. If Visual Studio Build Tools are not initialized in the shell, use the x64 Native Tools Command Prompt before running Tauri commands.
