from grea.features.source.recovery import _sprite_frames


def test_sprite_frames_are_counted_wherever_they_are_listed():
    assert _sprite_frames(dict(counts=dict(spriteFrames=4))) == 4
    assert _sprite_frames(dict(spriteFrames=[1, 2])) == 2
    assert _sprite_frames(dict(assets=[dict(kind="cc.SpriteFrame"), dict(kind="cc.Prefab"), "Coin.png"])) == 1


def test_the_words_of_the_exporter_are_passed_on(tmp_path):
    from grea.features.source.unity_minigame import _provider_error

    assert _provider_error(tmp_path / "export.json") is None
    (tmp_path / "export.json").write_text('{"error": {"message": "Provider startup exceeded budget"}}')
    assert "Provider startup exceeded budget" in _provider_error(tmp_path / "export.json")
    (tmp_path / "export.json").write_text('{"error": null}')
    assert _provider_error(tmp_path / "export.json") is None


def test_the_file_list_is_answered_with_the_name_of_the_manifest(tmp_path):
    from argparse import Namespace

    import pytest

    from grea.features.source.recovery import _normalize

    for name in ("manifest.json", "source-manifest.json"):
        (tmp_path / name).write_text("{}")
    with pytest.raises(Exception, match="pass source-manifest.json"):
        _normalize(Namespace(manifest=tmp_path / "manifest.json", out=tmp_path / "out"), usage_parser=None)
