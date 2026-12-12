"""Keep verified native animation main-object references stable across exports."""
from collections import Counter, defaultdict
from pathlib import PurePosixPath
import re
from uuid import NAMESPACE_URL, uuid5

from grea.recovery.io import read
from grea.recovery.unity.unity_asset_references import POINTER, remap_pointers
from grea.recovery.unity.unity_layout import YAML_SUFFIXES
from grea.recovery.unity.unity_payloads import local_container_members


_FORMATS = {'.anim': (74, 7400000), '.controller': (91, 9100000)}
_GUID = re.compile(rb'^guid: ([0-9a-f]{32})\r?$', re.M)
_MAIN = re.compile(rb'^  mainObjectFileID: (-?\d+)\r?$', re.M)
_HEADER = re.compile(rb'^--- !u!(\d+) &(-?\d+)\r?$', re.M)
_NAME = re.compile(rb'^  m_Name: ([^\r\n]*)', re.M)
_REFERENCE_SUFFIXES = YAML_SUFFIXES | {'.meta', '.signal', '.preset', '.guiskin', '.spriteatlasv2'}


def animation_origins(document, container_sha256):
    """Read exact, local AssetBundle entries from frozen typed evidence."""
    for logical, serialized, source in local_container_members(document):
        asset = PurePosixPath(logical)
        expected = _FORMATS.get(asset.suffix.lower())
        if not expected or not logical.casefold().startswith('assets/') or '..' in asset.parts:
            continue
        if source.get('classId') == expected[0] and source.get('name'):
            yield logical.casefold(), container_sha256, serialized, source['pathId'], source['name']


def stabilize_animation_guids(project, origins):
    """Rekey proven assets before relocation. Leave unknown identities intact."""
    sources = defaultdict(set)
    for logical, *identity in origins:
        sources[logical].add(tuple(identity))
    if not sources:
        return dict(assets=[], rejected=[], referencesRewritten=0)

    paths = defaultdict(list)
    metadata = defaultdict(list)
    for path in (project / 'Assets').rglob('*'):
        if path.suffix == '.meta' and path.is_file():
            for guid in _GUID.findall(read(path)):
                metadata[guid.decode()].append(path)
        elif path.suffix.lower() in _FORMATS and path.is_file():
            paths[path.relative_to(project).as_posix().casefold()].append(path)

    proposed = {}
    rejected = {}
    for logical in sorted(paths.keys() & sources.keys()):
        if len(paths[logical]) != 1 or len(sources[logical]) != 1:
            rejected[logical] = 'ambiguous-container-or-provider-path'
            continue
        path, = paths[logical]
        meta = path.with_suffix(path.suffix + '.meta')
        if not meta.is_file():
            rejected[logical] = 'missing-provider-meta'
            continue
        tagged = read(meta)
        old = _GUID.findall(tagged)
        cls, local = _FORMATS[path.suffix.lower()]
        raw = read(path, max_bytes=128 * 1024**2)
        headers = list(_HEADER.finditer(raw)) if raw.startswith(b'%YAML') else []
        header = headers[0] if headers else None
        name = _NAME.search(raw, header.end(), headers[1].start() if len(headers) > 1 else len(raw)) if header else None
        digest, serial, path_id, source_name = next(iter(sources[logical]))
        if (not header or (int(header[1]), int(header[2])) != (cls, local) or
                sum(int(h[2]) == local for h in headers) != 1 or
                not name or name[1] != source_name.encode() or
                b'\nNativeFormatImporter:' not in tagged or _MAIN.findall(tagged) != [str(local).encode()] or
                len(old) != 1 or metadata[old[0].decode()] != [meta]):
            rejected[logical] = 'provider-main-object-unverified'
            continue
        guid = uuid5(NAMESPACE_URL, f'grea:unity-animation:{digest}:{serial}:{path_id}:{cls}').hex
        previous = old[0].decode()
        if guid in metadata and guid != previous:
            rejected[logical] = 'stable-guid-already-in-use'
            continue
        proposed[previous] = (logical, path, local, guid, digest, serial, path_id)

    shared = Counter(row[3] for row in proposed.values())
    for previous, row in list(proposed.items()):
        if shared[row[3]] > 1:
            rejected[row[0]] = 'stable-guid-claimed-by-multiple-paths'
            del proposed[previous]

    # A provider subobject can have a different local ID in another export.
    # Keep its original namespace if an external consumer actually uses one.
    consumers = []
    if proposed:
        for folder in (project / 'Assets', project / 'ProjectSettings'):
            for path in sorted(folder.rglob('*')):
                if not path.is_file() or path.suffix.lower() not in _REFERENCE_SUFFIXES:
                    continue
                with path.open('rb') as stream:
                    if path.suffix != '.meta' and stream.read(5) != b'%YAML':
                        continue
                raw = read(path, max_bytes=128 * 1024**2)
                matches = [(local, key, kind) for local, guid, kind in POINTER.findall(raw)
                           if (key := guid.decode()) in proposed]
                if matches:
                    consumers.append(path)
                    for local, previous, kind in matches:
                        row = proposed[previous]
                        if int(local) != row[2] or kind != b'2':
                            rejected[row[0]] = 'unverified-external-local-id-or-type'

    records = []
    targets = {}
    for previous, (logical, path, local, guid, digest, serial, path_id) in proposed.items():
        if logical in rejected:
            continue
        relative = path.relative_to(project).as_posix()
        records.append(dict(path=relative, source=dict(containerSha256=digest, serializedFile=serial, pathId=path_id),
                            oldGuid=previous, guid=guid, localId=local))
        if guid != previous:
            meta = path.with_suffix(path.suffix + '.meta')
            meta.write_bytes(_GUID.sub(b'guid: ' + guid.encode(), read(meta)))
            targets[previous] = local, guid, local, relative
    changed = 0
    for path in consumers:
        raw = read(path, max_bytes=128 * 1024**2)
        updated = remap_pointers(raw, targets, main_only=True)
        if updated != raw:
            path.write_bytes(updated)
            changed += 1
    return dict(assets=records, rejected=[dict(path=p, reason=r) for p, r in sorted(rejected.items())],
                referencesRewritten=changed)
