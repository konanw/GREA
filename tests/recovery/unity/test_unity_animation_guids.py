from pathlib import Path
import shutil

import pytest

from grea.recovery.unity.unity_animation_guids import animation_origins, stabilize_animation_guids
from grea.recovery.unity.unity_handoff import reference_gaps


BUNDLE_SHA = 'a' * 64
CONTROLLER = 'Assets/Motion/Base.controller'
CLIP = 'Assets/Motion/Idle.anim'


def evidence():
    def container_entry(path, path_id):
        return [path.lower(), {'asset': {'$type': 'UnityPPtr', 'fileId': '0', 'pathId': path_id}}]

    return {
        'files': [{'id': '0', 'name': 'CAB-synthetic'}],
        'objects': [
            dict(file='0', pathId='1', type='AssetBundle', status='parsed',
                 data={'m_Container': [container_entry(CONTROLLER, '2'), container_entry(CLIP, '3')]}),
            dict(file='0', pathId='2', type='AnimatorController', classId=91, status='parsed', name='Base'),
            dict(file='0', pathId='3', type='AnimationClip', classId=74, status='parsed', name='Idle'),
        ],
    }


def write_candidate(project, guid, clip_guid, *, ref_id=9100000, ref_type=2, controller_id=9100000):
    def asset(relative, header, local, identity):
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'%YAML 1.1\n--- {header} &{local}\nObject:\n  m_Name: {path.stem}\n')
        path.with_suffix(path.suffix + '.meta').write_text(
            f'guid: {identity}\nNativeFormatImporter:\n  mainObjectFileID: {local}\n')

    asset(CONTROLLER, '!u!91', controller_id, guid)
    asset(CLIP, '!u!74', 7400000, clip_guid)
    override = project / 'Assets/Motion/Variant.overrideController'
    override.write_text(
        '%YAML 1.1\n--- !u!221 &22100000\nAnimatorOverrideController:\n'
        f'  m_Controller: {{fileID: {ref_id}, guid: {guid}, type: {ref_type}}}\n'
        f'  m_Clips:\n  - m_OriginalClip: {{fileID: 7400000,guid: {clip_guid},type: 2}}\n'
        '    m_OverrideClip: {fileID: 0}\n')
    return override


def test_independent_exports_share_original_main_object_identities(tmp_path):
    receipts = []
    origins = list(animation_origins(evidence(), BUNDLE_SHA))
    exports = []
    for index in range(2):
        candidate = tmp_path / str(index)
        override = write_candidate(candidate, str(index + 1) * 32, str(index + 3) * 32)
        exports.append((candidate, override))
    combined = tmp_path / 'combined'
    combined_override = combined / 'Assets/Motion/Variant.overrideController'
    combined_override.parent.mkdir(parents=True)

    def copy_selected():
        for relative in (CONTROLLER, CLIP):
            for suffix in ('', '.meta'):
                target = relative + suffix
                shutil.copyfile(exports[0][0] / target, combined / target)
        shutil.copyfile(exports[1][1], combined_override)

    copy_selected()
    assert sum(row['references'] for row in reference_gaps(combined)) == 2
    for candidate, override in exports:
        report = stabilize_animation_guids(candidate, origins)
        receipts.append(report)
        assert report['rejected'] == []
        assert report['referencesRewritten'] == 1
        for row in report['assets']:
            assert f"fileID: {row['localId']}, guid: {row['guid']}, type: 2" in override.read_text()
            assert f"guid: {row['guid']}" in (candidate / (row['path'] + '.meta')).read_text()
        assert 'm_OverrideClip: {fileID: 0}' in override.read_text()
        assert reference_gaps(candidate) == []
        assert stabilize_animation_guids(candidate, origins)['referencesRewritten'] == 0
    assert [r['guid'] for r in receipts[0]['assets']] == [r['guid'] for r in receipts[1]['assets']]
    assert len({r['guid'] for r in receipts[0]['assets']}) == 2
    copy_selected()
    assert reference_gaps(combined) == []


@pytest.mark.parametrize('local, kind', [(22100000, 2), (9100000, 3)])
def test_unverified_subobject_or_storage_type_keeps_provider_identity(tmp_path, local, kind):
    old = '1' * 32
    override = write_candidate(tmp_path, old, '3' * 32, ref_id=local, ref_type=kind)
    report = stabilize_animation_guids(tmp_path, animation_origins(evidence(), BUNDLE_SHA))
    assert f'fileID: {local}, guid: {old}, type: {kind}' in override.read_text()
    assert report['rejected'] == [
        dict(path=CONTROLLER.lower(), reason='unverified-external-local-id-or-type')
    ]


def test_rejects_conflicting_container_and_different_main_object_id(tmp_path):
    write_candidate(tmp_path, '1' * 32, '2' * 32, controller_id=22100000)
    origins = list(animation_origins(evidence(), BUNDLE_SHA))
    conflict = next(row for row in animation_origins(evidence(), 'b' * 64) if row[0] == CLIP.lower())
    report = stabilize_animation_guids(tmp_path, [*origins, conflict])
    assert report['assets'] == []
    assert report['rejected'] == [
        dict(path=CONTROLLER.lower(), reason='provider-main-object-unverified'),
        dict(path=CLIP.lower(), reason='ambiguous-container-or-provider-path'),
    ]


def test_container_lookup_does_not_borrow_external_wrong_type_or_same_stem(tmp_path):
    source = evidence()
    controller, clip = source['objects'][0]['data']['m_Container']
    controller[1]['asset']['fileId'] = '1'
    source['objects'][2]['classId'] = 91
    assert list(animation_origins(source, BUNDLE_SHA)) == []
    override = write_candidate(tmp_path, '1' * 32, '2' * 32)
    control = tmp_path / CONTROLLER
    control.rename(control.with_name('Base_copy.controller'))
    assert [row['path'] for row in
            stabilize_animation_guids(tmp_path, animation_origins(evidence(), BUNDLE_SHA))['assets']] == [CLIP]
    gaps = reference_gaps(tmp_path)
    assert not gaps  # The provider meta still exists.
    Path(str(control) + '.meta').unlink()
    assert reference_gaps(tmp_path)[0]['paths'] == [
        dict(path=override.relative_to(tmp_path).as_posix(), references=1)
    ]
