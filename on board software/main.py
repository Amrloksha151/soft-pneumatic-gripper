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
    """Force pump MOSFET LOW and servo pins LOW before full subsystem init.

    Respects config.SUBSYSTEMS so pins belonging to disabled hardware are
    never touched (important when testing subsystems independently).
    """
    if config.subsystem_enabled("actuation", "pump"):
        try:
            DigitalOut(get_pin_id("pump_pwm"), initial=0, purpose="boot_pump_safe")
        except Exception:
            pass
    if config.subsystem_enabled("actuation", "valve") and config.HAS_RELEASE_VALVE:
        try:
            inactive = 0 if config.RELEASE_VALVE_ACTIVE_HIGH else 1
            DigitalOut(get_pin_id("release_valve"), initial=inactive, purpose="boot_valve_safe")
        except Exception:
            pass
    if config.subsystem_enabled("actuation", "servos"):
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

    # Secrets are only needed when a network-facing component is active. This
    # lets pure-hardware or host tests run with communication + AI disabled.
    need_secrets = (
        config.subsystem_enabled("communication")
        or config.subsystem_enabled("ai")
    )
    if need_secrets:
        try:
            import secrets
        except ImportError:
            raise RuntimeError("Missing secrets.py (copy secrets.example.py -> secrets.py)")
        if getattr(secrets, "CAMERA_STREAM_URL", ""):
            config.CAMERA_STREAM_URL = secrets.CAMERA_STREAM_URL
    else:
        secrets = None
        log.info("BOOT", "Secrets not loaded (communication and AI disabled)")

    from control.controller import RobotController

    controller = RobotController()
    controller.camera_url = config.CAMERA_STREAM_URL

    # Communication subsystem -------------------------------------------------
    wifi = None
    discovery = None
    tcp_server = None
    discovery_ref = [None]

    def _on_wifi_reconnect(new_ip):
        if discovery_ref[0] is not None:
            discovery_ref[0].trigger_fast_beacons()

    if config.subsystem_enabled("communication"):
        from comms.wifi import WiFiManager
        from comms.discovery import DiscoveryService
        from comms.tcp_server import TcpControlServer

        if config.subsystem_enabled("communication", "wifi"):
            wifi = WiFiManager(secrets, on_reconnect_cb=_on_wifi_reconnect)
            log.info("BOOT", "WiFi component enabled")
        else:
            log.warn("BOOT", "WiFi component disabled")

        if config.subsystem_enabled("communication", "discovery") and wifi is not None:
            discovery = DiscoveryService(controller, wifi)
            discovery_ref[0] = discovery
            log.info("BOOT", "Discovery component enabled")
        else:
            log.warn("BOOT", "Discovery component disabled (or WiFi unavailable)")

        if config.subsystem_enabled("communication", "tcp"):
            tcp_server = TcpControlServer(controller, secrets, discovery=discovery)
            log.info("BOOT", "TCP control server component enabled")
        else:
            log.warn("BOOT", "TCP control server component disabled")
    else:
        log.warn("BOOT", "Communication subsystem disabled")

    # AI subsystem ------------------------------------------------------------
    colab = None
    if config.subsystem_enabled("ai", "colab") and wifi is not None:
        from comms.colab_client import ColabClient
        colab = ColabClient(controller, wifi, secrets)
        log.info("BOOT", "Colab AI client component enabled")
    else:
        log.warn("BOOT", "Colab AI client disabled (or WiFi unavailable)")

    await controller.startup_attach_sequence()

    # Build cooperative task list ---------------------------------------------
    tasks = [asyncio.create_task(controller.run_control_loop())]

    if wifi is not None:
        tasks.append(asyncio.create_task(wifi.run()))
    if discovery is not None:
        tasks.append(asyncio.create_task(discovery.run()))
    if tcp_server is not None:
        tasks.append(asyncio.create_task(tcp_server.run()))
    if wifi is not None:
        tasks.append(asyncio.create_task(_sync_wifi_rssi(controller, wifi)))
    if config.subsystem_enabled("system", "status_led"):
        tasks.append(asyncio.create_task(_status_led_task(led, controller, wifi)))
    if colab is not None and colab.enabled:
        tasks.append(asyncio.create_task(colab.run()))

    log.info("BOOT", "Starting %d cooperative tasks" % len(tasks))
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
