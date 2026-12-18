"""The Unity Editor a flow uses, and what its log says about a failure."""

import os
import sys
from pathlib import Path

from grea.host.provider_tools import installed_editor
from grea.kernel.errors import fail

from .flow_runner import issue
from grea.kernel.unity_version import UNITY_EDITOR

EDITOR_VERSION = UNITY_EDITOR
DOWNLOAD_MARKERS = ("ENOTFOUND", "ETIMEDOUT", "ECONNRESET", "ECONNREFUSED", "EAI_AGAIN", "Could not resolve host",
                    "Failed to connect to", "Connection timed out", "unable to access 'https://", "Operation timed out",
                    "socket hang up", "early EOF", "RPC failed")


def find_editor(version=EDITOR_VERSION):
    """The installed Editor executable, or None. Unlike the provider lookup this never installs anything."""
    if sys.platform == "darwin":
        usual = Path("/Applications/Unity/Hub/Editor") / version / "Unity.app/Contents/MacOS/Unity"
    elif os.name == "nt":
        usual = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Unity/Hub/Editor" / version / "Editor/Unity.exe"
    else:
        usual = Path.home() / "Unity/Hub/Editor" / version / "Editor/Unity"
    if usual.is_file():
        return str(usual)
    import subprocess

    from grea.common import GreaError
    from grea.registry import command, tool

    try:
        return installed_editor(command(tool("unity_cli"), install=False), version)
    except (GreaError, OSError, ValueError, subprocess.SubprocessError):
        return None


def declared_editor(path):
    editor = Path(path).expanduser().resolve()
    if not editor.is_file():
        fail("EDITOR_PATH", editor, "找不到这个 Unity 可执行文件。")
    return str(editor)


def missing_editor():
    return issue("EDITOR_MISSING", f"没有找到 Unity {EDITOR_VERSION}。安装后重试，或用 --editor-path 指定。",
                 command=["grea", "install", "unity-editor"])


def settle(flow, editor_path):
    """Settings a continued run may replace; returns the reason when one is still missing."""
    if editor := declared_editor(editor_path) if editor_path else (None if flow.setting("editor") else find_editor()):
        flow.state["settings"]["editor"] = editor
    return None if flow.setting("editor") else missing_editor()


class Missing(Exception):
    def __init__(self, reason, inferred):
        super().__init__(reason["message"])
        self.reason, self.inferred = reason, inferred


def log_failure(text):
    """The cause of a failed Editor run that its log proves, or None."""
    lines = text.splitlines()
    if "resolving packages" in text and any(marker in text for marker in DOWNLOAD_MARKERS):
        detail = next(line for line in lines if any(marker in line for marker in DOWNLOAD_MARKERS))
        return issue("PACKAGE_DOWNLOAD", "依赖包下载失败，请检查网络。", details=detail.strip()[:400])
    errors = list(dict.fromkeys(line.strip() for line in lines if ": error CS" in line))
    if errors:
        return issue("SCRIPT_COMPILE", "工程有编译错误。", count=len(errors), details=errors[:10])
    if reason := next((line for line in lines if line.startswith("Error building Player: ")), None):
        return issue("BUILD_PLAYER", "Unity 没有构建出 Player：" + reason[len("Error building Player: "):].strip()[:600])
    return None
