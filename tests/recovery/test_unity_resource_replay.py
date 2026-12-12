import copy
import hashlib
import json
from pathlib import Path

import pytest

from grea.recovery.unity.unity_resource_members import member_candidates
from grea.recovery.unity.unity_resource_replay import closure, host_boundaries, prepare, select_bundle
from grea.recovery.unity.unity_resource_trace import verify

HASH = 'a' * 64
OTHER = 'b' * 64


def put(path, data):
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def bundle(key, deps=(), hashes=(HASH,)):
    return dict(id=key, versionKey='7', dependencies=list(deps), carriers=[
        dict(versionKey='7', path=f'{i}.ab', origin=str(i), bytes=100, sha256=h) for i,h in enumerate(hashes)])


def test_shared_dependency_cycle_duplicate_edges_and_undeclared_leaf():
    graph = {b['id']:b for b in (bundle('a', ['b', 'c', 'b']), bundle('b', ['a', 'c']), bundle('c', ['absent']))}
    assert closure('a', graph) == ['absent', 'c', 'b', 'a']


def test_conflicting_bytes_only_selected_by_versioned_pin():
    row = bundle('a', hashes=(HASH, OTHER))
    assert select_bundle(row)[0]['status'] == 'ambiguous-carrier'
    row['selectedSha256'] = OTHER
    record, selected = select_bundle(row)
    assert record['sha256'] == OTHER and [v['path'] for v in selected] == ['1.ab']
    row['carriers'][1]['versionKey'] = '6'
    with pytest.raises(ValueError, match='version'):
        select_bundle(row)
    same, mirrors = select_bundle(bundle('a', hashes=(HASH, HASH)))
    assert same['variants'] == [HASH] and len(mirrors) == 2


def test_full_member_path_precedes_extensionless_match_and_preserves_ambiguity():
    entries = [('a/sub/file',), ('a/sub/File.asset',), ('B/sub/file.asset',), ('a/sub/file.mat',)]
    assert member_candidates(entries, {'asset':'A/sub/file'}) == [entries[0]]
    assert member_candidates(entries[1:], {'asset':'A/sub/file'}) == [entries[1], entries[3]]


def test_prepare_reports_missing_dependencies_and_order_without_provider(tmp_path):
    source = tmp_path/'original.json'
    pin = put(source, {'version':'1'})
    spec = dict(schemaVersion=1, version='1', evidence=[dict(path=source.name, sha256=pin)],
                bundles=[bundle('a', ['missing'], hashes=())],
                routes=[dict(key='menu', kind='asset', asset='content/menu', bundle='a')],
                requests=['menu', 'menu', 'unknown'])
    path = tmp_path/'plan.json'
    out = tmp_path/'out'
    result = prepare(path, put(path, spec), out, 'unused')
    catalog = json.loads(Path(result['catalog']).read_bytes())
    assert catalog['closures'] == [dict(bundle='a', order=['missing', 'a'])]
    assert {b['status'] for b in catalog['bundles']} == {'undeclared-bundle', 'missing-carrier'}
    assert catalog['requests'] == spec['requests'] and (out/'Editor/GreaResourceLinker.cs').exists()
    source.write_bytes(b'changed')
    with pytest.raises(ValueError, match='bytes changed'):
        prepare(path, put(path, spec), tmp_path/'retry', 'unused')


def test_host_sites_preserve_utf8_offsets_globals_and_dynamic_urls(tmp_path):
    js = tmp_path/'p.js'
    raw = """/* 🌏 */ host['send']({url:'https://local.invalid/r'}); host.send({url:make()});
            host.send({url:'overridden', ...options}); host.flag = true;
            function shadow({host}) { host.send('ignored'); }
            function hoist() { host.send('ignored'); var host; }
            { let host; host.send('ignored'); }""".encode()
    js.write_bytes(raw)
    entry = dict(path=js.name, sha256=hashlib.sha256(raw).hexdigest(), hostObjects=['host'], serviceCalls=['host.send'])
    sites = host_boundaries(tmp_path, [entry])[0]['sites']
    assert [s['kind'] for s in sites] == ['external-service-call']*3 + ['platform-write']
    assert [s['literalTarget'] for s in sites[:3]] == ['https://local.invalid/r', None, None]
    for site in sites:
        assert hashlib.sha256(raw[site['start']:site['end']]).hexdigest() == site['sha256']


