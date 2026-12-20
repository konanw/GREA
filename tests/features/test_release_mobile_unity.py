"""Build the reference project for Android and iOS with the real Unity, sign it and, on a given emulator, start it.

Set ``GREA_RUN_UNITY_PLAYER_TESTS=1`` with the supported Unity and its Android and iOS modules installed. The first run downloads
Gradle's dependencies. ``GREA_ANDROID_DEVICE`` names a running emulator for the start check; without it that step is skipped."""

import os
import shutil
import zipfile
from pathlib import Path

import pytest

from grea.development.release import android_tools, build, mobile, package, size, smoke

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") != "1", reason="native Player gate")


@pytest.fixture(scope="module")
def editor():
    from grea.features.workflow.editors import find_editor

    found = find_editor()
    assert found, "The supported Unity is not installed"
    return found


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("mobile") / "Project"
    shutil.copytree(ROOT / "tests/unity/reference-project", root)
    shutil.copytree(ROOT / "tools/unity/framework/packages/com.grea.framework", root / "Packages/com.grea.framework")
    return root


def test_an_apk_is_built_signed_measured_and_started(project, editor, tmp_path):
    result = build.build(project, tmp_path / "apk", editor, platform="android", version="1.2.0", build_number=7)
    assert result["app"]["version"] == "1.2.0" and result["app"]["buildNumber"] == "7"
    assert {row["field"] for row in result["artifact"]["normalized"]} == {"build-guid", "app-guid"}
    assert all(row["symbols"] for row in result["symbols"]["libraries"])
    signed = package.package(tmp_path / "apk", tmp_path / "signed", editor, channels=["one", "two"], test=True)
    with zipfile.ZipFile(tmp_path / "signed" / signed["packages"][1]["path"]) as archive:
        assert b'"two"' in archive.read(package.MARK)
    assert size.size(tmp_path / "apk")["verdict"] == "within"
    if device := os.environ.get("GREA_ANDROID_DEVICE"):
        checked = smoke.smoke(tmp_path / "apk", adb=android_tools.find_adb(editor), device=device, seconds=10)
        assert checked["status"] == "passed", checked["reasons"]


def test_an_aab_is_measured_with_bundletool(project, editor, tmp_path):
    build.build(project, tmp_path / "aab", editor, platform="android", package="aab")
    result = size.size(tmp_path / "aab", editor=editor)
    assert {row["budget"]: row["state"] for row in result["checks"]} == dict(main="within", package="within")
    signed = package.package(tmp_path / "aab", tmp_path / "signed", editor, test=True)
    names = mobile.entry_digests(tmp_path / "signed" / signed["packages"][0]["path"])
    assert sum(name.startswith("META-INF/") and name.endswith(".SF") for name in names) == 1


def test_an_xcode_project_is_exported(project, editor, tmp_path):
    result = build.build(project, tmp_path / "ios", editor, platform="ios", build_number=7)
    assert result["app"]["buildNumber"] == "7" and len(result["artifact"]["normalized"]) == 1
    assert [path.name for path in (tmp_path / "ios/player").iterdir()] == ["xcode"]
