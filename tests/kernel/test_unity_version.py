from pathlib import Path

import pytest

from grea.kernel import unity_version
from grea.kernel.errors import DevelopmentError
from grea.kernel.unity_version import (PROJECT_VERSION_ERROR, UNITY_EDITOR, project_editor, require_project,
                                       version_message)


def project(tmp_path, text):
    (tmp_path / "ProjectSettings").mkdir()
    (tmp_path / "ProjectSettings/ProjectVersion.txt").write_text(text, encoding="utf-8")
    return tmp_path


def test_the_recorded_version_is_read(tmp_path):
    assert project_editor(tmp_path) is None
    assert project_editor(project(tmp_path, "m_EditorVersion: 6000.1.0f1\nm_EditorVersionWithRevision: x\n")) == "6000.1.0f1"


def test_a_missing_record_is_empty_not_none(tmp_path):
    assert project_editor(project(tmp_path, "nothing\n")) == ""
    with pytest.raises(DevelopmentError) as raised:
        require_project(tmp_path)
    assert "没有写 Unity 版本" in raised.value.message


def test_the_supported_version_and_new_folders_pass(tmp_path):
    assert require_project(tmp_path / "new") is None
    assert require_project(project(tmp_path, f"m_EditorVersion: {UNITY_EDITOR}\n")) == UNITY_EDITOR


def test_an_older_project_stops_with_both_ways_on(tmp_path, monkeypatch):
    root = project(tmp_path, "m_EditorVersion: 2022.3.62f1\n")
    with pytest.raises(DevelopmentError) as raised:
        require_project(root)
    error = raised.value
    assert error.code == PROJECT_VERSION_ERROR and error.status == "blocked"
    assert Path(error.location) == root / "ProjectSettings/ProjectVersion.txt"
    assert "不会自动升级" in error.message and "支持 Unity 2022.3.62f1 的 GREA 版本" in error.message
    assert f"在副本里用 Unity {UNITY_EDITOR} 打开" in error.message
    monkeypatch.setitem(unity_version.LAST_GREA_FOR, "2022.3.62f1", "1.0")
    assert "用 GREA 1.0 继续" in version_message("2022.3.62f1")


def test_a_newer_project_is_not_offered_an_upgrade():
    message = version_message("9999.1.0f1")
    assert "不能把工程降回旧版本" in message and "副本" not in message


def test_the_caller_chooses_the_failure_type(tmp_path):
    class Stop(Exception):
        pass

    def stop(code, location, message):
        raise Stop(code)

    with pytest.raises(Stop, match=PROJECT_VERSION_ERROR):
        require_project(project(tmp_path, "m_EditorVersion: 2021.3.30f1\n"), stop)


def test_a_unity_6000_6_project_is_sent_to_the_last_grea_that_supports_it():
    message = version_message("6000.6.2f1")
    assert "用 GREA 2.2.x 继续处理这个工程" in message and "升级后的工程不能再用 Unity 6000.6.2f1 打开" in message
