"""Stage recovered project assets so a target-platform Editor can rebuild the carriers of original resource keys.

A platform that cannot load the original carriers needs each requested member rebuilt from the recovered Unity
project. The recovered assets keep the original bundle name as their AssetBundle label, so every bundle in the
preload closure of a requested key is planned with all assets that carry its label, and every asset those reference
is copied beside them. Script references are rewritten to the scripts of the project the carriers are built in:
a carrier names a script by assembly and class, and the recovered project compiles its declarations under other
assembly names. The Editor step and the catalog rebinding are separate, pinned steps."""
from collections import Counter
import os
from pathlib import Path, PurePosixPath
import re
import shutil
from tempfile import TemporaryDirectory

from grea.recovery.io import load, new_output, safe, sha, write_json
from grea.recovery.unity.unity_resource_replay import closure, ids, indexed, observed_residents, pinned, records, string

HERE = Path(__file__).parent
ROOT = 'Assets/GreaAssetCarriers'
PLAN = 'asset-carriers.json'
GUID = re.compile(rb'guid: ([0-9a-f]{32})')
META_GUID = re.compile(r'^guid: ([0-9a-f]{32})\s*$', re.M)
META_LABEL = re.compile(r'^[ \t]*assetBundleName: *(\S+)\s*$', re.M)
INCLUDE = re.compile(r'^[ \t]*#[ \t]*include(?:_with_pragmas)?[ \t]+"([^"\n]{1,512})"', re.M)
SHADER_SOURCES = ('.shader', '.cginc', '.hlsl', '.glslinc', '.compute', '.cg', '.raytrace')
MAX_META = 4 * 1024**2
MAX_TEXT_ASSET = 256 * 1024**2
MAX_ASSETS = 200000
# Unity type of a route member -> the file kinds a recovered asset of that type can have.
KINDS = {'GameObject': ('.prefab',), 'Material': ('.mat',), 'Shader': ('.shader',), 'MonoBehaviour': ('.asset',),
         'Sprite': ('.asset', '.png', '.jpg', '.jpeg', '.tga', '.psd'), 'Texture2D': ('.png', '.jpg', '.jpeg', '.tga', '.psd', '.exr'),
         'AudioClip': ('.wav', '.ogg', '.mp3', '.aiff', '.aif'), 'Font': ('.ttf', '.otf', '.fontsettings'),
         'AnimationClip': ('.anim',), 'AnimatorController': ('.controller',), 'TextAsset': ('.txt', '.bytes', '.json', '.xml')}


def project_index(project):
    """Every asset of a Unity project by GUID, and the assets carrying each AssetBundle label."""
    assets = safe(project / 'Assets')
    by_guid, labels = {}, {}
    for folder, names, files in os.walk(assets):
        names[:] = sorted(n for n in names if not n.startswith('.') and not n.endswith('~'))
        for name in sorted(files):
            if not name.endswith('.meta'):
                continue
            meta = Path(folder) / name
            target = meta.with_suffix('')
            if not target.is_file() or meta.stat().st_size > MAX_META:
                continue
            text = meta.read_text(encoding='utf-8', errors='replace')
            found = META_GUID.search(text)
            if not found:
                continue
            relative = target.relative_to(project).as_posix()
            if found[1] in by_guid:
                raise ValueError('Two assets share one GUID: ' + relative)
            by_guid[found[1]] = relative
            label = META_LABEL.search(text)
            if label:
                labels.setdefault(label[1].casefold(), []).append(relative)
            if len(by_guid) > MAX_ASSETS:
                raise ValueError('The project holds more assets than the carrier index reads')
    return by_guid, labels


def references(file):
    """GUIDs a text-serialized asset and its meta name."""
    found = set()
    for path in (file, Path(str(file) + '.meta')):
        if not path.is_file() or path.stat().st_size > MAX_TEXT_ASSET:
            continue
        with path.open('rb') as stream:
            head = stream.read(5)
            if path.suffix != '.meta' and head != b'%YAML':
                continue
            found.update(m.decode() for m in GUID.findall(head + stream.read()))
    return found


