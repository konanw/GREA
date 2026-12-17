"""Project compiled Creator atlas lookup tables onto Unity Sprite assets."""
from importlib.resources import files
from pathlib import Path, PurePosixPath
import plistlib
from xml.parsers.expat import ExpatError

from .. import io
from ..sources.compiled import asset_key

INDEX = 'Assets/Game/Editor/Conversion/named-sprite-atlases.json'
READBACK = 'Analysis/Readback/named-sprite-atlases.json'


def _members(document, raw, bundle, aliases, sprite_paths):
    item = document['instances'][document['root']]
    pairs = item['data']['spriteFrames']
    if item['__type__'] != 'cc.SpriteAtlas' or not isinstance(pairs, list) or not pairs or len(pairs) % 2:
        raise ValueError('Expected a compiled atlas name and UUID table')
    plist = plistlib.loads(raw)
    if plist['metadata']['format'] != 3 or not isinstance(plist['frames'], dict):
        raise ValueError('Expected TexturePacker format 3')
    names = pairs[::2]
    plist_names = [PurePosixPath(name).with_suffix('').as_posix() for name in plist['frames']]
    if (any(not isinstance(name, str) or not name for name in names)
            or len(set(names)) != len(names) or len(names) != len(plist_names) or set(names) != set(plist_names)):
        raise ValueError('Compiled atlas and plist frame names differ')
    members = []
    for name, key in zip(names, pairs[1::2]):
        source_id = bundle + ':' + asset_key(key)
        resolved_id = aliases.get(source_id, source_id)
        path = sprite_paths.get(resolved_id)
        if path is None:
            raise ValueError('Missing planned Sprite: ' + resolved_id)
        members.append(dict(name=name, sourceId=source_id, targetSourceId=resolved_id, path=path))
    return members


def project(manifest, textures, aliases):
    """Independently verify plist frame names and use the normalized bundle identities."""
    pins = {(row.get('bundle', manifest.get('bundle')), row['path']): row for row in manifest['inputs']}
    sprite_paths = {row['id']: row['path'] for row in textures}
    atlases, gaps = [], []
    for asset in manifest['assets']:
        relative = asset.get('native') or ''
        if asset.get('kind') != 'cc.SpriteAtlas' or not relative.lower().endswith('.plist'):
            continue
        bundle, source_id = asset['bundle'], asset['sourceId']
        pin = pins.get((bundle, relative))
        if not pin:
            raise ValueError('Missing original atlas input pin: ' + source_id)
        raw = io.read(io.inside(Path(manifest['sourceRoots'][bundle]), relative))
        if len(raw) != pin['bytes'] or io.sha(raw) != pin['sha256']:
            raise ValueError('Source atlas bytes changed: ' + source_id)
        try:
            members = _members(asset['document'], raw, bundle, aliases, sprite_paths)
        except (KeyError, IndexError, TypeError, ValueError, plistlib.InvalidFileException, ExpatError) as error:
            gaps.append(dict(sourceId=source_id, reason=str(error)))
            continue
        token = io.sha(source_id.encode())[:32]
        atlases.append(dict(sourceId=source_id, bundle=bundle, key=asset.get('logicalPath') or asset['key'],
                            nativePath=relative, plistSha256=pin['sha256'],
                            path='Assets/Game/Content/NamedSpriteAtlases/' + token + '.asset', frames=members))
    return dict(schemaVersion=1, atlases=atlases, gaps=gaps)


def install(root, catalog):
    if not catalog['atlases']:
        return None
    from ..targets.unity import guid
    raw = io.encoded(catalog)
    root = Path(root)
    (root / INDEX).parent.mkdir(parents=True, exist_ok=True)
    (root / INDEX).write_bytes(raw)
    # The loaded-asset service in the source-package assembly reads this type, so it must live in that assembly.
    for name, folder in [('CreatorNamedSpriteAtlas.cs', 'Assets/Game/Scripts/SourcePackage/Unity'),
                         ('UnityNamedSpriteAtlasImporter.cs', 'Assets/Game/Editor/Conversion')]:
        path = root / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(files('grea.recovery.targets').joinpath(name).read_bytes())
        Path(str(path) + '.meta').write_text('fileFormatVersion: 2\nguid: ' + guid('grea-creator-sprite-atlas', name) + '\n', newline='\n')
    return dict(path=INDEX, sha256=io.sha(raw), atlases=len(catalog['atlases']),
                frames=sum(len(row['frames']) for row in catalog['atlases']))


def install_package(root, atlases):
    """Plan the native atlas assets of a whole-package export; the full import saves them with the frames' Sprites."""
    root = Path(root)
    target = root / INDEX
    plan = io.load(io.read(target)) if target.is_file() else dict(schemaVersion=1, atlases=[], gaps=[])
    # The importer derives each atlas GUID from its source ID, so one source atlas must have one row. The
    # package row carries the path the runtime asset index loads; it replaces an earlier compiled-route row.
    by_source = {row['sourceId']: row for row in atlases}
    known = {row['path'] for row in plan['atlases']}
    merged = [by_source.pop(row['sourceId'], row) for row in plan['atlases']]
    merged.extend(row for row in by_source.values() if row['path'] not in known)
    plan['atlases'] = merged
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(io.encoded(plan))
    # The atlas type itself ships with the content services (creator_loadable_assets), which load it at runtime.
    importer = root / 'Assets/Game/Editor/Conversion/UnityNamedSpriteAtlasImporter.cs'
    importer.parent.mkdir(parents=True, exist_ok=True)
    importer.write_bytes(files('grea.recovery.targets').joinpath(importer.name).read_bytes())
    return INDEX


def expectation(root, expected):
    """The readback expectation of the index as it is now on disk."""
    raw = io.read(Path(root) / INDEX)
    rows = io.load(raw)['atlases']
    return dict(expected, sha256=io.sha(raw), atlases=len(rows), frames=sum(len(row['frames']) for row in rows))


def verify_readback(root, expected):
    if expected is None:
        return []
    if ((root / INDEX).is_file() and io.sha(io.read(root / INDEX)) == expected['sha256']
            and (root / READBACK).is_file()):
        receipt = io.load(io.read(root / READBACK, max_bytes=65536))
        if (receipt.get('manifestSha256') == expected['sha256']
                and receipt.get('atlases') == expected['atlases'] and receipt.get('frames') == expected['frames']):
            return []
    return [io.diagnostic('NAMED_SPRITE_ATLAS_READBACK_MISSING', READBACK,
                          'Expected the planned atlas tables and named Sprite references to be saved and reopened')]
