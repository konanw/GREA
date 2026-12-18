import json

import pytest

from grea.recovery.sources.compiled import ParseError
from grea.recovery.unity.unity_field_defaults import CLASS_IDS, FIELDS, fill, fill_candidate, plan, rules, version_key

OLD = '2021.3.30f1'
TRAIL = '''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!96 &9600000
TrailRenderer:
  serializedVersion: 4
  m_SmallMeshCulling: 0
  m_ForceMeshLod: 0
  m_Materials:
  - {fileID: 0}
  m_Time: 0
  m_Parameters:
    serializedVersion: 3
    widthMultiplier: 0
    colorGradient:
      serializedVersion: 3
      m_ColorSpace: 0
      m_NumColorKeys: 2
    textureScale: {x: 0, y: 0}
  m_ApplyActiveColorSpace: 0
--- !u!114 &11400000
MonoBehaviour:
  m_Parameters:
    textureScale: {x: 0, y: 0}
'''


def filled(text, version=OLD):
    raw, counts = fill(text.encode(), rules([version]))
    return raw.decode(), counts


def test_missing_trail_scale_becomes_one_and_everything_else_is_untouched():
    text, counts = filled(TRAIL)
    trail, behaviour = text.split('--- !u!114')
    assert 'textureScale: {x: 1, y: 1}' in trail
    assert 'm_ColorSpace: -1' in trail
    # The upgrade keeps old trails in their original colour space, so this 0 is correct.
    assert 'm_ApplyActiveColorSpace: 0' in trail
    assert 'm_Time: 0' in trail and 'widthMultiplier: 0' in trail
    assert 'textureScale: {x: 0, y: 0}' in behaviour
    assert counts['TrailRenderer.m_Parameters.textureScale'] == 1
    restored = trail.replace('{x: 1, y: 1}', '{x: 0, y: 0}').replace('m_ColorSpace: -1', 'm_ColorSpace: 0')
    restored = restored.replace('m_SmallMeshCulling: 1', 'm_SmallMeshCulling: 0').replace('m_ForceMeshLod: -1', 'm_ForceMeshLod: 0')
    assert restored + '--- !u!114' + behaviour == TRAIL


def test_explicit_zero_from_a_source_that_has_the_field_is_kept():
    text, counts = filled(TRAIL, '2022.3.62f1')
    assert 'textureScale: {x: 0, y: 0}' in text.split('--- !u!114')[0]
    assert 'm_ColorSpace: 0' in text
    # Later fields are still missing from that source.
    assert counts == {'TrailRenderer.m_SmallMeshCulling': 1, 'TrailRenderer.m_ForceMeshLod': 1}
    assert filled(TRAIL, '6000.7.1f1') == (TRAIL, {})


def test_nonzero_values_survive_and_the_fill_is_idempotent():
    tuned = TRAIL.replace('textureScale: {x: 0, y: 0}', 'textureScale: {x: 0.5, y: 2}', 1)
    assert 'textureScale: {x: 0.5, y: 2}' in filled(tuned)[0]
    once, _ = filled(TRAIL)
    assert filled(once) == (once, {})


def test_crlf_and_list_items_keep_their_bytes():
    text = TRAIL.replace('\n', '\r\n')
    assert filled(text)[0] == filled(TRAIL)[0].replace('\n', '\r\n')
    listed = '''%YAML 1.1
--- !u!96 &1
TrailRenderer:
  m_Items:
  - m_Parameters:
      textureScale: {x: 0, y: 0}
  - textureScale: {x: 0, y: 0}
'''
    assert filled(listed) == (listed, {})


def test_collider_layers_contact_everything_again():
    text, counts = filled('''%YAML 1.1
--- !u!61 &1
BoxCollider2D:
  m_IncludeLayers:
    serializedVersion: 2
    m_Bits: 0
  m_CallbackLayers:
    serializedVersion: 2
    m_Bits: 0
''')
    assert counts == {'BoxCollider2D.m_CallbackLayers.m_Bits': 1}
    assert text.count('m_Bits: 0') == 1 and text.endswith('m_Bits: 4294967295\n')


