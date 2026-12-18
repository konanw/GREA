import json

from grea.kernel import unity_modules as modules


def project(root, manifest, lock=None):
    (root / "Packages").mkdir(parents=True)
    (root / "Assets").mkdir()
    (root / "Packages/manifest.json").write_text(json.dumps({"dependencies": manifest}))
    if lock is not None:
        (root / "Packages/packages-lock.json").write_text(json.dumps({"dependencies": lock}))
    return root


def test_scripts_and_saved_components_are_found(tmp_path):
    root = project(tmp_path, {"com.unity.ugui": "2.6.0"})
    (root / "Assets/Hit.cs").write_text("class Hit { UnityEngine.Rigidbody2D body; }")
    (root / "Assets/Room.prefab").write_text("%YAML 1.1\n--- !u!82 &1\nAudioSource:\n--- !u!65 &2\nBoxCollider:\n")
    assert modules.used(root) == {modules.PHYSICS_2D: "Assets/Hit.cs", modules.AUDIO: "Assets/Room.prefab",
                                  modules.PHYSICS: "Assets/Room.prefab"}


def test_modules_that_only_ugui_brought_in_are_undeclared(tmp_path):
    lock = {"com.unity.ugui": {}, modules.PHYSICS_2D: {}, "com.unity.modules.ui": {}}
    root = project(tmp_path, {"com.unity.ugui": "2.6.0", modules.AUDIO: "1.0.0"}, lock)
    (root / "Assets/Hit.cs").write_text("class Hit { UnityEngine.BoxCollider2D box; UnityEngine.AudioSource a; }")
    assert modules.PHYSICS_2D in modules.resolved(root)
    assert modules.undeclared(root) == {modules.PHYSICS_2D: "Assets/Hit.cs"}
    assert modules.declare(root, modules.undeclared(root)) == [modules.PHYSICS_2D]
    assert modules.undeclared(root) == {} and modules.declare(root, [modules.PHYSICS_2D]) == []
    assert list(json.loads((root / "Packages/manifest.json").read_text())["dependencies"]) == sorted(
        ["com.unity.ugui", modules.AUDIO, modules.PHYSICS_2D])


def test_a_project_without_these_modules_needs_nothing(tmp_path):
    root = project(tmp_path, {"com.unity.ugui": "2.7.0"})
    (root / "Assets/Shop.cs").write_text("class Shop { UnityEngine.UI.Image image; }")
    (root / "Assets/Shop.prefab").write_text("%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n--- !u!224 &2\nRectTransform:\n")
    assert modules.used(root) == {} and modules.undeclared(root) == {}


def test_class_ids_agree_with_the_field_default_table():
    from grea.recovery.unity.unity_field_defaults import CLASS_IDS
    for ids in modules.CLASS_IDS.values():
        for name, number in ids.items():
            assert CLASS_IDS.get(name, number) == number, name


def test_an_embedded_package_may_declare_the_module(tmp_path):
    root = project(tmp_path, {"com.unity.ugui": "2.7.0"})
    (root / "Packages/com.example").mkdir()
    (root / "Packages/com.example/package.json").write_text(json.dumps({"dependencies": {modules.AUDIO: "1.0.0"}}))
    (root / "Packages/com.example/Voice.cs").write_text("class Voice { UnityEngine.AudioSource source; }")
    assert modules.used(root) == {modules.AUDIO: "Packages/com.example/Voice.cs"} and modules.undeclared(root) == {}
