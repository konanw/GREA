"""Whether the server a case is about to use is the one the suite has just started.

A fixed port can still belong to an earlier run or to another project. The Player would connect there without noticing,
and every result would describe the wrong server. So the listener behind each address of the ready line must belong to
the process group the suite started.
"""

import re
import socket
import subprocess
import time
from urllib.parse import urlsplit

from .qa_progression_evidence import MISSING, _value, parse_path

LSOF = "/usr/sbin/lsof"
NAMES = ("url", "tcpAddress", "address", "addr", "listen", "endpoint", "port")  # Top-level names looked at when none are declared.
LOCAL = {"", "*", "localhost", "127.0.0.1", "0.0.0.0", "::1", "::"}
TAKEN = re.compile(rb"address already in use|EADDRINUSE", re.IGNORECASE)
LISTEN_SECONDS = 3


class ForeignServer(ValueError):
    pass


def local_port(value):
    """The port of a URL, host:port or number on this computer; None for anything else."""
    if type(value) is int or isinstance(value, str) and value.isascii() and value.isdecimal():
        port, host = int(value), ""
    elif isinstance(value, str):
        try:
            parts = urlsplit(value if "://" in value else "//" + value)
            port, host = parts.port, parts.hostname or ""
        except ValueError:
            return None
        port = port or {"http": 80, "ws": 80, "https": 443, "wss": 443}.get(parts.scheme)
    else:
        return None
    return port if port and 0 < port < 65536 and host in LOCAL else None


def listeners(port):
    """[(pid, process group)] of every process that listens on this TCP port, as far as this user may see them."""
    done = subprocess.run([LSOF, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpg"], capture_output=True, text=True, timeout=10)
    found, pid = [], None
    for line in done.stdout.splitlines():
        if line[:1] == "p":
            pid = int(line[1:])
        elif line[:1] == "g" and pid is not None:
            found.append((pid, int(line[1:])))
    return found


def _answers(port):
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as probe:
                probe.settimeout(1)
                if probe.connect_ex((host, port)) == 0:
                    return True
        except OSError:
            continue
    return False


def taken(log):
    """Whether the server itself reported that its port was in use."""
    try:
        return bool(TAKEN.search(log.read_bytes()[-65536:]))
    except OSError:
        return False


def verify(ready, group, declared=()):
    """Raise ForeignServer when an address leads to another server; otherwise tell what was checked.

    ``declared`` are paths into the ready line. Each must name a local address that the started server listens on.
    Without them the usual names are looked at, and an address nobody can be found for only stays unchecked."""
    if declared:
        places = {path: _value(ready, parse_path(path)) for path in declared}
        for path, value in places.items():
            if value is MISSING or local_port(value) is None:
                raise ForeignServer(f"The ready line has no local address at {path} (runner.server.addressPaths)")
    else:
        places = {name: ready[name] for name in NAMES if isinstance(ready, dict) and name in ready}
    ports = dict.fromkeys(port for value in places.values() if (port := local_port(value)))
    if not ports:
        return dict(status="not_checked", reason="The ready line names no local address; name its place in runner.server.addressPaths")
    deadline = time.monotonic() + LISTEN_SECONDS
    for port in ports:
        while True:
            try:
                found = listeners(port)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                if declared:
                    raise ForeignServer(f"Cannot tell which process listens on port {port}: {error}") from error
                return dict(status="not_checked", reason=f"Cannot tell which process listens on port {port}")
            if other := [pid for pid, owner in found if owner != group]:
                raise ForeignServer(f"Port {port} is used by another process (PID {other[0]}), not only by the server of this case. "
                                    "Stop that process or let the server choose a free port; nothing was tested")
            if found:
                break
            if time.monotonic() < deadline:
                time.sleep(0.1)
                continue
            if _answers(port):  # Another user's process: it answers, but its owner is hidden.
                raise ForeignServer(f"Port {port} is answered by a process that the server of this case did not start; nothing was tested")
            if declared:
                raise ForeignServer(f"The server reported port {port} but does not listen on it")
            return dict(status="not_checked", reason=f"Nothing listens on the reported TCP port {port}")
    return dict(status="own", ports=list(ports))
