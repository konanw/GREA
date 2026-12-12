from grea.recovery.code.js.source_inventory import asset_rows, code_rows
from grea.recovery.io import sha


class Candidate:
    manifest = {}
    files = {'Analysis/Mappings/authored-asset-slots.json': {}}

    def __init__(self, docs):
        self.docs = docs

    def document(self, path):
        return self.docs[path.split('/')[-1]]

    def has_file(self, path):
        return path == 'draft.cs' or path == 'image.png'


def test_independent_ast_preserves_unmapped_functions_calls_and_byte_offsets():
    raw = '/*鹅*/ (function okay(){ loader[key](); return () => 1; })();'.encode()
    start, end = raw.index(b'function'), raw.index(b'})') + 1
    span = dict(start=start, end=end)
    report = dict(functions=[dict(methodId='f', functionBytes=span, sourceBytes=span,
                                  sourceSha256=sha(raw[start:end]), targetPath='draft.cs')])
    rows = []
    code_rows(raw, sha(raw), report, Candidate({}), lambda name, row: rows.append((name, row)))
    methods = [r for n, r in rows if n == 'methods']
    calls = [r for n, r in rows if n == 'calls']
    assert [r['status'] for r in methods] == ['draft_located', 'source_method_without_draft']
    assert methods[0]['targets'][0]['path'] == 'draft.cs'
    assert [(c['direct'], c['owner']) for c in calls] == [(start, None), (None, start)]
    assert raw[slice(*calls[1]['calleeBytes'])] == b'loader[key]'


def test_source_field_inventory_keeps_unmapped_consumers_and_same_resource_in_two_slots():
    sid = 'base:scene'
    comp = sid + '#1'
    other = sid + '#2'
    ref = {'__uuid__': 'image'}
    component = {'__type__': 'cc.Sprite', '_spriteFrame': ref, 'other': [ref]}
    doc = dict(instances=[{'__type__': 'cc.Node', '_components': [{'__id__': 1}, {'__id__': 2}]},
                          component, {'__type__': 'custom', 'event': {'handler': 'play', 'component': 'custom'}}])
    source = dict(assets=[dict(sourceId=sid, kind='cc.Prefab', bundle='base', document=doc),
                          dict(sourceId='base:image', kind='redirect', redirectTarget='shared:image'),
                          dict(sourceId='shared:image', kind='cc.Texture2D')])
    docs = {'component-code-bindings.json': {'bindings': []}, 'source-map.json': {'components': [{'sourceId': comp}, {'sourceId': 'clone-a'}, {'sourceId': 'clone-b'}]},
            'resource-paths.json': {'assets': [dict(sourceId='shared:image', path='image.png')]},
            'authored-asset-slots.json': {'slots': [dict(component=comp, assetId='base:image', field=['v_spriteFrame'])]}}
    rows = []
    asset_rows(source, Candidate(docs), lambda kind, row: rows.append((kind, row)),
               origins={'clone-a': comp, 'clone-b': 'clone-a'})
    fields = [r for k, r in rows if k == 'resource-fields']
    assert [r['bindingStatus'] for r in fields] == ['field_plan_located', 'field_binding_unverified']
    derived = [r for k, r in rows if k == 'derived-components']
    assert [(r['template'], r['via']) for r in derived] == [(comp, []), (comp, ['clone-a'])]
    assert fields[1]['field'] == ('other', 0)
    assert all(r['candidatePaths'] == ['image.png'] for r in fields)
    assert any(k == 'components' and r['sourceId'] == other and r['status'] == 'component_without_plan' for k, r in rows)
    assert any(k == 'callbacks' and r['handler'] == 'play' for k, r in rows)


def test_pinned_export_reconciles_missing_draft_and_rejects_changed_inputs(tmp_path):
    import json

    import pytest

    from grea.recovery.code.js.source_inventory import audit

    root = tmp_path / 'export'
    candidate = root / 'UnityProject'
    js = b'(function(){return load(key)})();'
    snapshot = root / 'InputTree/base/game.js'
    snapshot.parent.mkdir(parents=True)
    snapshot.write_bytes(js)

    def store(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(value).encode()
        path.write_bytes(data)
        return sha(data)

    source = dict(sourceProfile='cocos-2.4.15-bundle', assets=[])
    source_sha = store(root / 'Structured/inspect/source-manifest.json', source)
    docs = {
        'Analysis/Ledger/resource-ledger.json': {'files': [dict(inputRoot='base', localPath='game.js',
            disposition='source_recovered', sha256=sha(js))]},
        'Analysis/Code/package-csharp-drafts.json': {'sources': []},
        'Analysis/Mappings/source-map.json': {'components': []},
        'Analysis/Code/component-code-bindings.json': {'bindings': []},
        'Analysis/Mappings/resource-paths.json': {'assets': []},
    }
    files = [dict(path=name, sha256=store(candidate / name, value)) for name, value in docs.items()]
    expected = store(candidate / 'manifest.json', dict(sourceManifestSha256=source_sha, files=files))
    first = audit(root, expected, tmp_path / 'one', 'test independent source counts')
    second = audit(root, expected, tmp_path / 'two', 'test repeatability')
    assert first['files'] == second['files']
    assert first['counts']['methods'] == {'source_method_without_draft': 1}
    assert first['files']['calls.jsonl']['rows'] == 2
    snapshot.write_bytes(js + b' ')
    with pytest.raises(ValueError, match='Frozen input changed'):
        audit(root, expected, tmp_path / 'invalid', 'test changed input')
    assert not (tmp_path / 'invalid').exists()


def test_flattened_class_factory_uses_source_span_and_enclosing_draft():
    raw = b'(function Factory(){})();'
    start, end = raw.index(b'function'), raw.index(b'})') + 1
    digest = sha(raw)
    path = 'analysis/module-plan.json'
    function = dict(id='f', sourceBytes=dict(start=start, end=end), sourceSha256=sha(raw[start:end]),
                    calls=[], flattened=True, role='class_factory',
                    emission=dict(status='single_definition', occurrences=[dict(path='draft.cs', marker='f')]))
    plan = dict(sourceSha256=digest, functions=[function])
    rows = []
    code_rows(raw, digest, dict(moduleRecoveryPlan=dict(path=path)), Candidate({'module-plan.json': plan}),
              lambda name, row: rows.append((name, row)))
    method, = [r for name, r in rows if name == 'methods']
    assert method['status'] == 'flattened_draft_located' and method['targets'][0]['marker'] == 'f'


def test_raw_dependency_table_detects_a_lost_repeated_uuid(tmp_path):
    import json
    from pathlib import Path

    from grea.recovery.code.js.source_dependencies import compare
    from collections import Counter

    uuid = '11111111-2222-3333-8444-555555555555'
    raw = json.dumps([1, [uuid], 0, 0, 0, 0, 0, 0, [0, 0], [0, 1], [0, 0]]).encode()
    (tmp_path / 'base').mkdir()
    (tmp_path / 'base/import.json').write_bytes(raw)
    source = dict(assets=[dict(bundle='base', sourceId='base:owner', key='owner', document={'instances': []},
                               importPath='import.json')])
    rows = []
    receipt = compare(source, {'base': Path('base')}, {'base/import.json': {'sha256': sha(raw)}}, tmp_path,
                      {'base:owner': Counter({'base:' + uuid: 1})}, lambda name, row: rows.append(row))
    assert receipt['assetsWithDifferences'] == 1
    assert receipt['declaredSlots'] == 2 and receipt['decodedSlots'] == 1
    assert rows[0]['missing'] == {'base:' + uuid: 1}