def sample(tmp):
    catalog = tmp/'catalog.json'
    source = dict(id='b', versionKey='9', status='ready', sha256=HASH, bytes=19)
    route = dict(key='file', bundle='b', kind='asset', asset='assets/file.bytes', status='ready', name='File',
                 sourceType='TextAsset', contentSha256=OTHER)
    pin = put(catalog, dict(schemaVersion=1, version='1', bundles=[source], routes=[route],
                            requests=['file', 'file'], closures=[dict(bundle='b', order=['b'])]))
    def event(phase, i):
        return dict(runId='1'*32, catalogSha256=pin, version='1', platform='WebGLPlayer', unityVersion='6',
                    index=i, phase=phase)
    events = [event('begin',0), event('request',0), event('request',1), event('end',2)]
    for i,entry in enumerate(events[1:3]):
        entry['request'] = dict(key='file', bundle='b', asset=route['asset'], status='asset-loaded', name='File',
                                actualType='UnityEngine.TextAsset', contentSha256=OTHER,
                                reads=[dict(id='b', versionKey='9', sha256=HASH, bytes=19, status='loaded', cached=bool(i))])
    return catalog, pin, events


def trace(path, events):
    path.write_bytes(b''.join(json.dumps(e).encode()+b'\n' for e in events))
    return path


def test_two_sessions_verified_and_duplicate_trace_rejected(tmp_path):
    catalog, pin, events = sample(tmp_path)
    one = trace(tmp_path/'1', events)
    with pytest.raises(ValueError, match='identity'):
        verify(catalog, pin, [one, one], tmp_path/'bad')
    for e in events:
        e['runId'] = '2'*32
    two = trace(tmp_path/'2', events)
    r = verify(catalog, pin, [one, two], tmp_path/'ok')
    assert r['status'] == 'verified'
    assert json.loads(Path(r['report']).read_bytes())['runs'][1]['loadedBundles'] == 1


@pytest.mark.parametrize('mutation', ['short', 'order', 'body', 'cached', 'bundle-hash', 'type'])
def test_trace_rejects_incomplete_or_misattributed_read(tmp_path, mutation):
    catalog, pin, events = sample(tmp_path)
    row = events[1]['request']
    if mutation == 'short': events.pop()
    if mutation == 'order': events[1]['index'] = 1
    if mutation == 'body': row['contentSha256'] = HASH
    if mutation == 'cached': row['reads'][0]['cached'] = True
    if mutation == 'bundle-hash': row['reads'][0]['sha256'] = OTHER
    if mutation == 'type': row['actualType'] = 'UnityEngine.GameObject'
    with pytest.raises(ValueError):
        verify(catalog, pin, [trace(tmp_path/'t', events)], tmp_path/'out')


def test_bad_bytes_remain_a_failure_and_later_request_retries(tmp_path):
    catalog, pin, events = sample(tmp_path)
    first = events[1]['request']
    first.update(status='carrier-integrity', failedBundle='b')
    first['reads'][0].update(status='carrier-integrity', sha256=OTHER)
    events[2]['request']['reads'][0]['cached'] = False
    r = verify(catalog, pin, [trace(tmp_path/'t', events)], tmp_path/'out')
    assert r['status'] == 'partial'
    assert r['firstFailure'] == dict(index=0, key='file', status='carrier-integrity', bundle='b')
    invalid = copy.deepcopy(events)
    invalid[1]['request']['reads'][0]['sha256'] = HASH
    with pytest.raises(ValueError, match='different observed bytes'):
        verify(catalog, pin, [trace(tmp_path/'bad', invalid)], tmp_path/'bad-out')


def test_external_members_use_only_declared_dependency_carriers():
    from types import SimpleNamespace
    from grea.recovery.unity.unity_resource_members import pointer_owner, UnresolvedPointer
    source = SimpleNamespace(externals=[SimpleNamespace(path='archive:/group/CAB-sibling')])
    target = SimpleNamespace(name='CAB-sibling')
    files = {'cab-sibling': {HASH, OTHER}}
    def open_bundle(identity):
        assert identity == OTHER
        return SimpleNamespace(assets=[target])
    assert pointer_owner(source, 1, {OTHER}, files, open_bundle) == (OTHER, target)
    for scope in (set(), {HASH, OTHER}):
        with pytest.raises(UnresolvedPointer):
            pointer_owner(source, 1, scope, files, open_bundle)


