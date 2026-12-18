"""The one Unity toolchain GREA targets: Editor, uGUI and URP versions, and the names derived from them.

Python code reads these constants instead of spelling a version. Files that GREA copies into Unity projects byte for
byte (C# helpers, package manifests, reference notes) cannot import Python; they repeat the value, and
``tests/architecture/test_unity_version_literals.py`` lists each of them and checks that it still matches.

Recovery checkpoint signature files (``tests/architecture/recovery-signature-files.json``) also repeat the value:
changing one of them invalidates saved recovery stages, so they change together in one release.

Saved plans, manifests and projects record the version they were made with. Readers compare that record with
``UNITY_EDITOR`` and stop on a mismatch; nothing upgrades an existing project silently.
"""

UNITY_EDITOR = "6000.6.2f1"
"""Exact Editor build that GREA installs, opens projects with and verifies against."""

UNITY_LINE = UNITY_EDITOR.rsplit(".", 1)[0]
"""Release line (``6000.6``): the minimum declared by GREA's own Unity packages."""

UGUI_VERSION = "2.6.0"
"""``com.unity.ugui`` (with TextMesh Pro) built into ``UNITY_EDITOR``."""

URP_VERSION = "17.6.0"
"""``com.unity.render-pipelines.universal`` built into ``UNITY_EDITOR``."""

UNITY_PROFILE = f"unity-{UNITY_EDITOR}-ugui"
"""``targetProfile`` of generated Unity candidates and plans."""

PROJECT_VERSION_TEXT = f"m_EditorVersion: {UNITY_EDITOR}\n"
"""Contents GREA writes to ``ProjectSettings/ProjectVersion.txt``."""
