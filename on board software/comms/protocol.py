"""
comms/protocol.py - Protocol v1 message framing, envelope validation,
error codes, and SHA-256 auth digest helpers.
"""

import hashlib
import json
import config

try:
    import binascii
except ImportError:
    binascii = None


def sha256_hex(text):
    """Compute lowercase SHA-256 hex digest of UTF-8 string."""
    h = hashlib.sha256(text.encode("utf-8"))
    if hasattr(h, "hexdigest"):
        return h.hexdigest()
    digest = h.digest()
    if binascii is not None:
        return binascii.hexlify(digest).decode("ascii")
    return "".join("%02x" % b for b in digest)


def make_message(msg_type, msg_id, ts_ms, payload=None):
    """Construct protocol-compliant envelope dict."""
    return {
        "proto": config.PROTOCOL_VERSION,
        "type": msg_type,
        "id": msg_id,
        "ts": int(ts_ms),
        "payload": payload if payload is not None else {},
    }


def encode_line(msg_dict):
    """Encode message dictionary as a single NDJSON line."""
    return (json.dumps(msg_dict) + "\n").encode("utf-8")


def make_error(msg_id, ts_ms, code, message):
    """Construct structured error response."""
    return make_message(
        "error",
        msg_id,
        ts_ms,
        {"code": str(code), "message": str(message)},
    )


def make_ack(msg_id, ts_ms, status="accepted", detail=None):
    """Construct structured command acknowledgement."""
    pl = {"status": status}
    if detail is not None:
        pl["detail"] = detail
    return make_message("ack", msg_id, ts_ms, pl)


def parse_and_validate_line(raw_bytes):
    """
    Parse a received JSON line and validate required envelope fields & protocol version.
    Returns `(msg_dict, err_code, err_msg)`.
    """
    if len(raw_bytes) > config.TCP_MAX_LINE_BYTES:
        return None, "LINE_TOO_LONG", "Message exceeds %d bytes" % config.TCP_MAX_LINE_BYTES

    try:
        text = raw_bytes.decode("utf-8").strip()
        if not text:
            return None, "EMPTY_LINE", "Empty message"
        obj = json.loads(text)
    except Exception:
        return None, "MALFORMED_JSON", "Invalid UTF-8 or JSON syntax"

    if not isinstance(obj, dict):
        return None, "INVALID_ENVELOPE", "JSON root must be an object"

    proto = obj.get("proto")
    if proto != config.PROTOCOL_VERSION:
        return (
            None,
            "PROTO_MISMATCH",
            "Protocol version %s != expected %d" % (str(proto), config.PROTOCOL_VERSION),
        )

    mtype = obj.get("type")
    if not isinstance(mtype, str) or not mtype:
        return None, "INVALID_ENVELOPE", "Missing or invalid 'type' field"

    if "id" not in obj:
        obj["id"] = None
    if "payload" not in obj or obj["payload"] is None:
        obj["payload"] = {}

    return obj, None, None
