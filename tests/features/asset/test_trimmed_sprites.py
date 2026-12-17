from grea.recovery.unity import unity_trimmed_sprites as ts

SPRITE = """%YAML 1.1
--- !u!213 &21300000
Sprite:
  serializedVersion: 2
  m_Name: zmzg_zjm_button_ico_zd
  m_Rect:
    serializedVersion: 2
    x: 754.0761
    y: 810.02673
    width: 87.84776
    height: 73.93034
  m_Offset: {x: 0, y: -3.9919205}
  m_Border: {x: 0, y: 0, z: 0, w: 0}
  m_PixelsToUnits: 88.57143
  m_Pivot: {x: 0.5, y: 0.4460043}
  m_RD:
    serializedVersion: 4
    texture: {fileID: 2800000, guid: 18aec970c7f2ecd49b8b2ea3718298e6, type: 3}
    textureRect:
      serializedVersion: 2
      x: 754.0761
      y: 810.02673
      width: 87.84776
      height: 73.93034
    textureRectOffset: {x: 0, y: 0}
    atlasRectOffset: {x: 736, y: 779}
    settingsRaw: 67
  m_AtlasRD:
    serializedVersion: 4
    textureRectOffset: {x: 0, y: 0}
"""

SOURCE = dict(bundle="assets_uiraw_mainpage.ab", name="zmzg_zjm_button_ico_zd",
              atlas="sactx-1-1024x2048-ASTC 5x5-UIRaw_MainPage-60374995", atlasSize=[1024, 2048],
              atlasRect=[754.0761, 810.02673, 87.84776, 73.93034], trim=[18.07612, 31.02675], rotated=False,
              rect=[124.0, 128.0], pivot=[0.5, 0.5], offset=[0.0, 0.0])
TEXTURE = "sactx_1_1024x2048_astc_5x5_ui_raw_main_page_60374995"


def test_atlas_key_matches_bundle_and_converted_names():
    assert ts.atlas_key(SOURCE["atlas"]) == ts.atlas_key(TEXTURE)


def test_number_writes_shortest_float32_text():
    assert ts.number(736.0) == "736" and ts.number(18.07612) == "18.07612" and ts.number(0.4460043) == "0.4460043"


def test_trimmed_sprite_gets_full_rect_pivot_offset_and_trim():
    new, record = ts.plan_sprite(SPRITE, TEXTURE, ts.source_index([SOURCE]))
    assert record["fullSize"] == [124.0, 128.0] and record["pivotShift"] < ts.PIVOT_TOLERANCE
    assert "    x: 736\n    y: 779\n    width: 124\n    height: 128\n" in new
    assert "  m_Pivot: {x: 0.5, y: 0.5}" in new and "  m_Offset: {x: 0, y: 0}" in new
    assert "    textureRectOffset: {x: 18.07612, y: 31.02675}" in new
    # The render region, atlas render data and the AtlasRD block stay as they were.
    assert new.count("width: 87.84776") == 1 and new.endswith("    textureRectOffset: {x: 0, y: 0}\n")


def test_unsafe_or_unmatched_sprites_are_left_alone():
    index = ts.source_index([SOURCE])
    assert ts.plan_sprite(SPRITE, "other_atlas", index) == (None, "no-atlas-source")
    moved = dict(SOURCE, pivot=[0.5, 0.6])
    assert ts.plan_sprite(SPRITE, TEXTURE, ts.source_index([moved])) == (None, "pivot-moves")
    edge = dict(SOURCE, trim=[800.0, 31.02675], pivot=[(800.0 + 0.5 * 87.84776) / 124.0, 0.5])
    assert ts.plan_sprite(SPRITE, TEXTURE, ts.source_index([edge])) == (None, "full-rect-outside-atlas")
    new, record = ts.plan_sprite(SPRITE, TEXTURE, ts.source_index([edge]), allow_beyond_atlas=True)
    assert record["beyondAtlas"] and "    x: -45.92" in new
    unpacked = SPRITE.replace("settingsRaw: 67", "settingsRaw: 64")
    assert ts.plan_sprite(unpacked, TEXTURE, ts.source_index([edge]), True) == (None, "full-rect-outside-atlas-unpacked")
    assert ts.plan_sprite(SPRITE, TEXTURE, ts.source_index([dict(SOURCE, rotated=True)])) == (None, "rotated")
    full = dict(SOURCE, rect=[87.84776, 73.93034])
    assert ts.plan_sprite(SPRITE, TEXTURE, ts.source_index([full])) == (None, "untrimmed")
    ambiguous = ts.source_index([SOURCE, dict(SOURCE, bundle="b")])
    assert not any(key[0] != "by-position" for key in ambiguous)
    assert ts.plan_sprite(SPRITE, TEXTURE, ambiguous) == (None, "no-atlas-source")


def test_shortened_texture_names_match_by_prefix_and_position():
    source = dict(SOURCE, atlas="sactx-0-1024x512-ASTC 5x5-UIRaw_ChineseOdyssey01_PrizeDraw-ce2b485f")
    short = "sactx_0_1024x512_astc_5x5_ui_raw_chinese_odyssey01_pr_f40ab7"
    new, record = ts.plan_sprite(SPRITE, short, ts.source_index([source]))
    assert record["fullSize"] == [124.0, 128.0]
    assert ts.plan_sprite(SPRITE, "sactx_0_1024x512_astc_5x5_ui_raw_other_f40ab7", ts.source_index([source])) == \
        (None, "no-atlas-source")
