import hashlib
import json
from pathlib import Path
import struct

import pytest

from grea.kernel.packed_cli import packed_metadata
from grea.recovery.unity.unity_resource_members import code_image
from grea.recovery.unity.unity_startup_loader import prepare
from grea.recovery.unity.unity_startup_project import project_inputs


def put(path, data):
    if not isinstance(data, bytes):
        data = json.dumps(data).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return dict(path=str(path), sha256=hashlib.sha256(data).hexdigest())


def example(root):
    data = b'selected test carrier'
    h = hashlib.sha256(data).hexdigest()
    directory = root/'catalog'
    put(directory/'bundles'/h, data)
    bundle = dict(id='main', dependencies=[], versionKey='26', status='ready', sha256=h, bytes=len(data))
    route = dict(key='Menu', asset='Assets/Menu.unity', bundle='main', kind='scene', sourceType='Scene', status='ready')
    catalog = dict(schemaVersion=1, version='1', bundles=[bundle], requests=['Menu', 'Menu'], routes=[route],
                   closures=[dict(bundle='main', order=['main'])])
    pin = put(directory/'catalog.json', catalog)
    indexes = dict(versions=put(root/'version.json', {'list':[dict(path='main.ab', hash=26, size=90)]}),
                   dependencies=put(root/'deps.json', {}), preload=put(root/'order.json', {'list':[{'asset':'Menu'}]*2}))
    return dict(schemaVersion=1, sourceCatalog=pin, indexes=indexes, targets=[dict(platform='OSXPlayer', catalog=pin)])


def run(tmp, spec, label='out'):
    request = put(tmp/'request.json', spec)
    return prepare(request['path'], request['sha256'], tmp/label)


def test_kit_uses_source_order_and_pinned_runtime(tmp_path):
    result = run(tmp_path, example(tmp_path))
    out = Path(result['assets'])
    assert result['sourceCarrierSizeDifferences'] == [dict(bundle='main', indexBytes=90, carrierBytes=21)]
    config = out/'StreamingAssets/GreaStartup/startup.json'
    pin = hashlib.sha256(config.read_bytes()).hexdigest()
    assert result['targets'][0]['requests'] == 2 and result['targets'][0]['original']
    assert pin == result['configSha256'] and pin in (out/'GreaStartup/GreaStartupLoader.cs').read_text()
    assert json.loads((out/'GreaStartup/Grea.Recovery.Startup.asmdef').read_bytes())['autoReferenced']


def test_a_key_loaded_on_demand_is_installed_beside_the_unchanged_preload_list(tmp_path):
    spec = example(tmp_path)
    path = Path(spec['sourceCatalog']['path'])
    catalog = json.loads(path.read_bytes())
    data = b'window carrier'
    identity = hashlib.sha256(data).hexdigest()
    put(path.parent/'bundles'/identity, data)
    catalog['bundles'].append(dict(id='window', dependencies=[], versionKey='27', status='ready', sha256=identity, bytes=len(data)))
    catalog['routes'].append(dict(key='Window', kind='asset', asset='window.prefab', bundle='window', sourceType='GameObject', status='ready'))
    catalog['closures'].append(dict(bundle='window', order=['window']))
    catalog['onDemandRequests'] = ['Window']
    spec['sourceCatalog'] = spec['targets'][0]['catalog'] = put(path, catalog)
    spec['indexes']['versions'] = put(tmp_path/'version.json', {'list': [dict(path='main.ab', hash=26, size=90),
                                                                         dict(path='window.ab', hash=27, size=len(data))]})
    result = run(tmp_path, spec)
    out = Path(result['assets'])
    installed = json.loads((out/'StreamingAssets/GreaStartup/OSXPlayer/catalog.json').read_bytes())
    # The preload index still equals the catalog requests; the window is listed separately with its carrier staged.
    assert installed['requests'] == ['Menu', 'Menu'] and installed['onDemandRequests'] == ['Window']
    assert (out/'StreamingAssets/GreaStartup/OSXPlayer/bundles'/identity).read_bytes() == data
    loader = (out/'GreaStartup/GreaStartupLoader.cs').read_text()
    assert 'public IEnumerator PreloadOnDemand(' in loader and 'resolver.Catalog.onDemandRequests' in loader
    assert 'public string[] onDemandRequests;' in (out/'GreaStartup/GreaBundleResolver.cs').read_text()
    # A key cannot be preloaded and loaded on demand at once.
    catalog['onDemandRequests'] = ['Menu']
    spec['sourceCatalog'] = spec['targets'][0]['catalog'] = put(path, catalog)
    with pytest.raises(ValueError):
        run(tmp_path, spec, 'both')


