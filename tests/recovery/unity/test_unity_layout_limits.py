import json

import pytest

from grea.recovery.unity import unity_layout_limits as limits
from grea.recovery.unity.unity_repair_files import Changes

VERTICAL, IMAGE = "59f8146938fff824cb5fd77236b75775", "fe87c0e1cc204ed48ad3b37840f39efc"


def component(file_id, owner, guid, extra=""):
    return (f"--- !u!114 &{file_id}\nMonoBehaviour:\n  m_GameObject: {{fileID: {owner}}}\n"
            f"  m_Script: {{fileID: 11500000, guid: {guid}, type: 3}}\n{extra}")


def project(root, version="2.6.0", second_owner=1, extra=""):
    (root / "Packages").mkdir(parents=True)
    (root / "Packages/manifest.json").write_text(json.dumps({"dependencies": {"com.unity.ugui": version}}))
    (root / "Assets").mkdir()
    (root / "Assets/Row.prefab").write_text(
        "%YAML 1.1\n" + component(10, 1, VERTICAL) + component(11, second_owner, IMAGE, extra))
    return root


def test_row_with_background_is_found_and_the_component_is_added(tmp_path):
    root = project(tmp_path / "P")
    plan = limits.keep_sizes(Changes(root, write=False))
    assert plan["objects"] == [{"path": "Assets/Row.prefab", "objects": 1}] and plan["counts"]["files"] == 1
    assert not (root / limits.DESTINATION).exists()
    limits.keep_sizes(Changes(root, write=True))
    assert "k_GetMaxWidth" in (root / limits.DESTINATION).read_text()
    again = limits.keep_sizes(Changes(root, write=True))
    assert again["records"] == [] and again["skipped"] == f"already handled by {limits.DESTINATION}"


@pytest.mark.parametrize("changed, reason", [
    (dict(version="2.0.0"), "only 2.6 cuts"),
    (dict(version="2.7.0"), "only 2.6 cuts"),
    (dict(second_owner=2), "no object combines"),
    (dict(extra="  m_MaxWidth: 200\n"), "set a maximum on purpose"),
])
def test_projects_that_do_not_need_it_are_left_alone(tmp_path, changed, reason):
    root = project(tmp_path / "P", **changed)
    receipt = limits.keep_sizes(Changes(root, write=True))
    assert reason in receipt["skipped"] and receipt["records"] == [] and not (root / limits.DESTINATION).exists()


def test_unset_maximum_is_not_taken_as_authored(tmp_path):
    root = project(tmp_path / "P", extra="  m_MaxWidth: -1\n  m_MaxHeight: -1\n")
    assert limits.examine(root)["authored"] == []


def test_resolved_package_wins_over_the_manifest(tmp_path):
    root = project(tmp_path / "P", version="1.0.0")
    cache = root / "Library/PackageCache/com.unity.ugui@abc"
    cache.mkdir(parents=True)
    (cache / "package.json").write_text('{"version": "2.6.0"}')
    assert limits.examine(root)["applies"]
