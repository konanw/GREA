import hashlib
import json
from pathlib import Path

import pytest

from grea.recovery.sources.compiled import ParseError
from grea.recovery.unity.unity_aggregate_readback import read_pair


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pretty(value):
    return json.dumps(value, indent=4).encode()


@pytest.fixture
def native_pair(tmp_path):
    root = tmp_path.resolve()
    readback = root/'Analysis/Readback'
    directory = readback/'Prefabs'
    directory.mkdir(parents=True)
    plan_pin = 'f'*64
    specs, rows = [], []
    for i in (1, 2):
        guid = str(i)*32
        path = f'{i}.prefab'
        meta = f'guid: {guid}\n'.encode()
        (root/path).write_bytes(b'prefab')
        (root/(path+'.meta')).write_bytes(meta)
        row = dict(path=path, guid=guid, sourceId=guid, importPlanSha256=plan_pin, sourceManifestSha256='a'*64,
                   prefabSha256=sha(b'prefab'), prefabMetaSha256=sha(meta))
        (directory/(guid+'.json')).write_bytes(pretty(row))
        specs.append(dict(sourceId=guid, path=path))
        rows.append(row)
    doc = dict(launchScene=dict(path='Assets/Game/Scenes/Source/game.unity', sourceId='source-scene'),
               importPlanSha256=plan_pin, sourceManifestSha256='a'*64, sourcePrefabs=rows,
               components=[dict(label='quote ", escaped\n', children=[1, 2]), dict(label='end')])
    paths = [readback/(n+'-readback.json') for n in ('editor', 'source-prefabs')]
    for p in paths:
        p.write_bytes(pretty(doc))
    def verify(pins=None):
        return read_pair(root, dict(sourceManifestSha256='a'*64,sourcePrefabs=specs), plan_pin,
                         *(pins or [sha(p.read_bytes()) for p in paths]))
    return paths, doc, verify


def test_native_pair_matches_standalone_receipts(native_pair):
    _, doc, verify = native_pair
    data, proof = verify()
    assert data == doc and proof['prefabCount'] == 2


def test_unpinned_readback_above_inline_limit_routes_to_independent_receipts(tmp_path, monkeypatch):
    from grea.recovery.targets import unity
    from grea.recovery.unity import unity_aggregate_readback
    from grea.recovery.pipeline import export_plan
    root=tmp_path.resolve()
    aggregate=root/'Analysis/Readback/editor-readback.json'
    aggregate.parent.mkdir(parents=True)
    with aggregate.open('wb') as stream:
        stream.truncate(128*1024**2+1)
    manifest=dict(targetProfile='unity',projectLayout={})
    plan=dict(sourcePrefabs=[{'sourceId':'fixture'}])
    monkeypatch.setattr(unity,'stage_manifest',lambda _:manifest)
    monkeypatch.setattr(unity.standard,'locate',lambda *args:'plan')
    monkeypatch.setattr(export_plan,'read_import_instruction',lambda *args:(plan,'a'*64))
    monkeypatch.setattr(unity_aggregate_readback,'verify_prefab_files',lambda project,output,instruction,pin,profile,**kwargs:(project,instruction,pin))
    assert unity.verify(root,root.parent/'unused','editor')==(root,plan,'a'*64)


def test_independent_prefab_check_requires_completed_hashes_and_exact_nodes(native_pair,tmp_path):
    from grea.recovery.unity.unity_aggregate_readback import verify_prefab_files
    paths,doc,_=native_pair
    root=tmp_path.resolve();directory=paths[0].parent
    (root/'manifest.json').write_bytes(pretty({'targetProfile':'unity'}))
    (directory/'native-progress.json').write_bytes(pretty(dict(phase='complete',status='completed_partial',planSha256='f'*64)))
    specs=[]
    for row in doc['sourcePrefabs']:
        source=row['sourceId']+'#0'
        row.update(savedReloaded=True,missingScripts=0,referencesVerified=True,nodeCount=1,nodes=[dict(sourceId=source)])
        specs.append(dict(path=row['path'],sourceId=row['sourceId'],nodeCount=1,nodes=[source]))
        (directory/'Prefabs'/(row['guid']+'.json')).write_bytes(pretty(row))
    plan=dict(sourceManifestSha256='a'*64,sourcePrefabs=specs)
    paths[0].write_bytes(pretty(dict(doc,diagnostics=[])))
    output=root.parent/(root.name+'-checked')
    result=verify_prefab_files(root,output,plan,'f'*64,'unity')
    assert result['verifiedPrefabSet']['nodes']==2 and result['aggregateValidation']=='not_run'
    # Every Prefab passed on its own: the size of the combined readback is a note, not a failed check.
    assert result['status']=='candidate' and result['editorValidation']=='pass' and result['businessValidation']=='not_run'
    assert [row['code'] for row in result['diagnostics']]==['NATIVE_AGGREGATE_READBACK_LIMIT'] and result['blockingDiagnostics']==[]
    saved=json.loads((output/'verification.json').read_bytes())
    assert saved['blockingDiagnostics']==[] and saved['editorDiagnostics']==0
    bad=directory/'Prefabs'/(row['guid']+'.json')
    row['nodes'][0]['sourceId']='different-saved-node'
    bad.write_bytes(pretty(row))
    with pytest.raises(ParseError,match='hierarchy or scripts'):
        verify_prefab_files(root,root.parent/(root.name+'-invalid'),plan,'f'*64,'unity')


