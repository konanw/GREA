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


def test_a_document_of_no_stage_is_answered_with_those_that_are(tmp_path):
    import pytest

    from grea.recovery.io import stage_bytes

    (tmp_path / "manifest.json").write_text('{"files": [{"path": "source-manifest.json", "bytes": 2}]}')
    with pytest.raises(Exception, match="source-manifest.json"):
        stage_bytes(tmp_path / "manifest.json")
