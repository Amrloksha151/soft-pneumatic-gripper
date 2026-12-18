# AI Pneumatic Gripper

A planned IoT project for a pneumatic gripper that uses computer vision and AI to estimate an appropriate grip pressure. A Raspberry Pi Pico running MicroPython handles the physical device, while a desktop application provides manual and automatic operating modes.

## Project layout

- [`on board software/`](on%20board%20software/README.md) - MicroPython firmware and the device-side control responsibilities.
- [`gate/`](gate/README.md) - Desktop control application for connecting to the Pico and selecting operating modes.
- [`AI/`](AI/README.md) - Model files, model documentation, and related AI assets.

## Intended workflow

1. The desktop application connects to the Pico and lets the operator select manual or automatic operation.
2. In manual mode, the operator chooses the requested grip pressure from the desktop application.
3. In automatic mode, the vision/AI pipeline estimates a suitable pressure and sends a bounded target to the device.
4. The Pico applies the target through the pneumatic hardware and reports status or faults to the desktop application.

The communication method, pressure limits, sensor and valve hardware, model format, and safety thresholds still need to be selected and documented as implementation decisions. The firmware should enforce physical pressure limits independently of desktop or AI commands, and should enter a defined safe state if communication or sensing fails.

## Development status

This repository currently contains project documentation scaffolding. Firmware, desktop software, trained models, hardware specifications, and operating limits have not yet been added.