from grea.recovery.unity import unity_clip_paths as ap


def tree(spec):
    """spec = (name, [children])"""
    return ap.Tree(spec, lambda n: n[0], lambda n: n[1])


SOURCE = ("LevelUpUI", [("newLayer", [("Image (1)", []), ("Image_gy", [("m_textLevel2", [])])]), ("m_btnOk", [])])
TARGET = ("LevelUpWindow", [("NewLayer", [("ImageOne", []), ("ImageGy", [("TextLevelTwo", [])])]), ("BtnOk", [])])
PREFAB = """%YAML 1.1
--- !u!1 &1
GameObject:
  m_Name: Root
--- !u!224 &2
RectTransform:
  m_GameObject: {fileID: 1}
  m_Children:
  - {fileID: 4}
  m_Father: {fileID: 0}
--- !u!95 &5
Animator:
  m_GameObject: {fileID: 1}
  m_Controller: {fileID: 9100000, guid: 0123456789abcdef0123456789abcdef, type: 2}
--- !u!1 &3
GameObject:
  m_Name: "\\u5934\\u76D4"
--- !u!224 &4
RectTransform:
  m_GameObject: {fileID: 3}
  m_Children: []
  m_Father: {fileID: 2}
"""


def sources(*specs):
    index = {}
    for i, spec in enumerate(specs):
        t = tree(spec)
        index.setdefault(t.shape, []).append((f"bundle{i}", spec[0], t.nodes))
    return index


def clip(*paths):
    body = "".join(f"  - curve:\n      m_Curve: []\n    path: {p}\n    script: {{fileID: 0}}\n" for p in paths)
    return "AnimationClip:\n  m_FloatCurves:\n" + body + "  m_ClipBindingConstant:\n    genericBindings:\n" + "".join(
        f"    - serializedVersion: 2\n      path: {ap.path_code(p)}\n" for p in paths)


def plan(text, users, index):
    return ap.plan_clips([("a.prefab", t[0], tree(t), {"c"}) for t in users], {"c": ap.clip_codes(text) - {0}}, index)["c"]


def test_name_key_ignores_code_style_renames():
    assert ap.name_key("Image (1)") == ap.name_key("ImageOne") and ap.name_key("m_btnOk") == ap.name_key("BtnOk")
    assert ap.name_key("Image_gy") != ap.name_key("Image")


def test_renamed_nodes_are_rebound_by_position_in_text_and_binding_table():
    old = "newLayer/Image_gy/m_textLevel2"
    text = clip(f"path_0x{ap.crc(old):X}_abc", "newLayer/Image (1)", "")
    mapping, left, proof = plan(text, [TARGET], sources(SOURCE))
    assert mapping == {ap.crc(old): ["NewLayer/ImageGy/TextLevelTwo"], ap.crc("newLayer/Image (1)"): ["NewLayer/ImageOne"]}
    assert not left and proof[0]["sourceRoot"] == "LevelUpUI"
    new = ap.rewrite(text, mapping)
    assert "    path: NewLayer/ImageGy/TextLevelTwo\n" in new and "path_0x" not in new
    assert f"      path: {ap.crc('NewLayer/ImageOne')}\n" in new and "      path: 0\n" in new
    assert ap.clip_codes(new) - {0} <= tree(TARGET).codes().keys()
    crlf = text.replace("\n", "\r\n")
    assert ap.rewrite(crlf, mapping) == new.replace("\n", "\r\n")


def test_placeholder_is_named_even_when_no_node_was_renamed():
    code = ap.crc("newLayer/Image (1)")
    text = clip(f"path_0x{code:X}_abc", "newLayer")
    users = [("a.prefab", "LevelUpUI", tree(SOURCE), {"c"})]
    mapping, left, _ = ap.plan_clips(users, {"c": ap.clip_codes(text)}, {}, {"c": ap.unnamed_codes(text)})["c"]
    assert mapping == {code: ["newLayer/Image (1)"]} and not left
    assert "    path: newLayer/Image (1)\n" in ap.rewrite(text, mapping) and "path_0x" not in ap.rewrite(text, mapping)


def test_placeholder_is_dropped_when_a_renamed_user_already_has_its_curve():
    """An earlier repair wrote the curve of the renamed user and left the placeholder for the other one."""
    code = ap.crc("newLayer/Image (1)")
    text = clip(f"path_0x{code:X}_abc", "NewLayer/ImageOne")
    users = [("a.prefab", "LevelUpUI", tree(SOURCE), {"c"}), ("b.prefab", "LevelUpWindow", tree(TARGET), {"c"})]
    mapping, _, _ = ap.plan_clips(users, {"c": ap.clip_codes(text)}, sources(SOURCE), {"c": ap.unnamed_codes(text)})["c"]
    assert mapping[code] == ["newLayer/Image (1)"]
    new = ap.rewrite(text, {code: mapping[code]})
    assert "path_0x" not in new and new.count("  - curve:\n") == 2


def test_unproven_paths_are_reported_and_left_unchanged():
    old = ap.crc("newLayer")
    other_shape = ("LevelUpUI", [("newLayer", [])])
    assert plan(clip("newLayer"), [TARGET], sources(other_shape))[:2] == ({}, {old: "no-source-hierarchy"})
    unrelated = ("X", [("newLayer", [("a", []), ("b", [("c", [])])]), ("d", [])])
    assert plan(clip("newLayer"), [TARGET], sources(unrelated))[:2] == ({}, {old: "no-source-hierarchy"})
    gone = ap.crc("gone")
    assert plan(clip("gone"), [TARGET], sources(SOURCE))[:2] == ({}, {gone: "absent-in-source"})


def test_users_with_different_names_each_get_a_curve():
    second = ("LevelUpWindow", [("OtherLayer", [("ImageOne", []), ("ImageGy", [("TextLevelTwo", [])])]), ("BtnOk", [])])
    text, old = clip("newLayer", ""), ap.crc("newLayer")
    mapping, left, _ = plan(text, [TARGET, second], sources(SOURCE))
    assert mapping == {old: ["NewLayer", "OtherLayer"]} and not left
    new = ap.rewrite(text, mapping)
    assert new.count("  - curve:\n") == 3 and new.count("    - serializedVersion: 2\n") == 3
    assert ap.clip_codes(new) == {0, ap.crc("NewLayer"), ap.crc("OtherLayer")}
    # A user that kept the source names keeps its curve, and a second run changes nothing.
    mapping, _, _ = plan(text, [TARGET, SOURCE], sources(SOURCE))
    again = ap.rewrite(text, mapping)
    assert mapping == {old: [None, "NewLayer"]} and ap.clip_codes(again) == {0, old, ap.crc("NewLayer")}
    assert plan(again, [TARGET, SOURCE], sources(SOURCE))[:2] == ({}, {})


def test_a_name_that_reaches_another_node_in_any_user_blocks_the_rewrite():
    swapped = ("LevelUpWindow", [("BtnOk", [("ImageOne", []), ("ImageGy", [("TextLevelTwo", [])])]), ("NewLayer", [])])
    assert plan(clip("newLayer"), [TARGET, swapped], sources(SOURCE))[:2] == ({}, {ap.crc("newLayer"): "reaches-another-node"})


def test_prefab_hierarchy_and_quoted_names():
    (root, found, guids), = ap.hierarchies(PREFAB)
    assert root == "Root" and guids == {"0123456789abcdef0123456789abcdef"}
    assert found.codes() == {0: (), ap.crc("头盔"): (0,)}
    assert ap.scalar(ap.quoted("头盔")) == "头盔" and ap.quoted("Image (1)") == "Image (1)"
