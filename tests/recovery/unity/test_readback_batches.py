"""A large readback is judged owner by owner, with the result a whole reading gives."""
import gzip
import json

import pytest

from grea.recovery.prefab.prefab_component_coverage import assess
from grea.recovery.sources.compiled import ParseError
from grea.recovery.unity.unity_readback_batches import Readback, batches
from grea.recovery.unity.unity_verification_contract import coverage_readback

SPECIAL = 'ui:p1#1/instance/aB+"x\\/,\n/ui:p2#1'


def project():
    """Two Prefabs, one scene, and a node that no saved owner holds."""
    nodes = [dict(sourceId=name, parent=None, active=True, opacity=255) for name in ('ui:p1#1', SPECIAL, 'ui:p2#1', 'ui:s#1', 'ui:lost#1')]
    components = [dict(sourceId=row['sourceId'] + '/c', node=row['sourceId'], type='cc.Label', enabled=True, convertible=False) for row in nodes]
    plan = dict(nodes=nodes, components=components, sourceManifestSha256='a' * 64, prefabInstances=[dict(owner='ui:p1', root=SPECIAL, template='ui:p2')],
                sourcePrefabs=[dict(sourceId='ui:p1', path='1.prefab', nodes=['ui:p1#1', SPECIAL]), dict(sourceId='ui:p2', path='2.prefab', nodes=['ui:p2#1'])],
                sourceScenes=[dict(sourceId='ui:s', path='s.unity', nodes=['ui:s#1'])],
                sourceDiagnostics=[dict(code='GAP', sourceId='ui:p2#1/c'), dict(code='GAP', sourceId='ui:asset')])
    row = lambda c: dict(sourceId=c['sourceId'], node=c['node'], type=c['type'], status='unsupported', sourceEnabled=True)
    owner = lambda spec: dict(importPlanSha256='f' * 64, sourceId=spec['sourceId'], path=spec['path'], guid=spec['sourceId'][3:] * 4,
                              nodes=[dict(sourceId=name) for name in spec['nodes']], components=[row(c) for c in components if c['node'] in spec['nodes']])
    readback = dict(
        status='partial', sceneComponentContract='grea-recovery-unity-saved-scene-components/1', sceneComponentPhase='saved-scene-reopened',
        sourcePrefabs=[owner(spec) for spec in plan['sourcePrefabs']], sourceScenes=[owner(spec) for spec in plan['sourceScenes']],
        nodes=[dict(sourceId=node['sourceId'], size=[1, 2]) for node in nodes], nativeInitialNodes=[dict(sourceId=node['sourceId']) for node in nodes],
        components=[row(c) for c in components[:-1]], sceneComponents=[row(c) for c in components], labels=[], viewReferences=[dict(sourceId=components[0]['sourceId'], bound=True)],
        staticPresentationValidation=dict(status='partial', components=[dict(sourceId=c['sourceId'], verified=False) for c in components]),
        diagnostics=['SOURCE_GAPS: 2', *('COMPONENT_NOT_IMPORTED: ' + c['sourceId'] + ' cc.Label' for c in components if ' ' not in c['sourceId'] and '\n' not in c['sourceId'])])
    return plan, readback


@pytest.fixture
def saved(tmp_path):
    plan, readback = project()
    path = tmp_path / 'editor-readback.json'

    def write(value=readback):
        path.write_bytes(json.dumps(value, indent=4).encode())
        return path
    return plan, readback, write


def test_every_row_is_in_exactly_one_batch(saved):
    plan, readback, write = saved
    with Readback(write()) as source:
        assert source.light['status'] == 'partial' and source.light['nodes'] == []
        assert source.header('sourcePrefabs', 'ui:p2', ('guid', 'path')) == dict(guid='p2' * 4, path='2.prefab')
        parts = list(batches(plan, source))
    for key in ('nodes', 'components', 'sourcePrefabs', 'sourceScenes', 'prefabInstances', 'sourceDiagnostics'):
        assert [row for part, _ in parts for row in part[key]] == plan[key], key
    for key in ('nodes', 'nativeInitialNodes', 'components', 'sceneComponents', 'viewReferences', 'sourcePrefabs', 'sourceScenes'):
        assert [row for _, part in parts for row in part[key]] == readback[key], key
    assert sorted(note for _, part in parts for note in part['diagnostics']) == sorted(readback['diagnostics'])
    # The node without an owner is a part of its own, so its components are still judged.
    lost = next(part for part, _ in parts if part['nodes'] and not part['sourcePrefabs'] and not part['sourceScenes'])
    assert [row['sourceId'] for row in lost['nodes']] == ['ui:lost#1']


