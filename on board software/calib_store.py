"""
calib_store.py - Flash persistence for calibration parameters with CRC32
integrity verification.

Never called from the active motion control loop; only invoked at boot and
from the interactive calibration utility (`calibrate.py`).
"""

import json

try:
    import binascii
except ImportError:
    binascii = None


def _crc32_bytes(data_bytes):
    """Compute unsigned 32-bit CRC using binascii if available, else pure Python."""
    if binascii is not None and hasattr(binascii, "crc32"):
        return binascii.crc32(data_bytes) & 0xFFFFFFFF
    crc = 0xFFFFFFFF
    for b in data_bytes:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xEDB88320
            else:
                crc >>= 1
    return crc ^ 0xFFFFFFFF


def compute_checksum(payload_dict):
    """Deterministic CRC32 hex digest over canonical JSON of calibration data."""
    keys = sorted(payload_dict.keys())
    ordered = []
    for k in keys:
        ordered.append((k, payload_dict[k]))
    raw = json.dumps(ordered).encode("utf-8")
    return "%08x" % _crc32_bytes(raw)


def save_calibration(path, data):
    """
    Save calibration dictionary `data` to `path` with an embedded checksum.
    Writes via a temp file + rename when supported to reduce corruption risk.
    """
    envelope = {
        "version": 1,
        "data": data,
        "crc32": compute_checksum(data),
    }
    encoded = json.dumps(envelope)
    tmp_path = path + ".tmp"
    try:
        import os
        with open(tmp_path, "w") as fp:
            fp.write(encoded)
        try:
            os.remove(path)
        except OSError:
            pass
        os.rename(tmp_path, path)
    except Exception:
        with open(path, "w") as fp:
            fp.write(encoded)


def load_calibration(path):
    """
    Load and verify calibration data from `path`.
    Returns `(data_dict, status_str)` where `data_dict` is None if missing or invalid.
    """
    try:
        with open(path, "r") as fp:
            raw = fp.read()
    except OSError:
        return None, "missing"

    try:
        envelope = json.loads(raw)
        data = envelope["data"]
        expected = envelope["crc32"]
    except Exception:
        return None, "corrupt_json"

    if not isinstance(data, dict):
        return None, "invalid_schema"

    actual = compute_checksum(data)
    if actual != expected:
        return None, "checksum_mismatch"

    return data, "ok"


def apply_calibration_to_config(cfg, data):
    """
    Apply validated calibration values onto `config` in-memory dictionaries.
    Only known calibration fields are applied; safety physical bounds remain intact.
    """
    if not data:
        return

    joints_cal = data.get("joints", {})
    for jname, cal in joints_cal.items():
        if jname not in cfg.JOINTS or not isinstance(cal, dict):
            continue
        jcfg = cfg.JOINTS[jname]
        for key in ("min_us", "max_us", "min_deg", "max_deg", "home_deg", "neutral_us", "deadband_us"):
            if key in cal:
                jcfg[key] = cal[key]
        if "inverted" in cal:
            jcfg["inverted"] = bool(cal["inverted"])
        if "speed_table" in cal and isinstance(cal["speed_table"], list):
            jcfg["speed_table"] = tuple((float(p[0]), float(p[1])) for p in cal["speed_table"])

    pres = data.get("pressure", {})
    if isinstance(pres, dict):
        if "zero_offset" in pres:
            cfg.PRESSURE_ZERO_OFFSET = float(pres["zero_offset"])
        if "scale_kpa_per_unit" in pres:
            cfg.PRESSURE_SCALE_KPA_PER_UNIT = float(pres["scale_kpa_per_unit"])

    lc = data.get("loadcell", {})
    if isinstance(lc, dict):
        if "tare_offset" in lc:
            cfg.LOADCELL_TARE_OFFSET = float(lc["tare_offset"])
        if "scale_counts_per_kg" in lc:
            cfg.LOADCELL_SCALE_COUNTS_PER_KG = float(lc["scale_counts_per_kg"])