def test_bad_carrier_can_be_retried_at_the_same_destination(tmp_path):
    source = tmp_path/'original'
    source.write_bytes(b'bad')
    row = bundle('b')
    spec = dict(schemaVersion=1, version='1', evidence=[dict(path=source.name, sha256=hashlib.sha256(b'bad').hexdigest())],
                bundles=[row], routes=[dict(key='a', kind='asset', asset='path/a', bundle='b')], requests=['a'])
    path = tmp_path/'request.json'
    row['carriers'][0]['path'] = source.name
    pin = put(path, spec)
    with pytest.raises(ValueError, match='bytes changed'):
        prepare(path, pin, tmp_path/'out', 'unused')
    assert not (tmp_path/'out').exists()
    row['carriers'] = []
    assert prepare(path, put(path, spec), tmp_path/'out', 'unused')['status'] == 'prepared'


def test_declared_dll_name_is_not_an_assembly_identity():
    from grea.recovery.unity.unity_resource_members import code_image
    assert code_image(b'plain text', 'Config') is None
    assert code_image(b'wrapped payload', 'logic.dll')['kind'] == 'unrecognized-image'


def test_cross_target_text_keeps_original_content_and_separate_bundle_identity(tmp_path):
    original = tmp_path/'original.json'
    source = dict(key='Config', kind='asset', status='ready', bundle='web', asset='db/main.bytes',
                  sourceType='TextAsset', name='Main', contentBytes=14, contentSha256=OTHER,
                  memberCarrierSha256=HASH, serializedFile='CAB-original', pathId='91')
    original_pin = put(original, dict(schemaVersion=1, version='v1', routes=[source]))
    data = b'target build'
    blob = tmp_path/'standalone.bundle'
    blob.write_bytes(data)
    carrier = dict(versionKey='native', path=blob.name, bytes=len(data), origin='target-build',
                   sha256=hashlib.sha256(data).hexdigest())
    spec = dict(schemaVersion=1, version='v1/local', evidence=[dict(path=original.name, sha256=original_pin)],
                sourceTextCatalog=dict(path=original.name, sha256=original_pin),
                bundles=[dict(id='mac', versionKey='native', dependencies=[], carriers=[carrier])],
                routes=[dict(key='Config', sourceKey='Config', kind='asset', bundle='mac', asset='tables/main.bytes')],
                requests=['Config'])
    path = tmp_path/'p.json'
    result = prepare(path, put(path, spec), tmp_path/'out', 'unused')
    cat = json.loads(Path(result['catalog']).read_bytes())
    route = cat['routes'][0]
    assert (route['asset'], route['contentSha256'], route['original']['memberCarrierSha256']) == ('tables/main.bytes', OTHER, HASH)
    assert route['targetMemberInspection'] == 'player-required' and cat['bundles'][0]['sha256'] == carrier['sha256']
    spec['routes'][0]['sourceKey'] = 'another'
    with pytest.raises(ValueError, match='original indexed TextAsset'):
        prepare(path, put(path, spec), tmp_path/'bad', 'unused')


def test_resident_member_must_belong_to_an_already_requested_bundle_closure(tmp_path):
    path = tmp_path/'request.json'
    evidence = tmp_path/'evidence'
    proof = put(evidence, {'index':'original'})
    routes = [dict(key=k, kind='asset', asset=k, bundle=b) for k,b in [('Start','a'),('Item','b')]]
    spec = dict(schemaVersion=1,version='v',evidence=[dict(path=evidence.name,sha256=proof)],
                bundles=[bundle('a',['b'],()),bundle('b',hashes=())],routes=routes,
                requests=['Start','Start'],residentRequests=['Item'])
    built = prepare(path, put(path,spec), tmp_path/'included', 'unused')
    catalog = json.loads(Path(built['catalog']).read_bytes())
    assert catalog['requests'] == ['Start','Start'] and catalog['residentRequests'] == ['Item']
    assert set(r['key'] for r in catalog['routes']) == {'Start','Item'}
    spec['bundles'][0]['dependencies'] = []
    with pytest.raises(ValueError, match='outside the preload closure'):
        prepare(path, put(path,spec), tmp_path/'outside', 'unused')