def includes(project, path):
    """Project files a shader source includes by path: beside it, or from the project root."""
    if PurePosixPath(path).suffix.casefold() not in SHADER_SOURCES:
        return []
    file = project / path
    if file.stat().st_size > MAX_META:
        return []
    found = []
    for name in INCLUDE.findall(file.read_text(encoding='utf-8', errors='replace')):
        if '..' in PurePosixPath(name).parts and not name.startswith('.'):
            continue
        for base in (PurePosixPath(path).parent, PurePosixPath('.')):
            candidate = os.path.normpath((base / name).as_posix()).replace(os.sep, '/')
            if candidate.startswith('Assets/') and (project / candidate).is_file() and (project / (candidate + '.meta')).is_file():
                found.append(candidate)
                break
    return found


def compiled_shader(file):
    """A serialized Shader object holds programs compiled for the source platform; a target Editor cannot rebuild it."""
    if file.suffix.casefold() != '.asset':
        return False
    with file.open('rb') as stream:
        head = stream.read(4096)
    return head[:5] == b'%YAML' and re.search(rb'(?m)^--- !u!48 &', head) is not None


def script_map(roots, recovered, player):
    """(recovered script path -> player script GUID) for the declared script roots."""
    pairs = []
    for row in records(roots, 256, 'script roots'):
        source = PurePosixPath(string(row['recovered'], 'recovered script root'))
        target = PurePosixPath(string(row['player'], 'player script root'))
        if source.is_absolute() or target.is_absolute() or '..' in source.parts + target.parts:
            raise ValueError('Script roots are project-relative')
        pairs.append((source, target))

    def counterpart(path):
        script = PurePosixPath(path)
        for source, target in pairs:
            if script.is_relative_to(source):
                meta = player / target / (str(script.relative_to(source)) + '.meta')
                if meta.is_file():
                    found = META_GUID.search(meta.read_text(encoding='utf-8', errors='replace'))
                    if found:
                        return found[1]
        return None

    return counterpart


def member_asset(route, labelled, project):
    """The recovered asset that is the route's member among the assets of its bundle label."""
    kinds = KINDS.get(route.get('sourceType'))
    typed = [p for p in labelled if kinds is None or PurePosixPath(p).suffix.casefold() in kinds]
    if len(typed) == 1:
        return typed[0]
    name = string(route['name'], 'member name').casefold()
    stem = PurePosixPath(string(route['asset'], 'member address')).stem.casefold()
    named = [p for p in typed if PurePosixPath(p).stem.casefold() in (name, stem)]
    if len(named) != 1:
        marker = ('m_Name: ' + route['name'] + '\n').encode()
        named = [p for p in typed if (project / p).stat().st_size <= MAX_TEXT_ASSET and marker in (project / p).read_bytes()]
    if len(named) != 1:
        raise ValueError('No single recovered asset is the member ' + route['key'] + ' (' + str(len(typed)) + ' candidates)')
    return named[0]


