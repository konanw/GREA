import hashlib
import json
from pathlib import Path

import pytest

from grea.recovery.unity import unity_asset_carriers as carriers
from grea.recovery.unity import unity_resource_replay as replay
from grea.recovery.unity.unity_startup_loader import validate_target

G = dict(material='a'*32, shader='b'*32, include='c'*32, prefab='d'*32, script='e'*32, sprite='f'*32, compiled='1'*32,
         variants='2'*32, player_script='9'*32, package='7'*32, spare='3'*32)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data).encode()
    path.write_bytes(raw)
    return dict(path=str(path), sha256=digest(raw))


def asset(project, path, guid, text, label=None):
    file = project/path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)
    Path(str(file)+'.meta').write_text('fileFormatVersion: 2\nguid: '+guid+'\nNativeFormatImporter:\n  assetBundleName: '+(label or '')+'\n')


def projects(tmp_path):
    """A recovered project (assets labelled with their original bundles) and the project the carriers are built in."""
    recovered, player = tmp_path/'recovered', tmp_path/'player'
    yaml = '%YAML 1.1\n--- !u!{kind} &1\n{body}\n'
    asset(recovered, 'Assets/Content/Mat/guide.mat', G['material'],
          yaml.format(kind=21, body='Material:\n  m_Name: Guide\n  m_Shader: {fileID: 4800000, guid: '+G['shader']+', type: 3}'), 'mat_guide.ab')
    asset(recovered, 'Assets/Content/Mat/spare.mat', G['spare'], yaml.format(kind=21, body='Material:\n  m_Name: Spare'), 'mat_guide.ab')
    asset(recovered, 'Assets/Content/Shaders/guide.shader', G['shader'], 'Shader "Guide" {\n #include "Lib.cginc"\n #include "UnityCG.cginc"\n}')
    asset(recovered, 'Assets/Content/Shaders/Lib.cginc', G['include'], '// shared')
    asset(recovered, 'Assets/Content/Shaders/Native/guide.asset', G['compiled'], yaml.format(kind=48, body='Shader:\n  m_Name: Guide'), 'shaders.ab')
    asset(recovered, 'Assets/Content/Shaders/All.shadervariants', G['variants'],
          yaml.format(kind=200, body='ShaderVariantCollection:\n  first: {fileID: 4800000, guid: '+G['shader']+', type: 3}'), 'shaders.ab')
    asset(recovered, 'Assets/Content/UI/Login.prefab', G['prefab'],
          yaml.format(kind=1, body='GameObject:\n  m_Name: Login\n  m_Script: {fileID: 11500000, guid: '+G['script']+', type: 3}\n'
                      '  m_Sprite: {fileID: 21300000, guid: '+G['sprite']+', type: 3}\n'
                      '  m_Material: {fileID: 2100000, guid: '+G['material']+', type: 2}\n'
                      '  m_Text: {fileID: 11500000, guid: '+G['package']+', type: 3}'), 'ui_login.ab')
    asset(recovered, 'Assets/Content/UI/bg.png', G['sprite'], 'PNG', 'atlas.ab')
    asset(recovered, 'Assets/Scripts/Recovered.x.Base/Game/Image.cs', G['script'], 'class Image {}')
    asset(player, 'Assets/Scripts/Base/Game/Image.cs', G['player_script'], 'class Image {}')
    return recovered, player


