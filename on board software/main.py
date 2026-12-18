"""
main.py - Entry point for Gate robotic arm + vacuum gripper firmware.

Boot sequence:
1. Force pump OFF and servo outputs LOW/detached immediately before any init.
2. Load & verify CRC32 calibration file (`calib.json`) if present.
3. Load `secrets.py` (WiFi SSID/WPA2 password, country, AUTH_TOKEN).
4. Start RobotController and sequential servo attach.
5. Run cooperative `uasyncio` tasks (control loop, WiFi, UDP discovery,
   TCP NDJSON server, Colab HTTP client, status LED).
6. On any unhandled exception, immediately force pump OFF and servos safe.
"""

import sys
import config
from logger import get_logger
from calib_store import apply_calibration_to_config, load_calibration
from hal.board import StatusLED, get_firmware_version_str, get_pin_id
from hal.gpio import DigitalOut

try:
    import asyncio
except ImportError:
    import uasyncio as asyncio


def _force_hardware_safe_early():
    """Force pump MOSFET LOW and servo pins LOW before full subsystem init."""
    try:
        DigitalOut(get_pin_id("pump_pwm"), initial=0, purpose="boot_pump_safe")
    except Exception:
        pass
    if config.HAS_RELEASE_VALVE:
        try:
            inactive = 0 if config.RELEASE_VALVE_ACTIVE_HIGH else 1
            DigitalOut(get_pin_id("release_valve"), initial=inactive, purpose="boot_valve_safe")
        except Exception:
            pass
    for j in config.JOINT_NAMES:
        try:
            DigitalOut(get_pin_id(config.JOINTS[j]["pin_key"]), initial=0, purpose="boot_servo_" + j)
        except Exception:
            pass


async def _status_led_task(led, controller, wifi):
    """Blink status LED by state: fast blink on FAULT/ESTOP, solid on client link."""
    while True:
        st = controller.fsm.state
        if st in (controller.fsm.FAULT, controller.fsm.ESTOP):
            led.toggle()
            await asyncio.sleep_ms(150)
        elif controller.client_connected:
            led.set(True)
            await asyncio.sleep_ms(500)
        elif wifi is not None and wifi.connected:
            led.toggle()
            await asyncio.sleep_ms(500)
        else:
            led.toggle()
            await asyncio.sleep_ms(1000)


async def _sync_wifi_rssi(controller, wifi):
    """Periodically mirror WiFi RSSI into controller telemetry without blocking."""
    while True:
        controller.wifi_rssi = wifi.rssi if wifi is not None else 0
        await asyncio.sleep(1)


async def _app_main():
    log = get_logger()
    led = StatusLED()
    log.info("BOOT", "Board=%s FW=%s" % (config.ACTIVE_PROFILE["name"], get_firmware_version_str()))

    cal_data, cal_status = load_calibration(config.CALIB_FILE_PATH)
    if cal_status == "ok":
        apply_calibration_to_config(config, cal_data)
        log.info("BOOT", "Loaded calibration from %s" % config.CALIB_FILE_PATH)
    else:
        log.warn("BOOT", "Using default calibration (%s)" % cal_status)

    try:
        import secrets
    except ImportError:
        raise RuntimeError("Missing secrets.py (copy secrets.example.py -> secrets.py)")

    if getattr(secrets, "CAMERA_STREAM_URL", ""):
        config.CAMERA_STREAM_URL = secrets.CAMERA_STREAM_URL

    from control.controller import RobotController
    from comms.wifi import WiFiManager
    from comms.discovery import DiscoveryService
    from comms.tcp_server import TcpControlServer
    from comms.colab_client import ColabClient

    controller = RobotController()
    controller.camera_url = config.CAMERA_STREAM_URL

    discovery_ref = [None]

    def _on_wifi_reconnect(new_ip):
        if discovery_ref[0] is not None:
            discovery_ref[0].trigger_fast_beacons()

    wifi = WiFiManager(secrets, on_reconnect_cb=_on_wifi_reconnect)
    discovery = DiscoveryService(controller, wifi)
    discovery_ref[0] = discovery
    tcp_server = TcpControlServer(controller, secrets, discovery=discovery)
    colab = ColabClient(controller, wifi, secrets)

    await controller.startup_attach_sequence()

    tasks = [
        asyncio.create_task(controller.run_control_loop()),
        asyncio.create_task(wifi.run()),
        asyncio.create_task(discovery.run()),
        asyncio.create_task(tcp_server.run()),
        asyncio.create_task(_sync_wifi_rssi(controller, wifi)),
        asyncio.create_task(_status_led_task(led, controller, wifi)),
    ]
    if colab.enabled:
        tasks.append(asyncio.create_task(colab.run()))

    await asyncio.gather(*tasks)


def main():
    _force_hardware_safe_early()
    try:
        asyncio.run(_app_main())
    except KeyboardInterrupt:
        _force_hardware_safe_early()
        print("Stopped by KeyboardInterrupt; actuators forced safe.")
    except Exception as exc:
        _force_hardware_safe_early()
        if hasattr(sys, "print_exception"):
            sys.print_exception(exc)
        else:
            print("FATAL:", exc)


if __name__ == "__main__":
    main()