def test_observed_dynamic_keys_select_only_source_routes_in_the_preload_closure(tmp_path):
    p=tmp_path/'request.json'; trace=tmp_path/'player.log'
    def event(key,version='1',operation='resident-load'):
        return 'GREA-STARTUP '+json.dumps(dict(version=version,operation=operation,key=key,status='unmapped-key',
                                                resource=dict(key=key,status='unmapped-key',reads=[])))+'\n'
    def trace_pin(text):
        trace.write_text(text)
        return dict(path=trace.name,sha256=hashlib.sha256(trace.read_bytes()).hexdigest())
    found='Tables/Counts'
    logs=trace_pin('Unity Player\n'+event('Start')+'[LOG] '+event(found)+event(found)+event('Missing')+event('Other')+event('Ignored',operation='load'))
    proof=tmp_path/'index.json'
    spec=dict(schemaVersion=1,version='1',requests=['Start','Start'],evidence=[dict(path=proof.name,sha256=put(proof,{}))],
              bundles=[bundle('a',['b'],()),bundle('b',hashes=()),bundle('c',hashes=())],
              routes=[dict(key=k,kind='asset',asset='assets/'+k,bundle=b) for k,b in [('Start','a'),(found,'b'),('Other','c')]],
              residentTraces=[logs])
    result=prepare(p,put(p,spec),tmp_path/'included','unused')
    catalog=json.loads(Path(result['catalog']).read_bytes())
    assert catalog['requests']==['Start','Start'] and catalog['residentRequests']==[found]
    discovery=json.loads(Path(result['report']).read_bytes())['residentDiscovery']
    assert discovery['matched']==[dict(key=found,traceSha256=[logs['sha256']])]
    assert discovery['outsidePreload']==['Other'] and discovery['withoutSourceRoute']==['Missing']
    for text,reason in [(event(found,'2'),'version differs'),('ordinary text','No startup events'),
                         (event(found).replace('"reads": []','"reads": [1]'),'Inconsistent')]:
        spec['residentTraces']=[trace_pin(text)]
        with pytest.raises(ValueError,match=reason):
            prepare(p,put(p,spec),tmp_path/'bad','unused')


def startup_event(key, version='1', status='unmapped-key', operation='resident-load'):
    return 'GREA-STARTUP '+json.dumps(dict(version=version,operation=operation,key=key,status=status,
                                            resource=dict(key=key,status=status,reads=[])))+'\n'


def test_large_player_logs_are_scanned_as_a_stream_and_only_events_count(tmp_path, monkeypatch):
    from grea.recovery.unity import unity_resource_replay as replay
    log = tmp_path/'player.log'
    noise = 'x'*4000+'\n'
    log.write_text(noise*50+startup_event('A')+noise*50+'[LOG] '+startup_event('B', operation='load'))
    pin = hashlib.sha256(log.read_bytes()).hexdigest()
    monkeypatch.setattr(replay, 'MAX_TRACE_EVENT_BYTES', 2000)
    assert [e['key'] for e in replay.startup_events(log, pin)] == ['A', 'B']
    with pytest.raises(ValueError, match='bytes changed'):
        list(replay.startup_events(log, HASH))
    monkeypatch.setattr(replay, 'MAX_TRACE_EVENT_BYTES', 150)
    with pytest.raises(ValueError, match='events exceed'):
        list(replay.startup_events(log, pin))
    monkeypatch.setattr(replay, 'MAX_TRACE_EVENT_BYTES', 2000)
    monkeypatch.setattr(replay, 'MAX_TRACE_BYTES', 10000)
    with pytest.raises(ValueError, match='exceeds its byte budget'):
        list(replay.startup_events(log, pin))


def test_assets_are_located_by_full_path_before_extensionless_path():
    from grea.recovery.unity.unity_resource_members import locate_assets
    tables = {'one':['assets/res/Sound/Fire.asset','assets/res/table.bytes'], 'two':['assets/res/sound/fire.mat','Assets/Res/Table'],
              'three':[]}
    found = locate_assets(tables, ['assets/res/sound/fire','assets/res/table','assets/res/table.bytes','assets/res/none'])
    assert found == {'assets/res/sound/fire':['one','two'], 'assets/res/table':['two'],
                     'assets/res/table.bytes':['one'], 'assets/res/none':[]}


