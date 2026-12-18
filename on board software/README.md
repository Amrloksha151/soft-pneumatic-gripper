# On-board Software

This folder is for the Raspberry Pi Pico firmware written in MicroPython. The firmware is responsible for controlling the gripper hardware safely and consistently; it should not depend on the desktop application or AI model to enforce device-side limits.

## Planned responsibilities

- Initialize and monitor the connected pressure sensor, valve or pump drivers, and any other configured inputs and outputs.
- Receive operating-mode and target-pressure commands from the desktop application using the project's chosen communication interface.
- Support manual targets supplied by the operator and automatic targets supplied by the vision/AI workflow.
- Validate commands against configured pressure limits before actuating hardware.
- Regulate pressure using sensor feedback and report current pressure, mode, connection state, and fault status.
- Handle stale commands, communication loss, invalid readings, startup, and shutdown by entering a documented safe state.

## Firmware structure (to be implemented)

Keep hardware initialization, pressure control, communications, and the main application loop in separable modules where practical. Define the pin assignments, sensor units, supported pressure range, control timing, and safe-state behavior alongside the implementation once the hardware is chosen.

## Safety notes

Do not treat AI output or desktop input as a safety mechanism. Enforce pressure and actuator limits on the Pico, reject malformed or out-of-range commands, and test fault handling with the pneumatic system disconnected before operating under pressure. The actual limits and emergency behavior must be established for the selected hardware.