"""Validate the frozen bundles and optional IL2CPP sources for stripped layouts."""
import re
from copy import deepcopy
from pathlib import Path
from grea.recovery.io import safe, read, load, sha
from grea.recovery.sources.compiled import fail


def layout_pins(spec):
    pins = [spec['metadata'], *spec['segments']]
    if 'staticMemoryInitialization' in spec:
        pins.append(spec['staticMemoryInitialization']['reviewedEvidence'])
    return pins


def input_paths(pool):
    rows = list(pool['files'])
    if 'il2cppLayouts' in pool:
        rows.extend(layout_pins(pool['il2cppLayouts']))
    if 'packageLayouts' in pool:
        rows.append(pool['packageLayouts'])
    return [Path(r['path']) for r in rows]


def layout_spec(value, base):
    spec = deepcopy(value)
    required = {'resourceSha256', 'metadata', 'segments', 'metadataRegistrationAddress'}
    if not isinstance(spec, dict) or not required <= set(spec) <= required | {'staticMemoryInitialization'}:
        raise ValueError('Expected explicit IL2CPP layout resource, metadata, segments and registration')
    resources = spec['resourceSha256']
    if (not isinstance(resources, list) or not 1 <= len(resources) <= 2000 or
            any(not isinstance(s,str) or not re.fullmatch('[0-9a-f]{64}',s) for s in resources) or len(set(resources)) != len(resources)):
        raise ValueError('Distinct source container hashes required for managed layouts')
    if not isinstance(spec['segments'], list) or not 1 <= len(spec['segments']) <= 8:
        raise ValueError('Expected 1..8 ordered WASM segments')
    address = spec['metadataRegistrationAddress']
    if type(address) is not int or not 0 < address < 2**32 or address % 4:
        raise ValueError('Invalid wasm32 metadata registration address')
    if 'staticMemoryInitialization' in spec:
        memory = spec['staticMemoryInitialization']
        if not isinstance(memory,dict) or set(memory) != {'definitionSegmentSha256','bindings','reviewedEvidence'}:
            raise ValueError('Invalid static memory initialization contract')
    for pin in layout_pins(spec):
        if not isinstance(pin,dict) or set(pin) != {'path','sha256'} or not isinstance(pin['path'],str) or not isinstance(pin['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',pin['sha256']):
            raise ValueError('Pinned layout input path and SHA-256 required')
        path = safe(base / pin['path'])
        if not path.is_file() or not 0 < path.stat().st_size <= 128*1024**2:
            raise ValueError('Layout input missing or exceeds byte budget')
        if sha(read(path, max_bytes=128*1024**2)) != pin['sha256']:
            raise ValueError('Layout input fingerprint differs from the manifest')
        pin['path'] = str(path)
    if sum(Path(s['path']).stat().st_size for s in spec['segments']) > 256*1024**2:
        raise ValueError('WASM layout inputs exceed byte budget')
    return spec


def frozen_pool(manifest, *, with_layouts=False):
    manifest = safe(manifest)
    raw = read(manifest)
    data = load(raw)
    managed = with_layouts and bool({'il2cppLayouts', 'packageLayouts'} & set(data))
    if data.get('schemaVersion') != 1 or not isinstance(data.get('files'), list) or not (0 if managed else 1) <= len(data['files']) <= 2000:
        fail('UNITY_SCHEMA_MANIFEST', str(manifest), 'Expected frozen bundles or explicitly pinned IL2CPP layout sources')
    files, seen, total = [], set(), 0
    for row in data['files']:
        path = safe(manifest.parent / row['path'])
        size, digest = row.get('bytes'), row.get('sha256')
        if not path.is_file() or path in seen or type(size) is not int or not 0 < size <= 128*1024*1024 or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            fail('UNITY_SCHEMA_ENTRY', str(path), 'Invalid or duplicate frozen input identity')
        seen.add(path)
        total += size
        files.append(dict(path=str(path), bytes=size, sha256=digest))
    if total > 1024*1024*1024:
        fail('UNITY_SCHEMA_BUDGET', str(manifest), 'Aggregate pool exceeds 1 GiB')
    result = dict(sourceManifestSha256=sha(raw), files=files)
    if managed and 'il2cppLayouts' in data:
        result['il2cppLayouts'] = layout_spec(data['il2cppLayouts'], manifest.parent)
    if managed and 'packageLayouts' in data:
        pin = data['packageLayouts']
        path = safe(manifest.parent / pin['path'])
        if set(pin) != {'path', 'sha256'} or not path.is_file() or sha(read(path, max_bytes=16*1024**2)) != pin['sha256']:
            fail('UNITY_SCHEMA_ENTRY', str(path), 'Package layout table differs from the manifest')
        result['packageLayouts'] = dict(path=str(path), sha256=pin['sha256'])
    if managed and 'installedAssemblies' in data:
        names = data['installedAssemblies']
        if not isinstance(names, list) or not all(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_.-]+', name) for name in names):
            fail('UNITY_SCHEMA_MANIFEST', str(manifest), 'Expected names of package assemblies')
        result['installedAssemblies'] = names
    return result