def base_kit(tmp_path):
    """A prepared catalog with real (opaque) bundle files: root 'a' preloads its dependency 'b'; 'c' is elsewhere."""
    kit = tmp_path/'base'
    (kit/'bundles').mkdir(parents=True)
    rows = []
    for name, deps in (('a',['b']),('b',[]),('c',[])):
        data = ('bundle '+name).encode()
        identity = hashlib.sha256(data).hexdigest()
        (kit/'bundles'/identity).write_bytes(data)
        rows.append(dict(id=name, versionKey='7', status='ready', sha256=identity, bytes=len(data), dependencies=deps))
    catalog = dict(schemaVersion=1, sourceRequestSha256=HASH, version='1', requests=['Start'], bundles=rows,
                   routes=[dict(key='Start', bundle='a', kind='asset', status='ready', asset='assets/res/start.prefab'),
                           dict(key='Known', bundle='b', kind='asset', status='ready', asset='assets/res/known.bytes')],
                   closures=[dict(bundle='a', order=['b','a'])], residentRequests=['Known'])
    pin = put(kit/'catalog.json', catalog)
    return kit, catalog, pin, {row['sha256']:row['id'] for row in rows}


def fake_provider(monkeypatch, tables, calls):
    """Stand in for the isolated UnityPy worker: member tables per bundle id, by carrier digest."""
    from grea.recovery.unity import unity_resource_replay as replay
    from grea.recovery.unity.unity_resource_members import locate_assets
    def run(argv, **_):
        job = json.loads(Path(argv[-2]).read_bytes())
        if isinstance(job, dict):
            calls.append(('locate', len(job['locate']['carriers'])))
            found = locate_assets({c['sha256']:tables[c['sha256']] for c in job['locate']['carriers']}, job['locate']['assets'])
            result = dict(located=found, unreadable={})
        else:
            calls.append(('inspect', sum(len(g['routes']) for g in job)))
            result = dict(nativeTypes=['TextAsset'], members={
                r['key']: dict(status='ready', asset=r['asset']+'.bytes', sourceType='TextAsset', name=r['key'].rsplit('/',1)[-1],
                               memberCarrierSha256=g['sha256'], carriers=len(r['carrierScope']))
                for g in job for r in g['routes']})
        Path(argv[-1]).write_text(json.dumps(result))
        return type('Done', (), dict(returncode=0, stderr=b''))()
    monkeypatch.setattr(replay.subprocess, 'run', run)


def test_extension_locates_observed_keys_in_the_base_catalogs_preloaded_bundles(tmp_path, monkeypatch):
    kit, catalog, pin, owner = base_kit(tmp_path)
    by_id = {v:k for k,v in owner.items()}
    tables = {by_id['a']:['assets/res/start.prefab'], by_id['b']:['assets/res/known.bytes','assets/res/Tables/Counts.bytes','assets/res/twice.bytes'],
              by_id['c']:['assets/res/far.bytes']}
    calls = []
    fake_provider(monkeypatch, tables, calls)
    log = tmp_path/'player.log'
    log.write_text('Player\n'+''.join(startup_event(k) for k in ('Known','Tables/Counts','Far','Nowhere','Tables/Counts'))
                   +startup_event('Start', status='asset-loaded'))
    spec = dict(schemaVersion=1, version='1', baseCatalog=dict(path='base/catalog.json', sha256=pin),
                residentTraces=[dict(path=log.name, sha256=hashlib.sha256(log.read_bytes()).hexdigest())],
                residentRouteRules=[dict(assetTemplate='assets/res/{key}')])
    request = tmp_path/'extend.json'
    result = prepare(request, put(request, spec), tmp_path/'out', __import__('sys').executable)
    built = json.loads(Path(result['catalog']).read_bytes())
    assert built['requests'] == catalog['requests'] and built['bundles'] == catalog['bundles']
    assert built['routes'][:2] == catalog['routes'] and built['residentRequests'] == ['Known','Tables/Counts']
    added, = built['routes'][2:]
    assert (added['key'], added['bundle'], added['asset'], added['carriers']) == ('Tables/Counts','b','assets/res/Tables/Counts.bytes',1)
    assert built['closures'] == [dict(bundle='a', order=['b','a']), dict(bundle='b', order=['b'])]
    # 'c' is not preloaded: its member tables are not searched, so 'Far' has no route here.
    assert calls == [('locate', 2), ('inspect', 1)]
    report = json.loads(Path(result['report']).read_bytes())
    found = report['residentDiscovery']
    assert found['matched'] == [dict(key='Tables/Counts', traceSha256=[spec['residentTraces'][0]['sha256']])]
    assert found['withoutSourceRoute'] == ['Far','Nowhere'] and found['locatedRoutes']['located'] == 1
    assert (report['baseRoutes'], report['addedRoutes'], report['baseCatalogSha256']) == (2, 1, pin)
    assert sorted(p.name for p in (Path(result['catalog']).parent/'bundles').iterdir()) == sorted(owner)


