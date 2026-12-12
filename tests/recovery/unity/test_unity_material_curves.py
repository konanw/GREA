import zlib

import pytest

from grea.recovery.unity.unity_material_curves import property_bindings, restore


def clip(text_id, binding_id, *, custom_type=22, curve_class=23, pointer=0):
    return (f'    attribute: material.path_0x{text_id:X}_Fixture\n'
            '    path: group/renderer\n'
            f'    classID: {curve_class}\n'
            '  m_ClipBindingConstant:\n'
            '    genericBindings:\n'
            '    - serializedVersion: 2\n'
            f'      path: {zlib.crc32(b"group/renderer")}\n'
            f'      attribute: {binding_id}\n'
            '      script: {fileID: 0}\n'
            '      typeID: 23\n'
            f'      customType: {custom_type}\n'
            f'      isPPtrCurve: {pointer}\n'
            '      isIntCurve: 0\n').encode()


@pytest.mark.parametrize(('name', 'kind', 'encoded_name', 'lane', 'expected'), [
    ('_Tint', 0, '_Tint', 7, 'material._Tint.a'),
    ('_Axis', 1, '_Axis', 1, 'material._Axis.y'),
    ('_Map', 4, '_Map_ST', 2, 'material._Map_ST.z'),
    ('_Strength', 3, '_Strength', 8, 'material._Strength'),
])
def test_renderer_curve_decodes_source_type(name, kind, encoded_name, lane, expected):
    bindings = property_bindings([dict(m_Name=name, m_Type=kind, m_DefTexture={'m_TexDim': 2})])
    attribute = (zlib.crc32(encoded_name.encode()) & 0x0FFFFFFF) | (lane << 28)
    raw = clip(attribute, attribute)
    fixed, [edit] = restore(raw, bindings)
    assert edit['property'] == expected
    assert fixed == raw.replace(f'material.path_0x{attribute:X}_Fixture'.encode(), expected.encode())


def test_rejects_wrong_channels_unverified_curves_and_hash_collisions(monkeypatch):
    prop = dict(m_Name='_Tint', m_Type=0)
    bindings = property_bindings([prop])
    attribute = (zlib.crc32(b'_Tint') & 0x0FFFFFFF) | 0x40000000
    wrong_lane = (attribute & 0x0FFFFFFF) | 0x80000000
    for raw in (clip(wrong_lane, wrong_lane), clip(attribute, 0), clip(attribute, attribute, custom_type=28),
                clip(attribute, attribute, curve_class=199), clip(attribute, attribute, pointer=1)):
        assert restore(raw, bindings) == (raw, [])
    monkeypatch.setattr(zlib, 'crc32', lambda _: 0)
    assert property_bindings([prop, dict(prop, m_Name='_SecondTint')]) == {}


def test_projection_requires_the_exact_source_renderer_tuple():
    names = property_bindings([dict(m_Name='_Tint', m_Type=0)])
    attribute = next(key for key, value in names.items() if value == 'material._Tint.a')
    raw = clip(attribute, attribute)
    path = zlib.crc32(b'group/renderer')
    for allowed in (set(), {(path, attribute, 199)}, {(0, attribute, 23)}):
        assert restore(raw, names, source_bindings=allowed) == (raw, [])

    fixed, edits = restore(raw, names, source_bindings={(path, attribute, 23)})
    assert [(edit['pathHash'], edit['attribute'], edit['classId']) for edit in edits] == [(path, attribute, 23)]
    assert fixed == raw.replace(f'material.path_0x{attribute:X}_Fixture'.encode(), b'material._Tint.a')