def catalogs(tmp_path):
    blob = b'original'
    (tmp_path/'source/bundles').mkdir(parents=True)
    (tmp_path/'source/bundles'/digest(blob)).write_bytes(blob)
    def bundle(name, *dependencies):
        return dict(id=name, versionKey='7', status='ready', sha256=digest(blob), bytes=len(blob), dependencies=list(dependencies), variants=[digest(blob)], origins=['source'])
    def route(key, name, kind, bundle_id, address):
        return dict(key=key, bundle=bundle_id, kind='asset', status='ready', sourceType=kind, name=name, asset=address,
                    memberCarrierSha256=digest(blob), serializedFile='CAB', pathId='1', subAssets=False)
    table = dict(key='Tables/Old', bundle='pack', kind='asset', status='ready', sourceType='TextAsset', name='Old',
                 asset='assets/res/tables/old.bytes', contentSha256=digest(b'rows'), contentBytes=4,
                 memberCarrierSha256=digest(blob), serializedFile='CAB', pathId='2', subAssets=False)
    source = dict(schemaVersion=1, version='1', requests=['Tables/Old', 'Mat/Guide', 'UI/Login'], residentRequests=['Mat/Spare'],
                  bundles=[bundle('pack'), bundle('shaders'), bundle('mat_guide', 'shaders'), bundle('atlas'), bundle('ui_login', 'atlas', 'mat_guide')],
                  routes=[table, route('Mat/Guide', 'Guide', 'Material', 'mat_guide', 'assets/res/mat/guide.mat'),
                          route('Mat/Spare', 'Spare', 'Material', 'mat_guide', 'assets/res/mat/spare.mat'),
                          route('UI/Login', 'Login', 'GameObject', 'ui_login', 'assets/res/ui/login.prefab')],
                  closures=[dict(bundle='pack', order=['pack']), dict(bundle='mat_guide', order=['shaders', 'mat_guide']),
                            dict(bundle='ui_login', order=['atlas', 'shaders', 'mat_guide', 'ui_login'])])
    built = b'target pack'
    (tmp_path/'target/bundles').mkdir(parents=True)
    (tmp_path/'target/bundles'/digest(built)).write_bytes(built)
    target = dict(schemaVersion=1, version='1', requests=['Tables/Old'], residentRequests=[],
                  bundles=[dict(bundle('pack'), sha256=digest(built), bytes=len(built), variants=[digest(built)], origins=['text-carrier:StandaloneOSX'])],
                  routes=[dict(table, memberCarrierSha256=digest(built))], closures=[dict(bundle='pack', order=['pack'])])
    return source, put(tmp_path/'source/catalog.json', source), target, put(tmp_path/'target/catalog.json', target)


def request(tmp_path, source_pin, target_pin, recovered, player, **fields):
    spec = dict(dict(schemaVersion=1, buildTarget='StandaloneOSX', sourceCatalog=source_pin, targetCatalog=target_pin,
                     recoveredProject=str(recovered), playerProject=str(player), bundleLabelSuffix='.ab',
                     scriptRoots=[dict(recovered='Assets/Scripts/Recovered.x.Base', player='Assets/Scripts/Base')]), **fields)
    path = tmp_path/'carriers.json'
    return path, put(path, spec)['sha256']


def kit(tmp_path, **fields):
    recovered, player = projects(tmp_path)
    _, source_pin, _, target_pin = catalogs(tmp_path)
    path, sha = request(tmp_path, source_pin, target_pin, recovered, player, **dict(dict(keys=['UI/Login', 'Mat/Guide']), **fields))
    return carriers.prepare(path, sha, tmp_path/'kit'), source_pin, target_pin


def test_kit_stages_the_labelled_assets_and_what_they_reference_with_the_players_scripts(tmp_path):
    result, _, _ = kit(tmp_path)
    plan = json.loads(Path(result['plan']).read_bytes())
    rows = {b['id']: b for b in plan['bundles']}
    # Bundles come in one dependency order; a dependency without a recovered asset is left to its dependents.
    assert list(rows) == ['atlas', 'shaders', 'mat_guide', 'ui_login']
    assert rows['ui_login']['dependencies'] == ['atlas', 'mat_guide'] and rows['mat_guide']['dependencies'] == ['shaders']
    login, = rows['ui_login']['members']
    assert (login['key'], login['address'], login['name'], login['type'], login['guid']) == (
        'UI/Login', 'assets/res/ui/login.prefab', 'Login', 'GameObject', G['prefab'])
    assert login['asset'] == 'Assets/GreaAssetCarriers/Content/UI/Login.prefab'
    # The compiled source-platform shader is not a member; the variant collection is, under a generated address.
    assert [(m['key'], m['address']) for m in rows['shaders']['members']] == [('', 'grea-recovered/assets/content/shaders/all.shadervariants')]
    root = Path(result['assets'])
    staged = sorted(p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and p.suffix != '.meta')
    # One of two materials of the bundle answers a key; the other is a member all the same.
    assert [(m['key'], m['address']) for m in rows['mat_guide']['members']] == [
        ('Mat/Guide', 'assets/res/mat/guide.mat'), ('', 'grea-recovered/assets/content/mat/spare.mat')]
    assert staged == ['Content/Mat/guide.mat', 'Content/Mat/spare.mat', 'Content/Shaders/All.shadervariants', 'Content/Shaders/Lib.cginc',
                      'Content/Shaders/guide.shader', 'Content/UI/Login.prefab', 'Content/UI/bg.png', 'Editor/GreaAssetCarrierBuilder.cs']
    prefab = (root/'Content/UI/Login.prefab').read_text()
    assert 'guid: '+G['player_script'] in prefab and G['script'] not in prefab and 'guid: '+G['package'] in prefab
    meta = (root/'Content/UI/Login.prefab.meta').read_text()
    assert 'guid: '+G['prefab'] in meta and 'ui_login' not in meta
    report = json.loads(Path(result['report']).read_bytes())
    assert report['skippedAssets'] == ['Assets/Content/Shaders/Native/guide.asset'] and report['replacedScripts'] == 1
    assert report['packageReferences'] == 1 and report['editorRun'] is False and report['stagedAssets'] == 7