def added_bundle(tmp_path, name, deps):
    data = ('bundle '+name).encode()
    (tmp_path/(name+'.ab')).write_bytes(data)
    identity = hashlib.sha256(data).hexdigest()
    return dict(id=name, versionKey='7', dependencies=deps,
                carriers=[dict(versionKey='7', path=name+'.ab', origin='cache', bytes=len(data), sha256=identity)])


def test_extension_appends_a_request_with_the_bundles_its_closure_lacks(tmp_path, monkeypatch):
    kit, catalog, pin, owner = base_kit(tmp_path)
    calls = []
    fake_provider(monkeypatch, {}, calls)
    rows = [added_bundle(tmp_path, 'd', ['b','e']), added_bundle(tmp_path, 'e', [])]
    spec = dict(schemaVersion=1, version='1', baseCatalog=dict(path='base/catalog.json', sha256=pin), bundles=rows,
                requests=['Later', 'Window'],
                routes=[dict(key='Window', kind='asset', bundle='d', asset='assets/res/window'),
                        dict(key='Later', kind='asset', bundle='c', asset='assets/res/far'),
                        dict(key='Tint', kind='asset', bundle='e', asset='assets/res/tint')],
                residentRequests=['Tint'])
    request = tmp_path/'extend.json'
    result = prepare(request, put(request, spec), tmp_path/'out', __import__('sys').executable)
    built = json.loads(Path(result['catalog']).read_bytes())
    assert built['requests'] == ['Start', 'Later', 'Window'] and built['residentRequests'] == ['Known', 'Tint']
    assert built['bundles'][:3] == catalog['bundles'] and [row['id'] for row in built['bundles'][3:]] == ['d', 'e']
    assert all(row['status'] == 'ready' for row in built['bundles'][3:])
    assert built['routes'][:2] == catalog['routes']
    assert [(r['key'], r['bundle']) for r in built['routes'][2:]] == [('Later','c'), ('Window','d'), ('Tint','e')]
    # A base bundle that was not preloaded can be requested later; the new closure names the base dependency first.
    assert built['closures'] == [dict(bundle='a', order=['b','a']), dict(bundle='c', order=['c']),
                                 dict(bundle='d', order=['b','e','d']), dict(bundle='e', order=['e'])]
    report = json.loads(Path(result['report']).read_bytes())
    assert (report['addedRequests'], report['addedBundles'], report['addedResidents']) == (['Later','Window'], ['d','e'], ['Tint'])
    assert report['limitations'][1].endswith('for the added bundles.')
    staged = {p.name for p in (Path(result['catalog']).parent/'bundles').iterdir()}
    assert staged == set(owner) | {row['carriers'][0]['sha256'] for row in rows}
    assert 'onDemandRequests' not in built and 'addedOnDemandRequests' not in report


