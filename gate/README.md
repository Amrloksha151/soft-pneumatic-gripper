# Gate Desktop Application

This folder is for the desktop program that connects to and controls the Raspberry Pi Pico. The application is the operator's interface for monitoring the gripper and choosing whether pressure is controlled manually or automatically.

## Planned responsibilities

- Connect to the Pico through the communication interface selected for the project and show connection health.
- Offer clear manual and automatic modes, with the current mode visible at all times.
- In manual mode, let the operator enter a target pressure and send it to the Pico.
- In automatic mode, coordinate image capture or image input, run or request AI inference, and send the proposed pressure target to the Pico.
- Display measured pressure, requested pressure, model result where applicable, and device faults or status.
- Provide an operator-accessible stop/disconnect action and avoid sending targets when the device is unavailable.

## Mode behavior

Manual mode uses an operator-selected target. Automatic mode uses a pressure estimate from the vision/AI pipeline, subject to device-side limits. The Pico remains responsible for validating every command and applying safe pressure limits regardless of the selected mode.

## Decisions to document during implementation

Choose and document the desktop platform and framework, Pico communication protocol, camera/image source, model execution location, units and pressure range, and behavior on connection loss. Keep the UI explicit about whether a target is requested, accepted, and actually measured.

## Stack & development setup

- **Desktop framework:** Tauri v2 (`src-tauri/`, Rust backend)
- **Frontend:** React + TypeScript + Vite (`src/`)

### Useful commands (run inside `gate/`)

> **Windows MSVC note:** Visual Studio 2019 Build Tools is installed at `C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat` (not auto-discovered by `vswhere` in a plain shell). Run Tauri commands from **x64 Native Tools Command Prompt for VS 2019** or initialize `vcvars64.bat` first:
> ```bat
> call "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
> npm run tauri dev
> ```

- `npm run tauri dev` — start the Vite dev server and launch the Tauri desktop window
- `npm run build` — type-check and build the frontend bundle (`dist/`)
- `npm run tauri build` — build the release desktop application and installer
