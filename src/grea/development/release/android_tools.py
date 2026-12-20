"""The Android programs that come with the Unity Editor, and the adb that talks to a device."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from grea.kernel.errors import fail

from .build import support


class Tools:
    """Java programs are started through the Editor's own JDK, so nothing has to be installed and every host works alike."""

    def __init__(self, editor):
        root = support(Path(editor), "android")
        suffix = ".exe" if os.name == "nt" else ""
        self.java_home = root / "OpenJDK"
        self.java, self.jarsigner, self.keytool = (self.java_home / "bin" / (name + suffix) for name in ("java", "jarsigner", "keytool"))
        versions = sorted((root / "SDK/build-tools").glob("*/lib/apksigner.jar"), key=lambda path: [int(part) for part in path.parents[1].name.split(".") if part.isdigit()])
        self.apksigner = versions[-1] if versions else root / "SDK/build-tools/apksigner.jar"
        self.zipalign = self.apksigner.parents[1] / ("zipalign" + suffix)
        self.bundletool = next(iter(sorted((root / "Tools").glob("bundletool-all-*.jar"))), root / "Tools/bundletool.jar")
        self.adb = root / "SDK/platform-tools" / ("adb" + suffix)

    def run(self, *command, secrets=None, code="RELEASE_ANDROID_TOOL", timeout=1800):
        """Run one program and return what it printed. Secrets travel in the environment, never on the command line."""
        for part in command[:3]:
            if isinstance(part, Path) and not part.is_file():
                fail("RELEASE_ANDROID_TOOLS", part, "Unity 的 Android 模块里缺少这个工具。请在 Unity Hub 勾选 Android 的 SDK、NDK 和 OpenJDK。")
        environment = {key: value for key, value in os.environ.items() if not key.startswith("GREA_ANDROID_")}
        environment.update(JAVA_HOME=str(self.java_home), **(secrets or {}))
        done = subprocess.run([str(part) for part in command], env=environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        text = (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace").strip()
        if done.returncode:
            for value in (secrets or {}).values():
                text = text.replace(value, "***") if value else text
            # Java adds its call stack to every message.
            lines = [line for line in text.splitlines() if not line.lstrip().startswith(("at ", "... "))]
            fail(code, Path(str(command[0])).name, "\n".join(lines)[-1500:].strip() or f"退出码 {done.returncode}")
        return text


def find_adb(editor=None):
    """The user's own adb comes first: another version would restart the adb server that other programs are using."""
    name = "adb.exe" if os.name == "nt" else "adb"
    places = [Path(root) / "platform-tools" / name for root in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")) if root]
    places.append({"darwin": Path.home() / "Library/Android/sdk", "win32": Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Android/Sdk"}
                  .get(sys.platform, Path.home() / "Android/Sdk") / "platform-tools" / name)
    if found := next((path for path in places if path.is_file()), None) or shutil.which("adb"):
        return Path(found)
    return Tools(editor).adb if editor else None
