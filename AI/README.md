# AI Models

This folder is reserved for the models and supporting assets used to estimate an appropriate gripper pressure from computer-vision input.

## Suggested contents

- Trained model files and any required labels, configuration, or preprocessing metadata.
- A short description for each model: purpose, input format, output meaning, units, and expected input dimensions.
- Training and evaluation notes, including dataset provenance, validation results, and known limitations.
- Version information and any conversion or quantization steps needed for deployment.

## Runtime placement

Decide whether inference runs on the desktop application or on another capable host. Do not assume the Raspberry Pi Pico can run a particular computer-vision model: check memory, processor, and MicroPython/runtime constraints before selecting a deployment target. If inference runs off-device, the desktop side should send a bounded pressure target to the Pico, which must independently validate it.

No model files are present yet. Avoid committing private or restricted datasets, credentials, or large generated artifacts without first choosing an appropriate storage policy.