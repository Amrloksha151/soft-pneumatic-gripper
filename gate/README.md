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