def test_extension_adds_a_key_loaded_on_demand_without_changing_the_preload_list(tmp_path, monkeypatch):
    kit, catalog, pin, owner = base_kit(tmp_path)
    fake_provider(monkeypatch, {}, [])
    rows = [added_bundle(tmp_path, 'd', ['b','e']), added_bundle(tmp_path, 'e', [])]
    spec = dict(schemaVersion=1, version='1', baseCatalog=dict(path='base/catalog.json', sha256=pin), bundles=rows,
                onDemandRequests=['Window'], routes=[dict(key='Window', kind='asset', bundle='d', asset='assets/res/window')])
    request = tmp_path/'extend.json'
    result = prepare(request, put(request, spec), tmp_path/'out', __import__('sys').executable)
    built = json.loads(Path(result['catalog']).read_bytes())
    # The source preload list is untouched; the key has a route, its bundles and a closure of its own.
    assert built['requests'] == ['Start'] and built['residentRequests'] == ['Known'] and built['onDemandRequests'] == ['Window']
    assert [row['id'] for row in built['bundles'][3:]] == ['d', 'e'] and built['routes'][2]['key'] == 'Window'
    assert built['closures'] == [dict(bundle='a', order=['b','a']), dict(bundle='d', order=['b','e','d'])]
    report = json.loads(Path(result['report']).read_bytes())
    assert (report['addedRequests'], report['addedOnDemandRequests'], report['addedBundles']) == ([], ['Window'], ['d','e'])

    def again(name, **changes):
        later = dict(schemaVersion=1, version='1', baseCatalog=dict(path='out/StreamingAssets/GreaResourceReplay/catalog.json',
                                                                    sha256=result['catalogSha256']), **changes)
        manifest = tmp_path/(name+'.json')
        return prepare(manifest, put(manifest, later), tmp_path/name, __import__('sys').executable)
    # A bundle that only an on-demand key opens is not resident: a synchronous lookup cannot rely on it.
    with pytest.raises(ValueError, match='outside the preload closure'):
        again('resident', residentRequests=['Tint'], routes=[dict(key='Tint', kind='asset', bundle='e', asset='assets/res/tint')])
    # A later extension keeps the list and appends to it; a key has one role only.
    more = json.loads(Path(again('more', onDemandRequests=['Tint'],
                                 routes=[dict(key='Tint', kind='asset', bundle='e', asset='assets/res/tint')])['catalog']).read_bytes())
    assert more['onDemandRequests'] == ['Window', 'Tint'] and more['requests'] == ['Start']
    for clash in (dict(onDemandRequests=['Window']), dict(onDemandRequests=['Start']), dict(requests=['Window']),
                  dict(requests=['Later'], onDemandRequests=['Later'])):
        with pytest.raises(ValueError, match='distinct new keys'):
            again('clash', routes=[dict(key='Later', kind='asset', bundle='c', asset='assets/res/far')], **clash)


@pytest.mark.parametrize('change,reason', [
    (lambda s,k: s.update(sourceTextCatalog={}), 'takes these from its base catalog'),
    (lambda s,k: s.update(bundles=[dict(id='d', versionKey='7', dependencies=[], carriers=[dict(
        versionKey='7', path='base/catalog.json', origin='cache', bytes=1, sha256=HASH)])]), 'bundles are added only with them'),
    (lambda s,k: s.update(requests=['Start']), 'distinct new keys'),
    (lambda s,k: s.update(requests=['Window']), 'needs its declared route'),
    (lambda s,k: s.update(requests=['Window'], routes=[dict(key='Window', kind='asset', bundle='c', asset='x')],
                          bundles=[dict(id='b', versionKey='7', dependencies=[], carriers=[dict(
                              versionKey='7', path='base/catalog.json', origin='cache', bytes=1, sha256=HASH)])]),
     'already in the base catalog'),
    (lambda s,k: s.update(requests=['Window'], routes=[dict(key='Window', kind='asset', bundle='c', asset='x')],
                          bundles=[dict(id='d', versionKey='7', dependencies=[], carriers=[dict(
                              versionKey='7', path='base/catalog.json', origin='cache', bytes=1, sha256=HASH)])]),
     'outside the closures of the appended requests'),
    (lambda s,k: s.update(requests=['Window'], routes=[dict(key='Window', kind='asset', bundle='d', asset='x')]),
     'without a ready carrier'),
    (lambda s,k: s.update(version='2'), 'schema or version differs'),
    (lambda s,k: s.update(routes=[dict(key='Known', kind='asset', bundle='b', asset='x')]), 'already in the base catalog'),
    (lambda s,k: s.update(routes=[dict(key='Far', kind='asset', bundle='c', asset='assets/res/far')], residentRequests=['Far']),
     'outside the preload closure'),
    (lambda s,k: s.update(residentRouteRules=[dict(assetTemplate='assets/res/key')]), 'containing \\{key\\} once'),
    (lambda s,k: s.update(residentRouteRules=[dict(assetTemplate='assets/res/tw{key}')]), 'adds no route'),
    (lambda s,k: (s.update(routes=[dict(key='New', kind='asset', bundle='b', asset='assets/res/new')], residentRequests=['New']),
                  next((k/'bundles').iterdir()).write_bytes(b'changed')), 'bytes changed'),
])
def test_extension_refuses_what_it_cannot_prove(tmp_path, monkeypatch, change, reason):
    kit, catalog, pin, owner = base_kit(tmp_path)
    by_id = {v:k for k,v in owner.items()}
    fake_provider(monkeypatch, {by_id['a']:['assets/res/twice.bytes'], by_id['b']:['assets/res/twice.bytes'], by_id['c']:[]}, [])
    log = tmp_path/'player.log'
    log.write_text(startup_event('Twice')+startup_event('ice'))
    spec = dict(schemaVersion=1, version='1', baseCatalog=dict(path='base/catalog.json', sha256=pin),
                residentTraces=[dict(path=log.name, sha256=hashlib.sha256(log.read_bytes()).hexdigest())],
                residentRouteRules=[dict(assetTemplate='assets/res/{key}')])
    change(spec, kit)
    request = tmp_path/'extend.json'
    with pytest.raises(ValueError, match=reason):
        prepare(request, put(request, spec), tmp_path/'out', __import__('sys').executable)
    assert not (tmp_path/'out').exists()