@pytest.mark.parametrize('version', [None, '', '0.0.0', '0.0.0f0', '2021.3'])
def test_unknown_source_version_changes_nothing(tmp_path, version):
    asset = tmp_path / 'Assets/Trail.prefab'
    asset.parent.mkdir()
    asset.write_text(TRAIL)
    result = fill_candidate(tmp_path, [OLD, version])
    assert result['status'] == 'skipped_unknown_source_version' and result['files'] == []
    assert asset.read_text() == TRAIL


def test_mixed_sources_use_the_newest_version():
    assert not any('textureScale' in path for paths in rules([OLD, '2022.3.1f1']).values() for path in paths)
    assert version_key('2021.3.30f1c1') == version_key('2021.3.30f1') < version_key('2022.1.0a7') < version_key('2022.1.0b1')


def test_table_is_well_formed():
    names = [name + '.' + path for classes, path, _, _ in FIELDS for name in classes]
    assert len(names) == len(set(names))
    assert {name for classes, *_ in FIELDS for name in classes} == set(CLASS_IDS)
    for _, _, introduced, value in FIELDS:
        assert version_key(introduced)
        assert value not in ('0', '{x: 0, y: 0}')
    inertia = rules([OLD])[CLASS_IDS['Rigidbody']]['m_InertiaRotation']
    assert inertia[1:] == (b'{x: 0, y: 0, z: 0, w: 0}', b'{x: 0, y: 0, z: 0, w: 1}')


def test_candidate_fill_records_both_hashes_and_skips_binary(tmp_path):
    folder = tmp_path / 'Assets'
    folder.mkdir()
    (folder / 'Trail.prefab').write_text(TRAIL)
    (folder / 'Binary.asset').write_bytes(b'\x00\xc5--- !u!96 &1\n')
    result = fill_candidate(tmp_path, [OLD])
    assert result['status'] == 'applied'
    assert [row['path'] for row in result['files']] == ['Assets/Trail.prefab']
    assert result['files'][0]['providerSha256'] != result['files'][0]['sha256']
    assert '{x: 1, y: 1}' in (folder / 'Trail.prefab').read_text()


def test_plan_writes_an_overlay_and_never_the_project(tmp_path):
    project = tmp_path / 'project'
    for name in ('Effects', 'Other'):
        (project / 'Assets' / name).mkdir(parents=True)
        (project / 'Assets' / name / 'Trail.prefab').write_text(TRAIL)
    field = 'TrailRenderer.m_Parameters.textureScale'
    result = plan(project, [OLD], tmp_path / 'out', folders=['Assets/Effects'], fields=[field])
    assert (result['files'], result['fields'], result['projectWritten']) == (1, {field: 1}, False)
    assert (project / 'Assets/Effects/Trail.prefab').read_text() == TRAIL
    overlay = (tmp_path / 'out/Overlay/Assets/Effects/Trail.prefab').read_text()
    assert overlay == TRAIL.replace('{x: 0, y: 0}', '{x: 1, y: 1}', 1)
    assert json.loads((tmp_path / 'out/plan.json').read_text())['files'][0]['fields'] == {field: 1}


@pytest.mark.parametrize('options', [
    dict(source_versions=['2021.3']),
    dict(source_versions=[OLD], fields=['TrailRenderer.m_Time']),
    dict(source_versions=['2022.3.62f1'], fields=['TrailRenderer.m_Parameters.textureScale']),
    dict(source_versions=[OLD], folders=['Assets/Missing']),
    dict(source_versions=[OLD], folders=['Assets', 'Assets/Effects']),
])
def test_plan_rejects_unusable_requests(tmp_path, options):
    (tmp_path / 'project/Assets/Effects').mkdir(parents=True)
    versions = options.pop('source_versions')
    with pytest.raises(ParseError):
        plan(tmp_path / 'project', versions, tmp_path / 'out', **options)
    assert not (tmp_path / 'out').exists()
