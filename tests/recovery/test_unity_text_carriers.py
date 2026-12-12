import hashlib
import json
from pathlib import Path
import sys

import pytest

from grea.recovery.unity import unity_text_carriers as carriers
from grea.recovery.unity.unity_resource_replay import prepare as prepare_catalog

TEXTS = {'Tables/Old': b'old rows', 'Tables/Direct': b'direct rows', 'Tables/New': b'new rows!', 'Tables/Other': b'elsewhere'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return dict(path=str(path), sha256=digest(raw))


def kits(tmp_path):
    """A source catalog with four text members in two carriers and a target catalog that rebuilt one of them."""
    blob = b'original pack'
    (tmp_path/'source/bundles').mkdir(parents=True)
    (tmp_path/'source/bundles'/digest(blob)).write_bytes(blob)
    def source_row(key, bundle, path_id):
        return dict(key=key, bundle=bundle, kind='asset', status='ready', sourceType='TextAsset', name=key.rsplit('/', 1)[1],
                    asset='assets/res/'+key.lower()+'.bytes', contentSha256=digest(TEXTS[key]), contentBytes=len(TEXTS[key]),
                    memberCarrierSha256=digest(blob), serializedFile='CAB-source', pathId=str(path_id), subAssets=False)
    source = dict(schemaVersion=1, version='1', requests=['Tables/Old'],
                  bundles=[dict(id=b, versionKey='7', status='ready', sha256=digest(blob), bytes=len(blob), dependencies=[]) for b in ('pack', 'far')],
                  routes=[source_row('Tables/Old', 'pack', 1), source_row('Tables/Direct', 'pack', 2),
                          source_row('Tables/New', 'pack', 3), source_row('Tables/Other', 'far', 4)],
                  closures=[dict(bundle='pack', order=['pack'])])
    source_pin = put(tmp_path/'source/catalog.json', source)
    built = b'target pack v1'
    (tmp_path/'target/bundles').mkdir(parents=True)
    (tmp_path/'target/bundles'/digest(built)).write_bytes(built)
    bound = dict(key='Tables/Old', bundle='pack', kind='asset', status='ready', sourceType='TextAsset', name='Old',
                 asset='assets/res/tables/old.bytes', contentSha256=digest(TEXTS['Tables/Old']), contentBytes=8,
                 targetMemberInspection='player-required', original=dict(key='Tables/Old', catalogSha256='c'*64))
    direct = dict(key='Tables/Direct', bundle='pack', kind='asset', status='ready', sourceType='TextAsset', name='Direct',
                  asset='assets/res/tables/direct.bytes', contentSha256=digest(TEXTS['Tables/Direct']), contentBytes=11,
                  memberCarrierSha256=digest(built), serializedFile='CAB-target', pathId='9', subAssets=False)
    target = dict(schemaVersion=1, version='1', requests=['Tables/Old'], residentRequests=['Tables/Direct'],
                  bundles=[dict(id='pack', versionKey='7', status='ready', sha256=digest(built), bytes=len(built), dependencies=[])],
                  routes=[bound, direct], closures=[dict(bundle='pack', order=['pack'])])
    target_pin = put(tmp_path/'target/catalog.json', target)
    return source, source_pin, target, target_pin


def fake_export(monkeypatch, texts=TEXTS):
    by_digest = {digest(v): v for v in TEXTS.values()}
    def run(argv, **_):
        job = json.loads(Path(argv[-2]).read_bytes())['exportText']
        for member in job['members']:
            original = by_digest[member['contentSha256']]
            Path(member['output']).write_bytes(next(v for k, v in texts.items() if TEXTS[k] == original))
        Path(argv[-1]).write_text(json.dumps(dict(written=len(job['members']))))
        return type('Done', (), dict(returncode=0, stderr=b''))()
    monkeypatch.setattr(carriers.subprocess, 'run', run)


def request(tmp_path, source_pin, target_pin, **fields):
    spec = dict(schemaVersion=1, buildTarget='StandaloneOSX', sourceCatalog=source_pin, targetCatalog=target_pin, **fields)
    path = tmp_path/'carriers.json'
    return path, put(path, spec)['sha256']


def test_kit_holds_every_member_of_the_rebuilt_carrier_from_source_bytes(tmp_path, monkeypatch):
    source, source_pin, target, target_pin = kits(tmp_path)
    fake_export(monkeypatch)
    path, pin = request(tmp_path, source_pin, target_pin, keys=['Tables/New'])
    result = carriers.prepare(path, pin, tmp_path/'kit', sys.executable)
    plan = json.loads(Path(result['plan']).read_bytes())
    entry, = plan['bundles']
    assert (plan['buildTarget'], plan['targetCatalogSha256'], entry['id'], entry['versionKey']) == ('StandaloneOSX', target_pin['sha256'], 'pack', '7')
    assert [(m['key'], m['sourceKey'], m['added'], m['address']) for m in entry['members']] == [
        ('Tables/Old', 'Tables/Old', False, 'assets/res/tables/old.bytes'),
        ('Tables/Direct', 'Tables/Direct', False, 'assets/res/tables/direct.bytes'),
        ('Tables/New', 'Tables/New', True, 'assets/res/tables/new.bytes')]
    for member in entry['members']:
        file = tmp_path/'kit'/member['asset']
        assert file.read_bytes() == TEXTS[member['key']] and member['sha256'] == digest(TEXTS[member['key']])
        assert member['asset'] == 'Assets/GreaTextCarriers/pack/'+member['name']+'.bytes'
        guid = hashlib.sha256(('grea-text-carrier:1/'+member['address']).encode()).hexdigest()[:32]
        assert Path(str(file)+'.meta').read_text() == 'fileFormatVersion: 2\nguid: '+guid+'\n'
    assert 'GREA_TEXT_CARRIER_PLAN' in (tmp_path/'kit/Assets/GreaTextCarriers/Editor/GreaTextCarrierBuilder.cs').read_text()
    report = json.loads(Path(result['report']).read_bytes())
    assert report['members'] == dict(kept=2, added=1) and report['planSha256'] == result['planSha256'] and not report['editorRun']


def test_keys_can_come_from_the_target_players_log(tmp_path, monkeypatch):
    source, source_pin, target, target_pin = kits(tmp_path)
    fake_export(monkeypatch)
    def event(key):
        return 'GREA-STARTUP '+json.dumps(dict(version='1', operation='resident-load', key=key, status='unmapped-key',
                                                resource=dict(key=key, status='unmapped-key', reads=[])))+'\n'
    log = tmp_path/'player.log'
    log.write_text(event('Tables/New')+event('Tables/Other')+event('Sound/Unknown')+event('Tables/Direct'))
    path, pin = request(tmp_path, source_pin, target_pin, residentTraces=[dict(path=str(log), sha256=digest(log.read_bytes()))])
    result = carriers.prepare(path, pin, tmp_path/'kit', sys.executable)
    found = json.loads(Path(result['report']).read_bytes())['residentDiscovery']
    assert [m['key'] for m in found['matched']] == ['Tables/New']
    # 'far' is not a target carrier and the sound key is not source text: both are reported, neither is exported.
    assert found['outsidePreload'] == ['Tables/Other'] and found['withoutSourceRoute'] == ['Sound/Unknown']


def edit(tmp_path, name, change):
    path = tmp_path/name/'catalog.json'
    document = json.loads(path.read_bytes())
    change(document)
    return put(path, document)


@pytest.mark.parametrize('case,reason', [
    ('routed', 'does not route yet'), ('not-text', 'original indexed TextAsset'), ('dependencies', 'plain text carrier'),
    ('foreign-member', 'not ready text'), ('kept-bytes', 'does not hold the bytes'), ('same-name', 'share a name'),
    ('export', 'bytes changed'), ('target', 'Invalid build target')])
def test_kit_refuses_what_it_cannot_rebuild_exactly(tmp_path, monkeypatch, case, reason):
    source, source_pin, target, target_pin = kits(tmp_path)
    fake_export(monkeypatch, dict(TEXTS, **{'Tables/New': b'tampered!'}) if case == 'export' else TEXTS)
    fields = dict(keys=['Tables/Old'] if case == 'routed' else ['Tables/New'])
    if case == 'not-text':
        source_pin = edit(tmp_path, 'source', lambda d: d['routes'][2].update(sourceType='MonoBehaviour'))
    if case == 'dependencies':
        target_pin = edit(tmp_path, 'target', lambda d: d['bundles'][0].update(dependencies=['shared']))
    if case == 'foreign-member':
        target_pin = edit(tmp_path, 'target', lambda d: d['routes'][1].update(sourceType='GameObject'))
    if case == 'kept-bytes':
        target_pin = edit(tmp_path, 'target', lambda d: d['routes'][1].update(contentSha256='d'*64))
    if case == 'same-name':
        source_pin = edit(tmp_path, 'source', lambda d: d['routes'][2].update(name='old'))
    path, pin = request(tmp_path, source_pin, target_pin, **fields)
    if case == 'target':
        path, pin = tmp_path/'bad.json', put(tmp_path/'bad.json', dict(schemaVersion=1, buildTarget='Standalone OSX', sourceCatalog=source_pin,
                                                                        targetCatalog=target_pin, keys=['Tables/New']))['sha256']
    with pytest.raises(ValueError, match=reason):
        carriers.prepare(path, pin, tmp_path/'kit', sys.executable)
    assert not (tmp_path/'kit').exists()


def rebuilt(tmp_path, monkeypatch):
    source, source_pin, target, target_pin = kits(tmp_path)
    fake_export(monkeypatch)
    path, pin = request(tmp_path, source_pin, target_pin, keys=['Tables/New'])
    result = carriers.prepare(path, pin, tmp_path/'kit', sys.executable)
    data = b'target pack v2 with three members'
    (tmp_path/'built').mkdir()
    (tmp_path/'built/pack').write_bytes(data)
    built = dict(schemaVersion=1, buildTarget='StandaloneOSX', planSha256=result['planSha256'],
                 bundles=[dict(id='pack', file='pack', sha256=digest(data), bytes=len(data))])
    spec = dict(schemaVersion=1, version='1', baseCatalog=target_pin, sourceTextCatalog=source_pin,
                textCarriers=dict(plan=dict(path=result['plan'], sha256=result['planSha256']), built=put(tmp_path/'built/built.json', built)))
    return source, target, spec, built, data


def test_rebuilt_carrier_replaces_the_base_one_and_binds_every_member_to_source_bytes(tmp_path, monkeypatch):
    source, target, spec, built, data = rebuilt(tmp_path, monkeypatch)
    path = tmp_path/'rebind.json'
    result = prepare_catalog(path, put(path, spec)['sha256'], tmp_path/'out', 'unused')
    catalog = json.loads(Path(result['catalog']).read_bytes())
    row, = catalog['bundles']
    assert (row['id'], row['sha256'], row['bytes'], row['versionKey'], row['origins']) == ('pack', digest(data), len(data), '7', ['text-carrier:StandaloneOSX'])
    assert catalog['requests'] == target['requests'] and catalog['closures'] == target['closures']
    assert catalog['residentRequests'] == ['Tables/Direct', 'Tables/New']
    assert [r['key'] for r in catalog['routes']] == ['Tables/Old', 'Tables/Direct', 'Tables/New']
    for route in catalog['routes']:
        assert route['targetMemberInspection'] == 'player-required' and route['contentSha256'] == digest(TEXTS[route['key']])
        assert route['original']['key'] == route['key'] and route['original']['catalogSha256'] == spec['sourceTextCatalog']['sha256']
        assert 'memberCarrierSha256' not in route
    assert (Path(result['catalog']).parent/'bundles'/digest(data)).read_bytes() == data
    report = json.loads(Path(result['report']).read_bytes())
    assert (report['rebuiltCarriers'], report['reboundMembers'], report['addedResidents']) == (['pack'], 2, ['Tables/New'])


@pytest.mark.parametrize('case,reason', [
    ('extra', 'fully described by its plan'), ('other-plan', 'another plan or build target'), ('other-catalog', 'made for other catalogs'),
    ('carrier-bytes', 'bytes changed'), ('missing-carrier', 'Planned and built carriers differ'), ('member', 'does not cover the members')])
def test_rebinding_refuses_a_result_that_does_not_belong_to_its_plan(tmp_path, monkeypatch, case, reason):
    source, target, spec, built, data = rebuilt(tmp_path, monkeypatch)
    if case == 'extra':
        spec['routes'] = []
    if case == 'other-plan':
        spec['textCarriers']['built'] = put(tmp_path/'built/built.json', dict(built, planSha256='e'*64))
    if case == 'other-catalog':
        spec['sourceTextCatalog'] = edit(tmp_path, 'source', lambda d: d.update(note='changed'))
    if case == 'carrier-bytes':
        (tmp_path/'built/pack').write_bytes(b'x'*len(data))
    if case == 'missing-carrier':
        spec['textCarriers']['built'] = put(tmp_path/'built/built.json', dict(built, bundles=[]))
    if case == 'member':
        extra = dict(key='Tables/Late', bundle='pack', kind='asset', status='ready', sourceType='TextAsset', name='Late',
                     asset='assets/res/tables/late.bytes', contentSha256='f'*64, contentBytes=1)
        spec['baseCatalog'] = edit(tmp_path, 'target', lambda d: d['routes'].append(extra))
        plan = json.loads(Path(spec['textCarriers']['plan']['path']).read_bytes())
        plan['targetCatalogSha256'] = spec['baseCatalog']['sha256']
        spec['textCarriers']['plan'] = put(tmp_path/'plan-copy.json', plan)
        spec['textCarriers']['built'] = put(tmp_path/'built/built.json', dict(built, planSha256=spec['textCarriers']['plan']['sha256']))
    path = tmp_path/'rebind.json'
    with pytest.raises(ValueError, match=reason):
        prepare_catalog(path, put(path, spec)['sha256'], tmp_path/'out', 'unused')
    assert not (tmp_path/'out').exists()