def test_excluded_kinds_and_explicit_keys(tmp_path):
    result, _, _ = kit(tmp_path, keys=['Mat/Guide'], excludeExtensions=['.shadervariants'])
    plan = json.loads(Path(result['plan']).read_bytes())
    assert [b['id'] for b in plan['bundles']] == ['mat_guide'] and plan['bundles'][0]['dependencies'] == []
    report = json.loads(Path(result['report']).read_bytes())
    assert report['bundlesWithoutRecoveredAssets'] == ['shaders'] and report['stagedAssets'] == 4


@pytest.mark.parametrize('change,reason', [
    (dict(keys=['Tables/Old']), 'does not route yet'),
    (dict(keys=['Mat/Missing']), 'non-text asset'),
    (dict(keys=[]), 'does not route yet'),
    (dict(scriptRoots=[]), 'without a counterpart'),
    (dict(bundleLabelSuffix=''), 'holds no asset of the bundle'),
    (dict(buildTarget='Stand alone'), 'build target'),
    (dict(excludeExtensions=['shadervariants']), 'look like'),
    (dict(playerProject='relative/project'), 'absolute project roots'),
])
def test_kit_refuses_what_it_cannot_stage(tmp_path, change, reason):
    with pytest.raises(ValueError, match=reason):
        kit(tmp_path, **change)


def rebound(tmp_path, monkeypatch, *, mutate=None):
    result, source_pin, target_pin = kit(tmp_path, keys=['UI/Login', 'Mat/Guide', 'Mat/Spare'])
    plan_path = Path(result['plan'])
    plan = json.loads(plan_path.read_bytes())
    out = tmp_path/'built'
    out.mkdir()
    rows = []
    for bundle in plan['bundles']:
        data = ('rebuilt '+bundle['id']).encode()
        (out/bundle['id']).write_bytes(data)
        rows.append(dict(id=bundle['id'], file=bundle['id'], sha256=digest(data), bytes=len(data), dependencies=bundle['dependencies']))
    built = dict(schemaVersion=1, buildTarget='StandaloneOSX', planSha256=digest(plan_path.read_bytes()), bundles=rows)
    spec = dict(schemaVersion=1, version='1', baseCatalog=target_pin, sourceCatalog=source_pin,
                assetCarriers=dict(plan=dict(path=str(plan_path), sha256=digest(plan_path.read_bytes()))))
    if mutate:
        mutate(spec, built, out)
    spec['assetCarriers']['built'] = put(out/'built.json', built)
    def inspect(stage, payloads, scoped, orders, inventory, include_layout, bound_text, provider_python):
        assert all((payloads/inventory[b]['sha256']).is_file() for row in scoped.values() for b in orders[row['bundle']])
        return [dict(key=key, bundle=row['bundle'], kind='asset', status='ready', sourceType=row['type'], name=row['name'],
                     asset=row['asset'], memberCarrierSha256=inventory[row['bundle']]['sha256'], serializedFile='CAB-new',
                     pathId='5', subAssets=False) for key, row in scoped.items()], set()
    monkeypatch.setattr(replay, 'compile_routes', inspect)
    path = tmp_path/'rebind.json'
    return replay.prepare(path, put(path, spec)['sha256'], tmp_path/'rebound', 'python')