def prepare(request, expected, output):
    manifest = safe(request)
    spec = load(pinned(manifest, expected, 16 * 1024**2))
    if spec.get('schemaVersion') != 1:
        raise ValueError('Unsupported asset carrier schema')
    build_target = string(spec['buildTarget'], 'build target')
    if not re.fullmatch('[A-Za-z][A-Za-z0-9]*', build_target):
        raise ValueError('Invalid build target')
    suffix = spec.get('bundleLabelSuffix', '')
    if type(suffix) is not str or not re.fullmatch(r'[A-Za-z0-9._-]{0,16}', suffix):
        raise ValueError('Invalid bundle label suffix')
    roots = [Path(string(spec[name], name)) for name in ('recoveredProject', 'playerProject')]
    if not all(root.is_absolute() for root in roots) or roots[0] == roots[1]:
        raise ValueError('The recovered and the player project are two absolute project roots')
    recovered, player = (safe(root) for root in roots)
    source_path = safe(manifest.parent / string(spec['sourceCatalog']['path'], 'catalog path'))
    target_path = safe(manifest.parent / string(spec['targetCatalog']['path'], 'catalog path'))
    source = load(pinned(source_path, spec['sourceCatalog']['sha256'], 128 * 1024**2), max_nodes=8000000)
    target = load(pinned(target_path, spec['targetCatalog']['sha256'], 128 * 1024**2), max_nodes=8000000)
    if source.get('schemaVersion') != 1 or target.get('schemaVersion') != 1 or source.get('version') != target.get('version'):
        raise ValueError('The catalogs are not two catalogs of one package version')
    sources = indexed(source['routes'], 'key', 100000)
    bundles = indexed(source['bundles'], 'id', 100000)
    existing = indexed(target['routes'], 'key', 100000)
    keys = ids(spec.get('keys', []), 'resource key')
    traces = records(spec.get('residentTraces', []), 8, 'resident traces')
    discovery = None
    if traces:
        candidates = {key: row for key, row in sources.items()
                      if key not in existing and row.get('status') == 'ready' and row.get('kind') == 'asset'
                      and row.get('sourceType') != 'TextAsset'}
        discovery = observed_residents(traces, manifest.parent, string(target['version'], 'target version'),
                                       candidates, set(existing) | set(keys), set(bundles))
        keys.extend(row['key'] for row in discovery['matched'])
    if not keys or len(keys) != len(set(keys)) or set(keys) & existing.keys():
        raise ValueError('Expected distinct resource keys that the target catalog does not route yet')
    routes = []
    for key in keys:
        row = sources.get(key, {})
        if row.get('status') != 'ready' or row.get('kind') != 'asset' or row.get('sourceType') in (None, 'TextAsset'):
            raise ValueError('Expected an original indexed non-text asset for ' + key)
        routes.append(row)
    excluded = tuple(e.casefold() for e in ids(spec.get('excludeExtensions', []), 'excluded extension'))
    if any(not re.fullmatch(r'\.[a-z0-9]{1,24}', e) for e in excluded):
        raise ValueError('Excluded extensions look like .name')
    by_guid, labels = project_index(recovered)
    paths = {path: guid for guid, path in by_guid.items()}
    counterpart = script_map(spec.get('scriptRoots', []), recovered, player)
    # Every bundle of the requested keys' preload closures, in one dependency order.
    order = list(dict.fromkeys(b for row in routes for b in closure(row['bundle'], bundles)))
    planned, unlabelled, skipped = {}, [], set()
    for bundle in order:
        labelled = [p for p in labels.get((bundle + suffix).casefold(), []) if not p.casefold().endswith(excluded)] if excluded else \
            labels.get((bundle + suffix).casefold(), [])
        native = [p for p in labelled if compiled_shader(recovered / p)]
        skipped.update(native)
        labelled = [p for p in labelled if p not in native]
        if labelled:
            planned[bundle] = sorted(labelled)
        else:
            unlabelled.append(bundle)
    members = {}
    for row in routes:
        if row['bundle'] not in planned:
            raise ValueError('The recovered project holds no asset of the bundle ' + row['bundle'])
        asset = member_asset(row, planned[row['bundle']], recovered)
        if members.setdefault((row['bundle'], asset), row['key']) != row['key']:
            raise ValueError('Two keys name one recovered asset: ' + row['key'])
    # Everything the planned assets reference, transitively; scripts are replaced, not copied.
    copied, scripts, foreign, pending = {}, {}, set(), [p for group in planned.values() for p in group]
    while pending:
        path = pending.pop()
        if path in copied:
            continue
        copied[path] = paths[path]
        for guid in references(recovered / path):
            other = by_guid.get(guid)
            if other is None:
                foreign.add(guid)       # a package or built-in asset: the same GUID in every project
            elif other.endswith('.cs'):
                scripts[guid] = other
            elif excluded and other.casefold().endswith(excluded) or compiled_shader(recovered / other):
                skipped.add(other)
            elif other not in copied:
                pending.append(other)
        # Shader sources name their include files by path, not by GUID.
        pending.extend(other for other in includes(recovered, path) if other not in copied)
        if len(copied) > 20000:
            raise ValueError('The carrier closure holds more assets than one kit stages')
    replaced, missing = {}, []
    for guid, path in sorted(scripts.items(), key=lambda item: item[1]):
        new = counterpart(path)
        if new is None:
            missing.append(path)
        else:
            replaced[guid] = new
    if missing:
        raise ValueError('Scripts without a counterpart in the player project: ' + ', '.join(missing[:8])
                         + (' ...' if len(missing) > 8 else '') + ' (' + str(len(missing)) + ')')
    out = new_output(output, [manifest, source_path, target_path])
    try:
        with TemporaryDirectory(dir=out, prefix='.prepare-') as temporary:
            stage = Path(temporary)

            def staged(path):
                return ROOT + '/' + str(PurePosixPath(path).relative_to('Assets'))

            swap = re.compile(rb'guid: (' + b'|'.join(g.encode() for g in replaced) + rb')') if replaced else None
            for path in sorted(copied):
                destination = stage / staged(path)
                destination.parent.mkdir(parents=True, exist_ok=True)
                for extension in ('', '.meta'):
                    original = recovered / (path + extension)
                    data = original.read_bytes() if original.stat().st_size <= MAX_TEXT_ASSET else None
                    if data is None:
                        shutil.copyfile(original, str(destination) + extension)
                        continue
                    if extension == '.meta':
                        # The plan assigns bundles explicitly; the label would assign the copy a second time.
                        data = re.sub(rb'(?m)^([ \t]*assetBundleName:)[^\n]*$', rb'\1', data)
                    elif swap and data[:5] == b'%YAML':
                        data = swap.sub(lambda m: b'guid: ' + replaced[m[1].decode()].encode(), data)
                    Path(str(destination) + extension).write_bytes(data)
            editor = stage / ROOT / 'Editor'
            editor.mkdir(parents=True, exist_ok=True)
            (editor / 'GreaAssetCarrierBuilder.cs').write_bytes((HERE / 'GreaAssetCarrierBuilder.cs.txt').read_bytes())
            plan = []
            for bundle, assets in planned.items():
                row = bundles[bundle]
                rows = []
                for asset in assets:
                    key = members.get((bundle, asset))
                    route = sources[key] if key else None
                    rows.append(dict(asset=staged(asset), recoveredAsset=asset, guid=paths[asset], key=key or '',
                                     address=route['asset'] if route else 'grea-recovered/' + asset.casefold(),
                                     name=route['name'] if route else '', type=route['sourceType'] if route else ''))
                plan.append(dict(id=bundle, versionKey=string(row['versionKey'], 'bundle version key'),
                                 dependencies=[d for d in ids(row.get('dependencies', []), 'dependency') if d in planned],
                                 members=rows))
            document = dict(schemaVersion=1, buildTarget=build_target, version=target['version'],
                            sourceCatalogSha256=spec['sourceCatalog']['sha256'], targetCatalogSha256=spec['targetCatalog']['sha256'],
                            sourceRequestSha256=expected, keys=keys, bundles=plan)
            write_json(stage / PLAN, document)
            plan_sha = sha((stage / PLAN).read_bytes())
            report = dict(status='prepared', planSha256=plan_sha, buildTarget=build_target, carriers=len(plan), keys=keys,
                          stagedAssets=len(copied), assetKinds=dict(Counter(PurePosixPath(p).suffix.casefold() for p in copied)),
                          replacedScripts=len(replaced), packageReferences=len(foreign), bundlesWithoutRecoveredAssets=unlabelled,
                          excludedExtensions=list(excluded), skippedAssets=sorted(skipped),
                          editorEntry='GreaAssetCarrierBuilder.Run',
                          editorEnvironment=['GREA_ASSET_CARRIER_PLAN', 'GREA_ASSET_CARRIER_OUTPUT'],
                          limitations=['The rebuilt carriers do not exist until the Editor step has run for the build target.',
                                       'A dependency bundle without recovered assets is not rebuilt: what the planned assets use of it is built into their own carrier.',
                                       'The recovered assets are taken as they are; this step does not compare them with the original members.',
                                       'Serialized shaders compiled for the source platform and excluded kinds are left out (skippedAssets).'],
                          editorRun=False, playerRun=False)
            if discovery is not None:
                report['residentDiscovery'] = discovery
            write_json(stage / 'asset-carriers-report.json', report)
            for item in sorted(stage.iterdir(), key=lambda path: path.name == 'asset-carriers-report.json'):
                item.rename(out / item.name)
    except BaseException:
        if not any(out.iterdir()):
            out.rmdir()
        raise
    return dict(status='prepared', report=str(out / 'asset-carriers-report.json'), plan=str(out / PLAN), planSha256=plan_sha,
                assets=str(out / ROOT), carriers=len(plan), keys=len(keys), stagedAssets=len(copied))
