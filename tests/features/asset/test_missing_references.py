from types import SimpleNamespace

from grea.recovery.unity.unity_missing_references import PLACEHOLDER, container, missing_fields, plan, project_assets, resource_path, source_names

LOST = f"{{fileID: 0, guid: {PLACEHOLDER}, type: 2}}"
PREFAB = f"""%YAML 1.1
--- !u!1 &10
GameObject:
  m_Name: wall
--- !u!114 &20
MonoBehaviour:
  m_GameObject: {{fileID: 10}}
  Idle:
  - {{fileID: 21300000, guid: {'a' * 32}, type: 2}}
  - {LOST}
  Run: []
  m_Sprite: {LOST}
  m_State:
    m_Picture: {LOST}
"""


def test_missing_fields_name_the_object_the_field_and_the_list_entry():
    rows = missing_fields(PREFAB)
    assert [row[2:] for row in rows] == [("wall", "Idle", 1), ("wall", "m_Sprite", None), ("wall", None, None)]
    assert all(PREFAB[start:end] == LOST for start, end, *_ in rows)


def test_a_reference_is_rebound_only_to_one_agreed_target_and_one_project_asset():
    rows = missing_fields(PREFAB)
    source = {("wall", "Idle"): {1: {("CAB-a", 7)}}, ("wall", "m_Sprite"): {None: {("CAB-a", 8)}}}
    targets = {("CAB-a", 7): ("Sprite", "wall-idle_01"), ("CAB-a", 8): ("Sprite", "other")}
    assets = {("Sprite", "wall-idle_01"): [("21300000", "b" * 32, "Assets/wall.asset")]}
    result = plan(rows, [source], targets, assets)
    assert [row[2] for row in result] == [f"{{fileID: 21300000, guid: {'b' * 32}, type: 2}}", None, None]
    assert [row[3].get("unresolved") for row in result] == [None, "no-project-asset", "nested-field"]
    disagreeing = {("wall", "Idle"): {1: {("CAB-a", 8)}}}
    assert plan(rows, [source, disagreeing], targets, assets)[0][3]["unresolved"] == "ambiguous-source"
    assert plan(rows, [source], {}, {})[0][3]["unresolved"] == "target-bundle-absent"
    assert plan(rows, [], {}, {})[0][3]["unresolved"] == "no-source-bundle"
    twice = {("Sprite", "wall-idle_01"): assets["Sprite", "wall-idle_01"] * 2}
    assert plan(rows, [source], targets, twice)[0][3]["unresolved"] == "several-project-assets"


def test_two_copies_of_a_source_may_hold_the_target_in_different_archives():
    copies = [{("wall", "Idle"): {1: {("CAB-a", 7)}}}, {("wall", "Idle"): {1: {("CAB-b", 9)}}}]
    name = ("Sprite", "wall-idle_01")
    result = plan(missing_fields(PREFAB), copies, {("CAB-a", 7): name, ("CAB-b", 9): name}, {name: [("1", "c" * 32, "x")]})
    assert result[0][2] == f"{{fileID: 1, guid: {'c' * 32}, type: 2}}"


def test_project_assets_are_found_by_class_and_serialized_name(tmp_path):
    asset = tmp_path / "Assets/Renamed.asset"
    asset.parent.mkdir()
    asset.write_text("%YAML 1.1\n--- !u!213 &21300000\nSprite:\n  m_Name: wall-idle_01\n  m_Rect:\n")
    (tmp_path / "Assets/Renamed.asset.meta").write_text(f"guid: {'d' * 32}\n")
    assert project_assets(tmp_path, {("Sprite", "wall-idle_01")}) == {
        ("Sprite", "wall-idle_01"): [("21300000", "d" * 32, "Assets/Renamed.asset")]}
    assert not project_assets(tmp_path, {("Material", "wall-idle_01")})


def test_a_texture_is_matched_by_its_path_below_resources(tmp_path):
    texture = tmp_path / "Assets/Art/Resources/Backgrounds/Hall.png"
    for path in (texture, tmp_path / "Assets/Art/Resources/Other/Hall.png"):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"png")
        path.with_name("Hall.png.meta").write_text(f"guid: {'e' * 32}\n")
    target = "Texture2D", resource_path("assets/resources/backgrounds/hall.png")
    assets = project_assets(tmp_path, {target})
    assert assets == {target: [("2800000", "e" * 32, "Assets/Art/Resources/Backgrounds/Hall.png")]}
    source = {("wall", "m_Sprite"): {None: {("CAB-a", 8)}}}
    assert plan(missing_fields(PREFAB), [source], {("CAB-a", 8): target}, assets)[1][2] == (
        f"{{fileID: 2800000, guid: {'e' * 32}, type: 3}}")


def test_a_renamed_asset_is_also_looked_up_by_its_source_name():
    assert source_names("HallWindow.prefab", [("Window", "UI")]) == ["hallwindow.prefab", "hallui.prefab"]
    assert source_names("Hall.prefab", [("Window", "UI")]) == ["hall.prefab"]


def test_bundle_paths_come_from_the_bundle_itself():
    """The folder of a source bundle may hold thousands of files, so external targets must not be searched there."""
    class Entry:
        def __init__(self, kind, tree):
            self.type, self.assets_file, self.tree = SimpleNamespace(name=kind), SimpleNamespace(name="CAB-1"), tree

        def read_typetree(self):
            return self.tree
    listed = [("assets/a.prefab", dict(asset=dict(m_FileID=0, m_PathID=7))), ("assets/b.png", dict(asset=dict(m_FileID=2, m_PathID=8)))]
    env = SimpleNamespace(objects=[Entry("AssetBundle", dict(m_Container=listed)), Entry("GameObject", {})])
    assert container(env) == [("assets/a.prefab", "CAB-1", 7)]
