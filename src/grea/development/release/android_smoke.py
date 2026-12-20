"""Start an APK on one named device or emulator and judge what really happened.

Like the browser check it needs three things: the game keeps running, reports no problem and draws a picture.
"""

import re
import subprocess
import time
import zipfile

from grea.host.signals import exit_on_terminate
from grea.kernel.errors import fail

from . import mobile

# Threadtime lines: date time pid tid level tag: text
LINE = re.compile(r"^(\S+ +\S+) +(\d+) +(\d+) ([VDIWEF]) (.+?) *: ?(.*)$")
EXCEPTION = re.compile(r"^\s*(?:\w+\.)*\w*(?:Exception|Error)\b.*")
LIMIT = 100
LOST = re.compile(rb"device '[^']*' not found|device offline|no devices/emulators found|cannot connect to daemon|protocol fault|closed$", re.M)


class Device:
    def __init__(self, adb, serial):
        self.adb, self.serial = adb, serial

    def call(self, *command, timeout=120):
        """Run adb once, and again while the device is out of reach: another program, an Android build of Unity among them, may
        replace the adb server at any time. A command that did not reach the device did nothing, so repeating it is safe. One that
        is cut off on the way ends with 255 and no message; all of them but the installation can run a second time."""
        try:
            for attempt in range(10):
                done = subprocess.run([str(self.adb), "-s", self.serial, *command], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
                cut = done.returncode == 255 and not done.stderr.strip() and command[0] != "install"
                if not done.returncode or not (cut or LOST.search(done.stderr)) or attempt == 9:
                    return done
                time.sleep(1)
        except subprocess.TimeoutExpired:
            fail("RELEASE_DEVICE", self.serial, f"设备没有在 {timeout} 秒内响应：adb {' '.join(command[:3])}")

    def run(self, *command, timeout=120, binary=False):
        done = self.call(*command, timeout=timeout)
        if done.returncode:
            fail("RELEASE_DEVICE", self.serial, (done.stderr or done.stdout).decode("utf-8", "replace").strip()[-800:] or "adb 失败")
        return done.stdout if binary else done.stdout.decode("utf-8", "replace").strip()

    def shell(self, *command, **options):
        return self.run("shell", *command, **options)

    def screenshot(self):
        for _ in range(5):
            raw = self.run("exec-out", "screencap", "-p", binary=True)
            if raw.endswith(b"IEND\xaeB`\x82"):
                return raw  # A connection that breaks off leaves half a picture and no error.
        fail("RELEASE_DEVICE", self.serial, "设备没有给出完整的截图。")

    def quiet(self, *command):
        """Commands like pidof end with 1 when there is nothing to report."""
        return self.call("shell", *command).stdout.decode("utf-8", "replace").strip()


def devices(adb):
    done = subprocess.run([str(adb), "devices"], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    rows = [line.split() for line in done.stdout.decode("utf-8", "replace").splitlines()[1:] if line.strip()]
    return {row[0]: row[1] for row in rows if len(row) >= 2}


def connect(adb, serial):
    known, deadline = devices(adb), time.monotonic() + 10
    while serial and known.get(serial) in (None, "offline") and time.monotonic() < deadline:
        time.sleep(0.5)  # An adb server that was just started finds its devices a moment later.
        known = devices(adb)
    if not serial:
        fail("RELEASE_DEVICE", "--device", "用 --device 指定在哪台设备上检查。现在连着：" + ("、".join(sorted(known)) or "没有设备"))
    if known.get(serial) != "device":
        state = {"unauthorized": "没有授权这台电脑调试", "offline": "离线"}.get(known.get(serial), "没有连接")
        fail("RELEASE_DEVICE", serial, f"设备{state}。现在连着：" + ("、".join(sorted(known)) or "没有设备"))
    return Device(adb, serial)


def processes(log, name):
    """Every process the system started for the game, also one that ended at once."""
    return set(re.findall(rf"Start proc (\d+):{re.escape(name)}[/:]", log))


def problems(log, pids):
    """Crashes, exceptions and errors of the game's processes, counted by text."""
    rows, java, message, blank = {}, False, None, False

    def add(kind, text):
        key = (kind, text.strip()[:2000] or "(empty)")
        if key in rows or len(rows) < LIMIT:
            rows[key] = rows.get(key, 0) + 1

    for line in log.splitlines():
        found = LINE.match(line)
        if not found or found.group(2) not in pids:
            continue
        stamp, _, thread, level, tag, text = found.groups()
        if tag == "AndroidRuntime" and level == "E":
            if text.startswith("FATAL EXCEPTION"):
                java = True
            elif java and not text.startswith("Process:"):
                add("crash", text)  # The exception itself is the line after the process.
                java = False
        elif tag == "libc" and level == "F":
            add("crash", text)
        elif tag == "Unity" and level in "EF":
            # Unity writes a message and its call stack line by line, all with one time and thread. The first line says it.
            first = message != (stamp, thread) or blank and EXCEPTION.match(text)
            message, blank = (stamp, thread), not text.strip()
            if first and text.strip():
                add("exception" if EXCEPTION.match(text) else "console", text)
    return [dict(kind=kind, text=text, count=count) for (kind, text), count in rows.items()]


def ready(manifest, root, adb, serial):
    """The connected device, once it is certain that this build can be installed there and replaces nothing."""
    if manifest["parameters"]["package"] != "apk":
        fail("RELEASE_PACKAGE_FORMAT", manifest["releaseId"], "AAB 不能直接安装。用同一份源码加 --package apk 构建一次来检查。")
    package, name = root / f"{mobile.NAME}.apk", manifest["app"]["id"]
    device = connect(adb, serial)
    if device.shell("getprop", "sys.boot_completed") != "1":
        fail("RELEASE_DEVICE", serial, "设备还没有启动完成，稍后重试。")
    supported = device.shell("getprop", "ro.product.cpu.abilist").split(",")
    with zipfile.ZipFile(package) as archive:
        built = {found[0] for entry in archive.namelist() if (found := mobile.library(entry))}
    if not built & set(supported):
        fail("RELEASE_DEVICE", serial, f"设备的处理器是 {'、'.join(supported)}，安装包里只有 {'、'.join(sorted(built))}。")
    if name in (row.removeprefix("package:") for row in device.shell("pm", "list", "packages", name).split()):
        # Removing it would delete the saved games of whoever uses this device.
        fail("RELEASE_APP_INSTALLED", name, "设备上已经装了这个游戏，为了不动它的存档，没有继续。请先自己卸载，或换一台设备。")
    return device


def observe(device, manifest, root, directory, seconds, picture):
    """Install, start, watch and remove the game; returns plain observations."""
    package, name = root / f"{mobile.NAME}.apk", manifest["app"]["id"]
    seen = dict(state="loading", startSeconds=None, memoryBytes=None, screenshots=[])
    with exit_on_terminate():
        try:
            device.run("install", str(package), timeout=1200)
            watch(device, name, directory, seconds, picture, seen)
        finally:
            device.quiet("pm", "uninstall", name)
    size = re.findall(r"(\d+x\d+)", device.shell("wm", "size"))
    return dict(seen, viewport=size[-1] if size else "unknown", browser=None, heapBytes=None,
                device=dict(serial=device.serial, model=device.shell("getprop", "ro.product.model") or "unknown",
                            android=device.shell("getprop", "ro.build.version.release") or "unknown", abi=device.shell("getprop", "ro.product.cpu.abi") or "unknown"))


def watch(device, name, directory, seconds, picture, seen):
    device.run("logcat", "-c")
    activity = device.shell("cmd", "package", "resolve-activity", "--brief", name).splitlines()[-1].strip()
    if "/" not in activity:
        fail("RELEASE_ARTIFACT_FAILED", name, "安装包里没有可以启动的界面。")
    started = time.monotonic()
    device.shell("am", "start", "-W", "-n", activity, timeout=300)
    seen["startSeconds"] = round(time.monotonic() - started, 1)
    for number, share in enumerate((0.6, 0.4), 1):
        time.sleep(seconds * share)
        path = directory / f"screen-{number}.png"
        path.write_bytes(device.screenshot())
        seen["screenshots"].append(picture(path))
    alive = device.quiet("pidof", name)
    total = re.search(r"TOTAL PSS:\s+(\d+)", device.quiet("dumpsys", "meminfo", name)) if alive else None
    seen["memoryBytes"] = int(total.group(1)) * 1024 if total else None
    log = device.run("logcat", "-d", "-v", "threadtime", binary=True, timeout=300).decode("utf-8", "replace")
    (directory / "logcat.txt").write_text(log, encoding="utf-8", newline="\n")
    front = device.quiet("dumpsys", "activity", "activities")
    seen.update(state="ready" if alive else "ended", issues=problems(log, processes(log, name)), renderer=None,
                hidden=bool(alive) and not any(name in line for line in front.splitlines() if "ResumedActivity" in line))