def test_rebuilt_carriers_join_the_target_catalog_with_the_role_each_key_has_in_the_source(tmp_path, monkeypatch):
    result = rebound(tmp_path, monkeypatch)
    catalog = json.loads(Path(result['catalog']).read_bytes())
    assert catalog['requests'] == ['Tables/Old', 'Mat/Guide', 'UI/Login'] and catalog['residentRequests'] == ['Mat/Spare']
    bundles = {b['id']: b for b in catalog['bundles']}
    assert list(bundles) == ['pack', 'atlas', 'shaders', 'mat_guide', 'ui_login']
    assert bundles['ui_login']['origins'] == ['asset-carrier:StandaloneOSX'] and bundles['ui_login']['dependencies'] == ['atlas', 'mat_guide']
    routes = {r['key']: r for r in catalog['routes']}
    assert routes['UI/Login']['rebuiltFrom'] == dict(kind='recovered-asset', guid=G['prefab'], asset='Assets/Content/UI/Login.prefab',
                                                     planSha256=routes['Mat/Guide']['rebuiltFrom']['planSha256'], comparedWithOriginal=False)
    orders = {c['bundle']: c['order'] for c in catalog['closures']}
    assert orders == {'pack': ['pack'], 'mat_guide': ['shaders', 'mat_guide'], 'ui_login': ['atlas', 'shaders', 'mat_guide', 'ui_login']}
    kit_root = Path(result['catalog']).parent
    assert all((kit_root/'bundles'/b['sha256']).is_file() for b in catalog['bundles'])
    report = json.loads(Path(result['report']).read_bytes())
    assert report['addedRoutes'] == ['Mat/Guide', 'Mat/Spare', 'UI/Login'] and report['addedResidents'] == ['Mat/Spare'] and report['playerRun'] is False
    # The startup loader accepts a member rebuilt from a recovered asset only with the original's type, address and name.
    source = json.loads((tmp_path/'source/catalog.json').read_bytes())
    assert set(validate_target(source, catalog, False)) == set(bundles)
    for field, value in (('sourceType', 'Shader'), ('asset', 'assets/res/mat/other.mat'), ('name', 'Other')):
        changed = json.loads(json.dumps(catalog))
        next(r for r in changed['routes'] if r['key'] == 'Mat/Guide')[field] = value
        with pytest.raises(ValueError, match='type, address or name differs'):
            validate_target(source, changed, False)
    unmarked = json.loads(json.dumps(catalog))
    del next(r for r in unmarked['routes'] if r['key'] == 'Mat/Guide')['rebuiltFrom']
    with pytest.raises(ValueError, match='Target translation supports'):
        validate_target(source, unmarked, False)


@pytest.mark.parametrize('case,reason', [
    ('other-plan', 'another plan or build target'),
    ('missing-bundle', 'Planned and built carriers differ'),
    ('outside-dependency', 'outside its plan'),
    ('other-source', 'other catalogs'),
])
def test_rebinding_refuses_a_result_that_does_not_belong_to_its_plan(tmp_path, monkeypatch, case, reason):
    def mutate(spec, built, out):
        if case == 'other-plan':
            built['planSha256'] = '0'*64
        elif case == 'missing-bundle':
            built['bundles'].pop()
        elif case == 'outside-dependency':
            built['bundles'][-1]['dependencies'] = ['pack']
        elif case == 'other-source':
            other = json.loads(Path(spec['sourceCatalog']['path']).read_bytes())
            other['requests'] = other['requests'][::-1]
            spec['sourceCatalog'] = put(tmp_path/'source/other.json', other)
    with pytest.raises(ValueError, match=reason):
        rebound(tmp_path, monkeypatch, mutate=mutate)


def test_a_key_the_source_loads_on_demand_keeps_that_role_in_the_target(tmp_path, monkeypatch):
    import sys
    original = catalogs
    def on_demand(root):
        source, _, target, target_pin = original(root)
        source['requests'].remove('UI/Login')
        source['onDemandRequests'] = ['UI/Login']
        return source, put(root/'source/catalog.json', source), target, target_pin
    monkeypatch.setattr(sys.modules[__name__], 'catalogs', on_demand)
    result = rebound(tmp_path, monkeypatch)
    catalog = json.loads(Path(result['catalog']).read_bytes())
    # The window is neither preloaded nor a resident lookup: it has its own closure, opened when the loader is asked.
    assert catalog['requests'] == ['Tables/Old', 'Mat/Guide'] and catalog['residentRequests'] == ['Mat/Spare']
    assert catalog['onDemandRequests'] == ['UI/Login']
    assert {c['bundle']: c['order'] for c in catalog['closures']}['ui_login'] == ['atlas', 'shaders', 'mat_guide', 'ui_login']
    report = json.loads(Path(result['report']).read_bytes())
    assert report['addedOnDemandRequests'] == ['UI/Login'] and report['addedResidents'] == ['Mat/Spare']
    source = json.loads((tmp_path/'source/catalog.json').read_bytes())
    assert set(validate_target(source, catalog, False)) == {b['id'] for b in catalog['bundles']}
    # The loader kit refuses a target whose list differs from the source's, or that gives the key a second role.
    with pytest.raises(ValueError, match='on-demand requests differ'):
        validate_target(dict(source, onDemandRequests=[]), catalog, False)
    with pytest.raises(ValueError, match='resident route absent from source'):
        validate_target(source, dict(catalog, residentRequests=['Mat/Spare', 'UI/Login']), False)
    with pytest.raises(ValueError, match='on-demand requests differ'):
        validate_target(dict(source, onDemandRequests=['UI/Login', 'Mat/Guide']), dict(catalog, onDemandRequests=['UI/Login', 'Mat/Guide']), False)
    with pytest.raises(ValueError, match='request order differs'):
        validate_target(source, {k: v for k, v in catalog.items() if k != 'onDemandRequests'}, False)