@pytest.mark.parametrize('damage', ['pin','truncated','order','content','source','scene','extra','meta'])
def test_native_pair_refuses_mismatches(native_pair, damage):
    paths, doc, verify = native_pair
    pins = [sha(p.read_bytes()) for p in paths] if damage == 'pin' else None
    if damage in ('truncated','pin'):
        paths[0].write_bytes(paths[0].read_bytes()[:-1])
    elif damage == 'source':
        paths[1].write_bytes(pretty(dict(doc, components=[])))
    elif damage == 'scene':
        paths[1].write_bytes(pretty(dict(doc, launchScene={'path':'different.unity'})))
    elif damage == 'extra':
        (paths[0].parent/'Prefabs/extra.json').write_bytes(b'{}')
    elif damage == 'meta':
        f=paths[0].parents[2]/'1.prefab.meta'
        f.write_bytes(f.read_bytes()+b'changed')
    else:
        if damage == 'order':
            doc['sourcePrefabs'].reverse()
        else:
            doc['sourcePrefabs'][0]['referencesVerified'] = True
        for p in paths:
            p.write_bytes(pretty(doc))
    with pytest.raises(ParseError,match='NATIVE_AGGREGATE_INVALID'):
        verify(pins)


def test_compressed_report_preserves_every_row_and_status(tmp_path):
    import gzip
    from grea.recovery.unity.unity_aggregate_readback import write_verified_report
    issue = dict(code='UNRESOLVED',sourceId='a',message='detail')
    result = dict(diagnostics=[issue,issue],blockingDiagnostics=[issue,issue],componentCoverage={'rows':[1,2]})
    assert write_verified_report(tmp_path,result,[issue])['status']=='partial'
    manifest=json.loads((tmp_path/'manifest.json').read_bytes())
    packed=(tmp_path/manifest['fullVerificationReport']['path']).read_bytes()
    assert sha(packed)==manifest['fullVerificationReport']['sha256']
    assert json.loads(gzip.decompress(packed))==result
    assert manifest['diagnosticCount']==manifest['blockingCodes']['UNRESOLVED']==2


def test_independent_prefab_check_reads_the_editors_own_findings(native_pair,tmp_path):
    """The Editor records missing sprites or fonts in the combined readback; they still fail the check."""
    from grea.recovery.unity.unity_aggregate_readback import verify_prefab_files
    paths,doc,_=native_pair
    root=tmp_path.resolve();directory=paths[0].parent
    (root/'manifest.json').write_bytes(pretty({'targetProfile':'unity'}))
    (directory/'native-progress.json').write_bytes(pretty(dict(phase='complete',status='completed_partial',planSha256='f'*64)))
    specs=[]
    for row in doc['sourcePrefabs']:
        source=row['sourceId']+'#0'
        row.update(savedReloaded=True,missingScripts=0,referencesVerified=True,nodeCount=1,nodes=[dict(sourceId=source)])
        specs.append(dict(path=row['path'],sourceId=row['sourceId'],nodeCount=1,nodes=[source]))
        (directory/'Prefabs'/(row['guid']+'.json')).write_bytes(pretty(row))
    plan=dict(sourceManifestSha256='a'*64,sourcePrefabs=specs)
    def checked(name,findings):
        paths[0].write_bytes(pretty(dict(doc,diagnostics=findings)))
        return verify_prefab_files(root,root.parent/(root.name+'-'+name),plan,'f'*64,'unity')
    gaps=checked('gaps',['SOURCE_GAPS: 4'])
    assert gaps['status']=='partial' and [row['code'] for row in gaps['blockingDiagnostics']]==['SOURCE_GAPS']
    assert gaps['editorDiagnostics']==1
    missing=checked('missing',['SOURCE_GAPS: 4','SPRITE_MISSING: '+specs[0]['nodes'][0]])
    assert sorted(row['code'] for row in missing['blockingDiagnostics'])==['SOURCE_GAPS','SPRITE_MISSING']
    assert missing['editorValidation']=='partial'
    paths[0].write_bytes(pretty(doc))  # No diagnostics field: the Editor's findings are unknown.
    unknown=verify_prefab_files(root,root.parent/(root.name+'-unknown'),plan,'f'*64,'unity')
    assert [row['code'] for row in unknown['blockingDiagnostics']]==['NATIVE_DIAGNOSTICS_INVALID']