def test_the_parts_together_give_the_findings_of_the_whole(saved):
    plan, readback, write = saved
    codes = lambda p, r: sorted((row['code'], row.get('sourceId')) for row in assess(dict(p, diagnostics=[]), coverage_readback(r), 'unity')['diagnostics'])
    with Readback(write()) as source:
        split = sorted(found for part, saved_part in batches(plan, source) if part['nodes'] for found in codes(part, saved_part))
    whole = codes(plan, readback)
    assert ('COMPONENT_SOURCE_OWNER_UNRESOLVED', 'ui:lost#1/c') in whole
    # A count-only echo and a gap of an asset belong to the project and not to one of its parts.
    project_wide = {('SOURCE_GAPS', None), ('GAP', 'ui:asset')}
    assert split == [row for row in whole if row not in project_wide]


def test_small_owners_share_a_batch_and_a_large_one_has_its_own(saved, monkeypatch):
    from grea.recovery.unity import unity_readback_batches
    plan, _, write = saved
    sizes = lambda: [len(part['sourcePrefabs']) + len(part['sourceScenes']) for part, _ in batches(plan, source) if part['sourcePrefabs'] or part['sourceScenes']]
    with Readback(write()) as source:
        assert sizes() == [3]
        monkeypatch.setattr(unity_readback_batches, 'ROWS_IN_AN_OWNER', 1)
        assert sizes() == [1, 1, 1]


@pytest.mark.parametrize('damage', ['truncated', 'nameless', 'unknown', 'shared', 'empty'])
def test_a_damaged_readback_is_refused(saved, damage):
    plan, readback, write = saved
    if damage == 'nameless':
        readback['nodes'][1].pop('sourceId')
    elif damage == 'unknown':
        readback['somethingElse'] = 1
    elif damage == 'shared':
        plan['sourceScenes'][0]['nodes'].append('ui:p1#1')
    path = write()
    if damage in ('truncated', 'empty'):
        path.write_bytes(path.read_bytes()[:-3] if damage == 'truncated' else b'')
    with pytest.raises(ParseError, match='NATIVE_AGGREGATE_INVALID'):
        with Readback(path) as source:
            list(batches(plan, source))


def test_the_report_lists_findings_and_keeps_every_component_in_a_compressed_file(tmp_path, saved):
    from grea.recovery.editor import native_outcome
    from grea.recovery.unity.unity_batched_report import write_batched_report
    plan, _, write = saved
    plan = dict(plan, sourcePrefabs=[])
    root, out = tmp_path / 'project', tmp_path / 'Verification'
    root.mkdir(), out.mkdir()
    (root / 'manifest.json').write_text('{}')
    name = plan['components'][0]['sourceId']
    covered = [dict(sourceId=c['sourceId'], sourceType=c['type'], disposition='unsupported') for c in plan['components']]
    parts = [([dict(code='COMPONENT_NOT_IMPORTED', sourceId=name, message='x'), dict(code='GAP', origins=['source'], message='y')],
              dict(components=covered[:2]), {}), ([], dict(components=covered[2:]), {})]
    with Readback(write()) as source:
        result = write_batched_report(out, root, dict(targetProfile='unity'), plan, 'f' * 64, [], source, parts, 'partial')
    assert result['status'] == 'partial' and result['sourceGaps'] == {'GAP': 1} and result['batches'] == 2
    failed, _ = native_outcome.findings(out, root, result['verifiedPrefabSet'])
    assert [row['code'] for row in failed] == ['COMPONENT_NOT_IMPORTED']
    assert [row['sourceId'] for row in native_outcome.components(out)] == [c['sourceId'] for c in plan['components']]
    with gzip.open(out / 'components.jsonl.gz') as stream:
        assert len(stream.read().splitlines()) == len(plan['components'])
    with Readback(write()) as source, pytest.raises(ValueError, match='every planned component'):
        second = tmp_path / 'second'
        second.mkdir()
        write_batched_report(second, root, dict(targetProfile='unity'), plan, 'f' * 64, [], source, parts[:1], 'partial')