def test_resident_member_is_available_without_changing_preload_order(tmp_path):
    spec = example(tmp_path)
    path = Path(spec['sourceCatalog']['path'])
    catalog = json.loads(path.read_bytes())
    catalog['residentRequests'] = ['Data']
    catalog['routes'].append(dict(key='Data', kind='asset', asset='data.bytes', bundle='main',
                                  sourceType='TextAsset', status='ready'))
    spec['sourceCatalog'] = spec['targets'][0]['catalog'] = put(path, catalog)
    out = Path(run(tmp_path, spec)['assets'])
    installed = json.loads((out/'StreamingAssets/GreaStartup/OSXPlayer/catalog.json').read_bytes())
    assert installed['requests'] == ['Menu', 'Menu'] and installed['residentRequests'] == ['Data']
    catalog['residentRequests'] = ['Menu']
    spec['sourceCatalog'] = spec['targets'][0]['catalog'] = put(path, catalog)
    with pytest.raises(ValueError, match='distinct additional source routes'):
        run(tmp_path, spec, 'overlap')


@pytest.mark.parametrize(('index', 'doc', 'match'), [
    ('versions', {'list':[dict(path='main.ab', hash=25, size=21)]}, 'version mismatch'),
    ('dependencies', {'main':['shared']}, 'dependency mismatch'),
    ('preload', {'list':[{'asset':'Menu'}]}, 'order differs'),
])
def test_reject_different_source_index(tmp_path, index, doc, match):
    spec = example(tmp_path)
    spec['indexes'][index] = put(tmp_path/'different.json', doc)
    with pytest.raises(ValueError, match=match):
        run(tmp_path, spec)


def test_bad_carrier_never_publishes_assets(tmp_path):
    spec = example(tmp_path)
    next((tmp_path/'catalog/bundles').iterdir()).write_bytes(b'wrong')
    with pytest.raises(ValueError, match='bytes changed'):
        run(tmp_path, spec)
    assert not (tmp_path/'out/Assets').exists()


def test_target_key_must_preserve_original_scene_address(tmp_path):
    spec = example(tmp_path)
    source = json.loads(Path(spec['sourceCatalog']['path']).read_bytes())
    source['routes'][0]['asset'] = 'Assets/Different.unity'
    spec['targets'][0]['catalog'] = put(tmp_path/'target/catalog.json', source)
    with pytest.raises(ValueError, match='same-address'):
        run(tmp_path, spec)


def packed_fixture():
    # Minimal v1 narrow-table image with an original IL return instruction at file offset 21.
    strings = b'\0Demo.dll\0Demo\0<Module>\0Entry\0Start\0'
    index = lambda name: strings.index(name + b'\0')
    valid = sum(1 << t for t in (0, 2, 6, 32))
    tables = b'\2' + bytes(8) + struct.pack('<Q', valid) + b'\0\1' + bytes(5)
    tables += struct.pack('<4I', 1, 2, 1, 1) + struct.pack('<5H', 0, index(b'Demo.dll'), 1, 0, 0)
    for t in (b'<Module>', b'Entry'):
        tables += struct.pack('<HIHHHH', 1, 0, 1, 0, index(t), 0)
    tables += struct.pack('<HHHIHH', 1, 0x16, 1, 20, index(b'Start'), 0)
    tables += struct.pack('<H', index(b'Demo')) + bytes(20)
    streams = [(b'#~', tables), (b'#Strings', strings), (b'#US', b'\0'), (b'#GUID', bytes(range(16))),
               (b'#Blob', b'\0\3\0\0\1')]
    prefix = struct.pack('<I',12) + b'v4.0.30319\0\0' + b'\0BSJB\0\0\0\0\0\1\0\1\0' + struct.pack('<H',5)
    headers = bytearray()
    payload = bytearray()
    for name, raw in streams:
        headers += struct.pack('<II', 108+len(payload), len(raw)) + name + bytes(4 - len(name)%4)
        payload.extend(raw)
    metadata = prefix + headers + payload
    return b'CODEPHPY' + struct.pack('<3I', 1, 0, len(metadata)) + b'\x06\x2a' + metadata