def test_a_key_found_in_two_preloaded_bundles_is_reported_not_routed(tmp_path, monkeypatch):
    kit, catalog, pin, owner = base_kit(tmp_path)
    by_id = {v:k for k,v in owner.items()}
    fake_provider(monkeypatch, {by_id['a']:['assets/res/twice.bytes'], by_id['b']:['assets/res/twice.asset','assets/res/once.bytes'],
                                by_id['c']:[]}, [])
    log = tmp_path/'player.log'
    log.write_text(startup_event('Twice')+startup_event('Once'))
    spec = dict(schemaVersion=1, version='1', baseCatalog=dict(path='base/catalog.json', sha256=pin),
                residentTraces=[dict(path=log.name, sha256=hashlib.sha256(log.read_bytes()).hexdigest())],
                residentRouteRules=[dict(assetTemplate='assets/res/{key}')])
    request = tmp_path/'extend.json'
    result = prepare(request, put(request, spec), tmp_path/'out', __import__('sys').executable)
    found = json.loads(Path(result['report']).read_bytes())['residentDiscovery']
    assert [m['key'] for m in found['matched']] == ['Once'] and found['locatedRoutes']['ambiguous'] == ['Twice']
    assert found['withoutSourceRoute'] == ['Twice']


def test_a_full_request_can_also_locate_observed_keys_by_rule(tmp_path, monkeypatch):
    blobs = {}
    for name in ('a','b'):
        data = ('bundle '+name).encode()
        (tmp_path/(name+'.ab')).write_bytes(data)
        blobs[name] = dict(versionKey='7', path=name+'.ab', origin='cache', bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    fake_provider(monkeypatch, {blobs['a']['sha256']:['assets/res/start.prefab'], blobs['b']['sha256']:['assets/res/tables/counts.bytes']}, [])
    log = tmp_path/'player.log'
    log.write_text(startup_event('Tables/Counts'))
    proof = tmp_path/'index.json'
    spec = dict(schemaVersion=1, version='1', requests=['Start'], evidence=[dict(path=proof.name, sha256=put(proof, {}))],
                bundles=[dict(id='a', versionKey='7', dependencies=['b'], carriers=[blobs['a']]),
                         dict(id='b', versionKey='7', dependencies=[], carriers=[blobs['b']])],
                routes=[dict(key='Start', kind='asset', asset='assets/res/start', bundle='a')],
                residentTraces=[dict(path=log.name, sha256=hashlib.sha256(log.read_bytes()).hexdigest())],
                residentRouteRules=[dict(assetTemplate='assets/res/{key}')])
    request = tmp_path/'request.json'
    result = prepare(request, put(request, spec), tmp_path/'out', __import__('sys').executable)
    built = json.loads(Path(result['catalog']).read_bytes())
    assert built['residentRequests'] == ['Tables/Counts']
    assert [(r['key'], r['bundle']) for r in built['routes']] == [('Start','a'), ('Tables/Counts','b')]
