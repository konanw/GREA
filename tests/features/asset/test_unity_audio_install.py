import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from grea.features.asset import install_audio


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(tmp_path, rows=None):
    source = tmp_path / "prepared"
    project = tmp_path / "Game"
    (project / "Assets/Game/Data/Resources/media/music").mkdir(parents=True)
    (project / "ProjectSettings").mkdir()
    records = []
    for identity, name, address, payload in rows or [("cab:1", "BGM_Main", "assets/resources/media/music/bgm_main.ogg", b"RIFFmain"),
                                                     ("cab:2", "ui_click", "assets/resources/media/ui/ui_click.ogg", b"RIFFclick")]:
        relative = "Assets/Audio/" + identity.replace(":", "_") + ".wav"
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        records.append(dict(identity=identity, name=name, address=address, target=relative,
                            sha256=digest(target), sourceLoadType=0, preloadAudioData=True, loadInBackground=False))
    plan = tmp_path / "audio-plan.json"
    plan.write_text(json.dumps(dict(schemaVersion=1, records=records)))

    def args(name="out"):
        return SimpleNamespace(plan=str(plan), expected_plan=digest(plan), source=str(source), project=str(project),
                               resources_root="Assets/Game/Data/Resources", output=str(tmp_path / name))
    return project, args


def test_install_uses_the_bundle_address_folder_and_the_clip_case(tmp_path):
    project, args = fixture(tmp_path)
    result = install_audio.install(args())
    receipt = json.loads(Path(result["report"]).read_text())
    music = project / "Assets/Game/Data/Resources/media/music/BGM_Main.wav"
    assert music.read_bytes() == b"RIFFmain"
    meta = Path(str(music) + ".meta").read_text()
    assert "AudioImporter:" in meta and "loadType: 0" in meta and "preloadAudioData: 1" in meta
    assert receipt["records"][0]["resourcesKey"] == "media/music/BGM_Main"
    assert receipt["folders"] == ["Assets/Game/Data/Resources/media/ui"]
    assert "folderAsset: yes" in (project / "Assets/Game/Data/Resources/media/ui.meta").read_text()
    # A rerun writes nothing new and keeps the same GUIDs.
    again = install_audio.install(args("again"))
    assert again["written"] == 0 and again["unchanged"] == 2
    assert json.loads(Path(again["report"]).read_text())["records"][0]["guid"] == receipt["records"][0]["guid"]


def test_install_refuses_overwrites_and_key_collisions_before_writing(tmp_path):
    project, args = fixture(tmp_path)
    occupied = project / "Assets/Game/Data/Resources/media/music/BGM_Main.wav"
    occupied.write_bytes(b"other")
    with pytest.raises(ValueError, match="overwrite"):
        install_audio.install(args())
    occupied.unlink()
    (occupied.with_suffix(".ogg")).write_bytes(b"ogg")
    with pytest.raises(ValueError, match="Another audio file"):
        install_audio.install(args("second"))
    assert not (tmp_path / "second").exists()


def test_install_rejects_two_clips_with_one_resources_key(tmp_path):
    rows = [("cab:1", "Hit", "assets/resources/media/ui/hit.ogg", b"a"),
            ("cab:2", "HIT", "assets/resources/media/ui/HIT.wav", b"b")]
    _, args = fixture(tmp_path, rows)
    with pytest.raises(ValueError, match="one Resources key"):
        install_audio.install(args())


def test_install_requires_a_resources_root_and_address(tmp_path):
    _, args = fixture(tmp_path, [("cab:1", "x", "assets/other/x.ogg", b"a")])
    with pytest.raises(ValueError, match="no Resources address"):
        install_audio.install(args())
    bad = args("bad")
    bad.resources_root = "Assets/Game/Data"
    with pytest.raises(ValueError, match="resources-root"):
        install_audio.install(bad)
