from grea.features.source.recovery import _sprite_frames


def test_sprite_frames_are_counted_wherever_they_are_listed():
    assert _sprite_frames(dict(counts=dict(spriteFrames=4))) == 4
    assert _sprite_frames(dict(spriteFrames=[1, 2])) == 2
    assert _sprite_frames(dict(assets=[dict(kind="cc.SpriteFrame"), dict(kind="cc.Prefab"), "Coin.png"])) == 1