def test_readable_packed_metadata_has_separate_identity_and_il_spans(tmp_path):
    raw = packed_fixture()
    inventory = packed_metadata(raw)
    assert inventory['name'] == 'Demo' and inventory['typeDefinitions'] == inventory['ilBodies'] == 1
    assert inventory['methods'][0]['il'] == dict(offset=21, bytes=1, sha256=hashlib.sha256(b'\x2a').hexdigest())
    assert code_image(raw, 'Payload.dll')['kind'] == 'packed-cli-v1'
    spec = example(tmp_path)
    image = put(tmp_path/'encoded', raw)
    spec['images'] = [dict(key='metadata', role='aot-metadata', name='Demo', **image)]
    result = run(tmp_path, spec)
    assert result['images'][0]['format'] == 'packed-cli-v1'
    assert json.loads((tmp_path/'out/image-inventory'/(image['sha256']+'.json')).read_bytes()) == inventory
    spec['images'][0]['name'] = 'Other'
    with pytest.raises(ValueError, match='identity'):
        run(tmp_path, spec, 'wrong')
    for invalid in (raw[:-6], raw[:20], raw[:20]+b'\x00'+raw[21:]):
        with pytest.raises(ValueError):
            packed_metadata(invalid)
        assert code_image(invalid, 'Payload.dll')['kind'] == 'unrecognized-image'


def test_reviewed_project_edits_bind_to_original_bytes_and_keep_guid(tmp_path):
    from grea.recovery.providers.assetripper import TARGET_VERSION
    src = tmp_path/'parent'
    pins = {k:put(src/k, v) for k,v in {
        'Assets/Entry.cs':b'class Entry {}', 'Assets/Entry.cs.meta':b'guid: ' + b'1'*32 + b'\n'
    }.items()}
    manifest = put(src/'recovery-manifest.json', dict(targetVersion=TARGET_VERSION,
                   files=[dict(path=k, sha256=r['sha256'], bytes=(src/k).stat().st_size) for k,r in pins.items()]))
    spec = example(tmp_path)
    changed = put(tmp_path/'edited.cs', b'class Entry { void Start() {} }')
    row = dict(target='Assets/Entry.cs', previousSha256=pins['Assets/Entry.cs']['sha256'], **changed)
    spec['project'] = dict(path=str(src), manifestSha256=manifest['sha256'], files=[row])
    result = run(tmp_path, spec)
    assert (Path(result['project'])/'Assets/Entry.cs').read_bytes() == Path(changed['path']).read_bytes()
    assert (Path(result['project'])/'Assets/Entry.cs.meta').read_bytes() == (src/'Assets/Entry.cs.meta').read_bytes()
    row['previousSha256'] = None
    with pytest.raises(ValueError, match='preimage'):
        project_inputs(tmp_path, spec['project'])
    row['target'] = 'Assets/../Packages/manifest.json'
    with pytest.raises(ValueError, match='canonical'):
        project_inputs(tmp_path, spec['project'])


def test_source_addresses_require_a_unique_bundle(tmp_path):
    spec = example(tmp_path)
    catalog = Path(spec['sourceCatalog']['path'])
    data = json.loads(catalog.read_bytes())
    data['routes'][0].update(kind='asset', sourceType='TextAsset', asset='assets/menu.bytes')
    pin = put(catalog, data)
    spec['sourceCatalog'] = spec['targets'][0]['catalog'] = pin
    spec['indexes']['addresses'] = put(tmp_path/'addresses.json', {'main':['menu'], 'wrong':['menu']})
    with pytest.raises(ValueError, match='ambiguous source address'):
        run(tmp_path, spec)
    spec['indexes']['addresses'] = put(tmp_path/'addresses.json', {'main':['menu']})
    result = run(tmp_path, spec)
    assert (Path(result['assets'])/'StreamingAssets/GreaStartup/addresses.json').read_bytes() == (
        tmp_path/'addresses.json').read_bytes()
