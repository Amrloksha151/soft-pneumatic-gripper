"""
logger.py - Lightweight level logger with serial output and optional rotating
file persistence. Designed to avoid heavy allocations in hot control paths.
"""

import time

try:
    import os
except ImportError:
    os = None

LEVELS = {
    "DEBUG": 10,
    "INFO": 20,
    "WARN": 30,
    "ERROR": 40,
}


class Logger:
    """Structured prefix logger safe for both MicroPython and CPython host tests."""

    def __init__(
        self,
        level="INFO",
        to_file=False,
        file_path="gate_fw.log",
        max_bytes=32768,
        rotations=2,
    ):
        self.level_num = LEVELS.get(level, 20)
        self.to_file = to_file
        self.file_path = file_path
        self.max_bytes = max_bytes
        self.rotations = max(1, int(rotations))
        self._write_count = 0

    def set_level(self, level):
        """Update active minimum log level."""
        self.level_num = LEVELS.get(level, self.level_num)

    def _timestamp_ms(self):
        if hasattr(time, "ticks_ms"):
            return time.ticks_ms()
        return int(time.monotonic() * 1000)

    def _rotate_if_needed(self):
        if not self.to_file or os is None:
            return
        try:
            st = os.stat(self.file_path)
            size = st[6]
        except OSError:
            return
        if size < self.max_bytes:
            return

        # Shift older rotations (.1 -> .2, etc.)
        for idx in range(self.rotations - 1, 0, -1):
            src = "%s.%d" % (self.file_path, idx)
            dst = "%s.%d" % (self.file_path, idx + 1)
            try:
                os.remove(dst)
            except OSError:
                pass
            try:
                os.rename(src, dst)
            except OSError:
                pass

        try:
            os.rename(self.file_path, "%s.1" % self.file_path)
        except OSError:
            try:
                os.remove(self.file_path)
            except OSError:
                pass

    def log(self, level, tag, msg):
        """Emit a log line if level >= configured threshold."""
        lvl = LEVELS.get(level, 20)
        if lvl < self.level_num:
            return
        line = "[%08d][%s][%s] %s" % (self._timestamp_ms(), level, tag, msg)
        print(line)
        if self.to_file:
            self._write_count += 1
            if (self._write_count & 0x0F) == 0:
                self._rotate_if_needed()
            try:
                with open(self.file_path, "a") as fp:
                    fp.write(line)
                    fp.write("\n")
            except OSError:
                pass

    def debug(self, tag, msg):
        self.log("DEBUG", tag, msg)

    def info(self, tag, msg):
        self.log("INFO", tag, msg)

    def warn(self, tag, msg):
        self.log("WARN", tag, msg)

    def error(self, tag, msg):
        self.log("ERROR", tag, msg)


_default_logger = None


def get_logger():
    """Return process-wide singleton logger configured from config.py."""
    global _default_logger
    if _default_logger is None:
        import config
        _default_logger = Logger(
            level=getattr(config, "LOG_LEVEL", "INFO"),
            to_file=getattr(config, "LOG_TO_FILE", False),
            file_path=getattr(config, "LOG_FILE_PATH", "gate_fw.log"),
            max_bytes=getattr(config, "LOG_MAX_BYTES", 32768),
            rotations=getattr(config, "LOG_ROTATIONS", 2),
        )
    return _default_logger
