import struct
import zlib

from grea.recovery.unity import unity_merged_curves as mc
from grea.recovery.unity.unity_material_curves import property_bindings

NODE, CLASS = zlib.crc32(b"beam"), 199
NAMES = property_bindings([dict(m_Name="_MaskTex", m_Type=4, m_DefTexture=dict(m_TexDim=2)),
                           dict(m_Name="_Power", m_Type=3, m_DefTexture=dict(m_TexDim=1))])
ID = {name: key for key, name in NAMES.items()}


def words(*frames):
    raw = b"".join(struct.pack("<fi", time, len(keys)) + b"".join(struct.pack("<i4f", i, *c) for i, c in keys) for time, keys in frames)
    return list(struct.unpack(f"<{len(raw) // 4}I", raw))


def key(time, value, out=0.0, into=0.0):
    return (f"      - serializedVersion: 3\n        time: {time}\n        value: {value}\n        inSlope: {into}\n"
            f"        outSlope: {out}\n        tangentMode: 1\n        weightedMode: 0\n"
            "        inWeight: 0.33333334\n        outWeight: 0.33333334\n")


def block(attribute, path, *keys):
    return ("  - serializedVersion: 2\n    curve:\n      serializedVersion: 2\n      m_Curve:\n" + "".join(keys)
            + "      m_PreInfinity: 2\n      m_PostInfinity: 2\n      m_RotationOrder: 4\n"
            f"    attribute: {attribute}\n    path: {path}\n    classID: {CLASS}\n    script: {{fileID: 0}}\n    flags: 0\n")


def clip(*blocks):
    return ("AnimationClip:\n  m_Name: beam_show\n  m_FloatCurves:\n" + "".join(blocks)
            + "  m_PPtrCurves: []\n  m_AnimationClipSettings:\n    m_StopTime: 0.5\n")


MERGED = f"material.path_0x{NODE:X}_abcDEFg"
X, Y = ID["material._MaskTex_ST.x"], ID["material._MaskTex_ST.y"]


def test_streamed_segments_become_keys_with_both_slopes():
    # value = 2t^3 + t^2 + 3t + 1 from 0, constant from t = 1
    keys = mc.streamed(words((float("-inf"), [(0, (0, 0, 0, 1))]), (0.0, [(0, (2, 1, 3, 1))]), (1.0, [(0, (0, 0, 0, 7))]),
                             (float("inf"), [(0, (0, 0, 0, 7))])))[0]
    assert keys == [(0.0, 1.0, 3.0, 0.0), (1.0, 7.0, 0.0, 11.0)]


def test_bindings_index_streamed_dense_and_constant_curves_in_order():
    def binding(attribute, custom=mc.MATERIAL, cls=CLASS):
        return dict(path=NODE, attribute=attribute, typeID=cls, customType=custom)
    data = dict(m_ClipBindingConstant=dict(genericBindings=[binding(X), binding(1, 0, 4), binding(Y)]),
                m_MuscleClip=dict(m_StopTime=0.5, m_Clip=dict(data=dict(
                    m_StreamedClip=dict(curveCount=1, data=words((0.0, [(0, (0, 0, 0, 5))]))),
                    m_DenseClip=dict(m_CurveCount=3, m_SampleRate=2.0, m_BeginTime=0.0, m_SampleArray=[0, 0, 0, 1, 2, 3]),
                    m_ConstantClip=dict(data=[9.0])))))
    assert mc.material_curves(data) == [(NODE, X, CLASS, [(0.0, 5.0, 0.0, 0.0)]),
                                        (NODE, Y, CLASS, [(0.0, 9.0, 0.0, 0.0), (0.5, 9.0, 0.0, 0.0)])]


def test_merged_curve_is_split_into_named_properties_on_every_node_name():
    text = clip(block(MERGED, "Beam", key(0, 1), key(0, 5), key(0.5, 2)), block(MERGED, "Glow/Beam", key(0, 1), key(0, 5), key(0.5, 2)))
    source = [(NODE, X, CLASS, [(0.0, 1.0, float("-inf"), 0.0), (0.5, 2.0, 0.0, 0.0)]), (NODE, Y, CLASS, [(0.0, 5.0, 0.0, 0.0)])]
    new, restored, unknown = mc.rebuild(text, source, NAMES)
    assert (restored, unknown) == (4, set()) and MERGED not in new
    assert new.count("attribute: material._MaskTex_ST.x\n    path: Beam\n") == 1
    assert new.count("attribute: material._MaskTex_ST.y\n    path: Glow/Beam\n") == 1
    assert "value: 1\n        inSlope: 0\n        outSlope: -Infinity\n" in new and new.endswith(text[text.index("  m_PPtrCurves"):])


def test_property_already_named_is_kept_and_undeclared_property_is_reported():
    named = block("material._MaskTex_ST.x", "beam", key(0, 1))
    text = clip(named, block(MERGED, f"path_0x{NODE:X}_abcDEFg", key(0, 5), key(0, 6)))
    source = [(NODE, X, CLASS, [(0.0, 1.0, 0.0, 0.0)]), (NODE, Y, CLASS, [(0.0, 5.0, 0.0, 0.0)]), (NODE, 77, CLASS, [(0.0, 6.0, 0.0, 0.0)])]
    new, restored, unknown = mc.rebuild(text, source, NAMES)
    assert (restored, unknown) == (1, {77}) and named in new and new.count("attribute: material.") == 2


def test_source_with_other_key_count_is_rejected():
    text = clip(block(MERGED, "Beam", key(0, 1), key(0, 5)))
    assert mc.rebuild(text, [(NODE, X, CLASS, [(0.0, 1.0, 0.0, 0.0)])], NAMES) is None
