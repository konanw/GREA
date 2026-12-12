"""GUID equality and object-local identity are separate adoption evidence."""
import json
import shutil

import pytest

from grea.recovery.io import read, sha, write_json
from grea.recovery.pipeline.package import convert_package
from grea.recovery.sources.compiled import ParseError
from grea.recovery.unity.unity_prefab_identity_compare import compare, compare_rows, transform_identity
from recovery.fixtures import fixture


def test_compares_shared_node_local_ids_without_treating_missing_data_as_equal():
    before = {'a': {'path': 'Assets/A.prefab', 'guid': 'a' * 32, 'root': 'r',
                    'nodes': {'r': 10, 'c': 20, 'unknown': None}},
              'old': {'path': 'Assets/Old.prefab', 'guid': 'c' * 32, 'root': 'o', 'nodes': {'o': 1}}}
    after = {'a': {'path': 'Assets/A.prefab', 'guid': 'b' * 32, 'root': 'r',
                   'nodes': {'r': 11, 'c': 20, 'unknown': None, 'new': 40}},
             'new': {'path': 'Assets/New.prefab', 'guid': 'd' * 32, 'root': 'n', 'nodes': {'n': 2}}}
    result = compare_rows(before, after)
    assert result['counts'] == {'commonPrefabs': 1, 'beforeOnly': 1, 'afterOnly': 1,
                                'changedGuids': 1, 'sameGuids': 0,
                                'comparableRoots': 1, 'changedRootLocalIds': 1, 'unavailableRoots': 0,
                                'sharedNodes': 3, 'comparableNodeLocalIds': 2,
                                'changedNodeLocalIds': 1, 'unavailableNodeLocalIds': 1}
    assert result['prefabs'][0]['rootLocalIdChanged'] is True


def test_transform_identity_requires_one_persistent_native_transform():
    row = {'physicalComponents': [{'nativeType': 'UnityEngine.RectTransform', 'persistent': True, 'localFileId': 42}]}
    assert transform_identity(row) == 42
    assert transform_identity({'physicalComponents': []}) is None
    assert transform_identity({'physicalComponents': [row['physicalComponents'][0], row['physicalComponents'][0]]}) is None
    assert transform_identity({'physicalComponents': [{'nativeType': 'UnityEngine.Transform', 'persistent': False, 'localFileId': 2}]}) is None


def test_saved_comparison_rechecks_prefab_bytes_and_refuses_tampered_meta(tmp_path):
    config = fixture(tmp_path / 'source')
    convert_package(config.parent, 'unity6', tmp_path / 'conversion', offline=True)
    before = tmp_path / 'conversion/UnityProject'
    after = tmp_path / 'after'
    shutil.copytree(before, after)
    manifest_sha = sha(read(before / 'manifest.json'))
    plan_path = before / 'Assets/Game/Editor/Conversion/import-plan.json'
    plan_sha = sha(read(plan_path))
    plan = json.loads(read(plan_path))
    spec, = plan['sourcePrefabs']
    for project, guid, offset in ((before, '1' * 32, 10), (after, '2' * 32, 20)):
        prefab = project / spec['path']
        prefab.parent.mkdir(parents=True, exist_ok=True)
        prefab.write_bytes(b'saved-prefab-' + guid.encode())
        meta = project / (spec['path'] + '.meta')
        meta.write_bytes(('guid: ' + guid + '\n').encode())
        nodes = [dict(sourceId=source_id, physicalComponents=[dict(nativeType='UnityEngine.RectTransform',
                      persistent=True, localFileId=offset + index)]) for index, source_id in enumerate(spec['nodes'])]
        row = dict(sourceId=spec['sourceId'], path=spec['path'], guid=guid, importPlanSha256=plan_sha,
                   sourceManifestSha256=plan['sourceManifestSha256'], prefabSha256=sha(read(prefab)),
                   prefabMetaSha256=sha(read(meta)), savedReloaded=True, missingScripts=0,
                   nodeCount=len(nodes), nodes=nodes)
        write_json(project / 'Analysis/Readback/Prefabs' / (guid + '.json'), row)
        write_json(project / 'Analysis/Readback/native-progress.json',
                   dict(status='completed_partial', phase='complete', planSha256=plan_sha))
    result = compare(before, manifest_sha, after, manifest_sha, tmp_path / 'report')
    assert result['counts']['commonPrefabs'] == 1
    assert result['counts']['changedGuids'] == result['counts']['changedRootLocalIds'] == 1
    assert result['adoption'] == 'not_run'
    (after / (spec['path'] + '.meta')).write_bytes(b'guid: ' + b'3' * 32 + b'\n')
    with pytest.raises(ParseError, match='NATIVE_AGGREGATE_INVALID'):
        compare(before, manifest_sha, after, manifest_sha, tmp_path / 'tampered')
    assert not (tmp_path / 'tampered').exists()
