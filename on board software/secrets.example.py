"""
secrets.example.py - Copy this file to `secrets.py` (git-ignored) and fill in
your real credentials before flashing to the microcontroller.
"""

WIFI_SSID = "YOUR_WIFI_SSID"
WIFI_PASSWORD = "YOUR_WPA2_PASSWORD"      # Must be non-empty (WPA2+ required)
WIFI_COUNTRY = "US"                       # ISO 3166-1 alpha-2 country code (e.g. "US", "GB", "DE")

# Shared secret for SHA-256 nonce handshake with the Gate desktop app
AUTH_TOKEN = "change-me-to-a-long-random-shared-secret"

# Optional Colab AI endpoint (used only when config.COLAB_ENABLED = True)
COLAB_URL = ""                            # e.g. "https://your-colab-tunnel.example/api/step"
COLAB_TOKEN = ""

# Optional override for ESP32-CAM MJPEG/RTSP URL reported in telemetry
CAMERA_STREAM_URL = "http://192.168.1.99:81/stream"
