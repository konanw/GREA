"""Machine-wide background Player slots with pressure-aware admission."""

import os
from pathlib import Path
import re
import subprocess
import sys
import time

from grea.host.files import lock_descriptor


SLOT_DIRECTORY = Path("/tmp")


def free_memory_percent():
    try:
        if sys.platform == "darwin":
            stats = subprocess.run(["/usr/bin/memory_pressure"], capture_output=True, text=True,
                                   timeout=1, check=True).stdout
            match = re.search(r"free percentage:\s*(\d+)%", stats)
            return float(match[1]) if match else 0
        if sys.platform.startswith("linux"):
            stats = Path("/proc/meminfo").read_text()
            available = re.search(r"^MemAvailable:\s*(\d+)", stats, re.MULTILINE)
            total = re.search(r"^MemTotal:\s*(\d+)", stats, re.MULTILINE)
            return 100 * int(available[1]) / int(total[1]) if available and total and int(total[1]) else 0
    except (OSError, subprocess.SubprocessError):
        pass
    return 0


class PlayerSlots:
    def __init__(self, settings):
        self.maximum = int(settings.get("max", 6))
        self.load_limit = (os.cpu_count() or 1) * settings.get("loadFraction", 0.6)
        self.memory_limit = settings.get("minFreeMemoryPercent", 40)
        self.sampled_at = float("-inf")
        self.room_for_extras = False

    def _roomy(self):
        if time.monotonic() - self.sampled_at >= 1:
            load_average = getattr(os, "getloadavg", None)
            try:
                self.room_for_extras = (load_average is not None and load_average()[0] < self.load_limit
                                        and free_memory_percent() >= self.memory_limit)
            except OSError:
                self.room_for_extras = False
            self.sampled_at = time.monotonic()
        return self.room_for_extras

    def acquire(self):
        for slot in range(1, self.maximum + 1):
            if slot > 1 and not self._roomy():
                break
            path = SLOT_DIRECTORY / f"grea-progression-player-slot.{slot}"
            flags = os.O_RDONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(path, flags, 0o644)
            try:
                lock_descriptor(fd, write=True, blocking=False)
            except BlockingIOError:
                os.close(fd)
            except BaseException:
                os.close(fd)
                raise
            else:
                return fd
        return None
