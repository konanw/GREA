"""Find an installed Chromium browser and drive an own headless process over its DevTools protocol.

The process has its own profile directory, so the user's browser, its sign-ins and its windows are never involved. Only
the standard library is used: the WebSocket client below covers what a local DevTools endpoint needs.
"""

import base64
import contextlib
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")
MAC = ("Google Chrome", "Microsoft Edge", "Chromium")
WINDOWS = (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe")
FLAGS = ("--headless=new", "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
         "--disable-sync", "--disable-background-networking", "--disable-component-update", "--mute-audio",
         "--password-store=basic", "--use-mock-keychain", "--enable-unsafe-swiftshader", "--hide-scrollbars")
# A browser on a busy machine may need this long until it answers; every step of the startup shares it.
STARTUP = 60


class BrowserError(RuntimeError):
    pass


class Unresponsive(BrowserError):
    """The connection is fine but the page did not answer: its main thread is busy or blocked."""


def find_browser():
    """Path of an installed Chrome, Edge or Chromium, or None. Never installs one."""
    if sys.platform == "darwin":
        places = [base / f"{name}.app/Contents/MacOS/{name}" for name in MAC
                  for base in (Path("/Applications"), Path.home() / "Applications")]
    elif os.name == "nt":
        roots = [os.environ.get(name) for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        places = [Path(root) / name for name in WINDOWS for root in roots if root]
    else:
        places = [Path(found) for name in NAMES if (found := shutil.which(name))]
    return next((str(path) for path in places if path.is_file()), None)


class WebSocket:
    """Text frames to and from a local server."""

    def __init__(self, host, port, path, timeout=20):
        self.socket = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                             f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buffer = b""
        while b"\r\n\r\n" not in self.buffer:
            self._more()
        head, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0] + b" ":
            raise BrowserError("The browser refused the DevTools connection")
        self.message = b""

    def _more(self):
        chunk = self.socket.recv(1 << 20)
        if not chunk:
            raise BrowserError("The browser closed the DevTools connection")
        self.buffer += chunk

    def _frame(self):
        """(final, opcode, payload) when a whole frame has arrived; the buffer is kept until then."""
        while True:
            if len(self.buffer) >= 2:
                size, start = self.buffer[1] & 127, 2
                if size >= 126:
                    width = 2 if size == 126 else 8
                    start += width
                    size = int.from_bytes(self.buffer[2:start], "big") if len(self.buffer) >= start else 1 << 62
                if len(self.buffer) >= start + size:
                    first, payload = self.buffer[0], self.buffer[start:start + size]
                    self.buffer = self.buffer[start + size:]
                    return bool(first & 128), first & 15, payload
            self._more()

    def send(self, text, opcode=1):
        raw, mask = text if isinstance(text, bytes) else text.encode(), os.urandom(4)
        size = len(raw)
        head = bytes([128 | opcode]) + (bytes([128 | size]) if size < 126 else
                                        bytes([254]) + struct.pack(">H", size) if size < 1 << 16 else
                                        bytes([255]) + struct.pack(">Q", size))
        self.socket.sendall(head + mask + bytes(value ^ mask[index & 3] for index, value in enumerate(raw)))

    def receive(self, deadline):
        """The next text message, or None when none arrived before the deadline."""
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self.socket.settimeout(remaining)
            try:
                final, opcode, payload = self._frame()
            except TimeoutError:
                return None
            if opcode == 9:
                self.send(payload, 10)
            elif opcode == 8:
                raise BrowserError("The browser closed the DevTools connection")
            elif opcode in (0, 1):
                self.message += payload
                if final:
                    text, self.message = self.message.decode("utf-8", "replace"), b""
                    return text

    def close(self):
        self.socket.close()


class Browser:
    """One page in an own headless browser. ``listener(method, params)`` sees every event while the caller waits."""

    def __init__(self, executable, profile, size, listener, flags=()):
        self.listener, self.number, self.answers, self.version = listener, 0, {}, ""
        self.process = subprocess.Popen(
            [executable, *FLAGS, *flags, f"--user-data-dir={profile}", f"--window-size={size[0]},{size[1]}", "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name != "nt")
        self.connection = None
        try:
            self._connect(Path(profile) / "DevToolsActivePort")
        except BaseException:
            self.close()
            raise

    def _connect(self, port_file):
        try:
            self._attach(port_file, time.monotonic() + STARTUP)
        except TimeoutError as error:
            raise BrowserError(f"The browser started but did not answer within {STARTUP} seconds") from error

    def _attach(self, port_file, deadline):
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise BrowserError(f"The browser {self.process.args[0]} ended at startup with code {self.process.returncode}. "
                                   "Inside of a sandbox it often may not start; run the command outside of it")
            try:
                lines = port_file.read_text(encoding="utf-8").splitlines()
            except (FileNotFoundError, PermissionError):
                lines = []  # Not there yet; Windows also refuses to read it while the browser writes it.
            if len(lines) >= 2:
                break
            time.sleep(0.05)
        else:
            raise BrowserError(f"The browser did not open its DevTools port within {STARTUP} seconds")
        port, direct = int(lines[0]), urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def left():
            return max(1, deadline - time.monotonic())

        def get(path):
            with direct.open(f"http://127.0.0.1:{port}{path}", timeout=left()) as response:
                return json.load(response)

        self.version = get("/json/version")["Browser"]
        while not (page := next((row for row in get("/json/list") if row["type"] == "page"), None)):
            if time.monotonic() > deadline:
                raise BrowserError("The browser opened no page")
            time.sleep(0.05)
        self.connection = WebSocket("127.0.0.1", port, "/" + page["webSocketDebuggerUrl"].split("/", 3)[3], left())

    def _receive(self, deadline):
        text = self.connection.receive(deadline)
        if text is None:
            return False
        message = json.loads(text)
        if "id" in message:
            self.answers[message["id"]] = message
        else:
            self.listener(message["method"], message.get("params", {}))
        return True

    def post(self, method, **params):
        """Send without waiting; the only safe form inside a listener."""
        self.number += 1
        self.connection.send(json.dumps(dict(id=self.number, method=method, params=params)))
        return self.number

    def call(self, method, timeout=30, **params):
        number, deadline = self.post(method, **params), time.monotonic() + timeout
        while number not in self.answers:
            if not self._receive(deadline):
                raise Unresponsive(f"{method} was not answered within {timeout} seconds")
        answer = self.answers.pop(number)
        if "error" in answer:
            raise BrowserError(f"{method}: {answer['error'].get('message')}")
        return answer["result"]

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while self._receive(deadline):
            pass

    def evaluate(self, expression, timeout=30):
        return self.call("Runtime.evaluate", timeout=timeout, expression=expression, returnByValue=True).get("result", {}).get("value")

    def close(self):
        if self.connection:
            with contextlib.suppress(OSError, BrowserError):
                self.post("Browser.close")
            self.connection.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.process.wait(timeout=10 if self.connection else 0.1)
        # Helpers can outlive the main process for a moment; the whole own session is ended.
        if os.name != "nt":
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.process.pid, signal.SIGKILL)
        elif self.process.poll() is None:
            self.process.kill()
        self.process.wait()

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.close()
