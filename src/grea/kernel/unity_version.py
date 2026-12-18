"""The one Unity toolchain GREA targets: Editor, uGUI and URP versions, and the names derived from them.

Python code reads these constants instead of spelling a version. Files that GREA copies into Unity projects byte for
byte (C# helpers, package manifests, reference notes) cannot import Python; they repeat the value, and
``tests/architecture/test_unity_version_literals.py`` lists each of them and checks that it still matches.

Recovery checkpoint signature files (``tests/architecture/recovery-signature-files.json``) also repeat the value:
changing one of them invalidates saved recovery stages, so they change together in one release.

Saved plans, manifests and projects record the version they were made with. Readers compare that record with
``UNITY_EDITOR`` and stop on a mismatch; nothing upgrades an existing project silently.
"""
import re
from pathlib import Path

UNITY_EDITOR = "6000.7.1f1"
"""Exact Editor build that GREA installs, opens projects with and verifies against."""

UNITY_LINE = UNITY_EDITOR.rsplit(".", 1)[0]
"""Release line (``6000.7``): the minimum declared by GREA's own Unity packages."""

UGUI_VERSION = "2.7.0"
"""``com.unity.ugui`` (with TextMesh Pro) built into ``UNITY_EDITOR``."""

URP_VERSION = "17.7.0"
"""``com.unity.render-pipelines.universal`` built into ``UNITY_EDITOR``."""

INPUT_SYSTEM_VERSION = "6.7.0"
"""``com.unity.inputsystem`` built into ``UNITY_EDITOR``. Unity 6000.7 resolves any other requested version to this one
without a message, so manifests name it as it is."""

UNITY_PROFILE = f"unity-{UNITY_EDITOR}-ugui"
"""``targetProfile`` of generated Unity candidates and plans."""

PROJECT_VERSION_TEXT = f"m_EditorVersion: {UNITY_EDITOR}\n"
"""Contents GREA writes to ``ProjectSettings/ProjectVersion.txt``."""

PROJECT_VERSION_ERROR = "UNITY_PROJECT_VERSION"
"""Code of the failure for a project saved with another Unity version."""

LAST_GREA_FOR = {"6000.6.2f1": "2.2.x"}
"""Unity Editor GREA used to target -> the last GREA release line that supports it."""

_VERSION = re.compile(r"^m_EditorVersion: *(\S+)", re.M)
_PARTS = re.compile(r"(\d+)\.(\d+)\.(\d+)([a-z]*)(\d*)")


def project_editor(project):
    """The Editor version recorded in ``ProjectSettings/ProjectVersion.txt``, or None when there is no record."""
    marker = Path(project) / "ProjectSettings/ProjectVersion.txt"
    if not marker.is_file():
        return None
    found = _VERSION.search(marker.read_text(encoding="utf-8", errors="replace"))
    return found[1] if found else ""


def _order(version):
    parts = _PARTS.match(version or "")
    return (int(parts[1]), int(parts[2]), int(parts[3])) if parts else None


def version_message(found):
    """Why GREA stops on a project saved with ``found``, and the two ways on."""
    if not found:
        return (f"ProjectSettings/ProjectVersion.txt 没有写 Unity 版本。这一版 GREA 只支持 Unity {UNITY_EDITOR}，"
                "不会猜测版本或改写工程。")
    head = f"工程用 Unity {found} 保存，这一版 GREA 只支持 Unity {UNITY_EDITOR}，不会自动升级工程。"
    older, target = _order(found), _order(UNITY_EDITOR)
    if older and target and older > target:
        return head + f"Unity 不能把工程降回旧版本，请用支持 Unity {found} 的 GREA 版本处理它。"
    release = LAST_GREA_FOR.get(found)
    keep = f"用 GREA {release} 继续处理这个工程" if release else f"用支持 Unity {found} 的 GREA 版本继续处理这个工程"
    return (head + f"可以{keep}；或者先复制工程，在副本里用 Unity {UNITY_EDITOR} 打开并确认升级，再把副本交给 GREA。"
            f"升级后的工程不能再用 Unity {found} 打开。")


def require_project(project, fail=None):
    """Stop before Unity opens ``project`` when it was saved with another Editor.

    Unity upgrades a project it opens in batch mode without asking, so every launch checks first. A folder without
    ``ProjectVersion.txt`` is a new project that Unity creates with ``UNITY_EDITOR``, which is not an upgrade.
    """
    found = project_editor(project)
    if found is None or found == UNITY_EDITOR:
        return found
    if fail is None:
        from grea.kernel.errors import fail
    fail(PROJECT_VERSION_ERROR, str(Path(project) / "ProjectSettings/ProjectVersion.txt"), version_message(found))
