"""Read AssetBundle directory entries and TextAsset content in the isolated UnityPy provider."""
import hashlib
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path, PurePosixPath
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from grea.kernel.managed_metadata import inspect_managed
from grea.recovery.unity.unity_code_sources import _validate_pe_cli
from grea.kernel.packed_cli import packed_metadata


def member_candidates(entries, selector):
    path = selector['asset'].casefold()
    exact = [row for row in entries if row[0].casefold() == path]
    if exact:
        return exact
    return [row for row in entries if str(PurePosixPath(row[0]).with_suffix('')).casefold() == path]


def compact_tree(node):
    return [node.m_Name, node.m_Type, [compact_tree(child) for child in node.m_Children]]


def code_image(payload, name):
    cli = _validate_pe_cli(payload)
    packed = payload.startswith(b'CODEPHPY')
    if not cli and not packed and not name.lower().endswith(('.dll', '.exe')):
        return None
    image = dict(kind='unrecognized-image', headerHex=payload[:8].hex(), cli=cli)
    if packed:
        try:
            metadata = packed_metadata(payload)
            image.update(kind=metadata['format'], assemblyName=metadata['name'], moduleVersionId=metadata['mvid'],
                         typeDefinitions=metadata['typeDefinitions'], methodDefinitions=metadata['methodDefinitions'],
                         ilBodies=metadata['ilBodies'])
        except ValueError as exc:
            image['detail'] = str(exc)
    elif cli:
        try:
            metadata = inspect_managed(payload)
            image.update(kind='managed-pe-cli', assemblyName=metadata['name'], assemblyVersion=metadata['version'],
                         moduleVersionId=metadata['moduleVersionId'], typeDefinitions=len(metadata['types']))
        except ValueError as exc:
            image.update(kind='unresolved-cli-metadata', detail=str(exc))
    return image


def locate_assets(tables, assets):
    """Carriers whose member table holds each asset: a full path first, otherwise the path without its extension."""
    exact, stems = defaultdict(set), defaultdict(set)
    for identity, paths in tables.items():
        for path in paths:
            exact[path.casefold()].add(identity)
            stems[str(PurePosixPath(path).with_suffix('')).casefold()].add(identity)
    return {asset: sorted(exact.get(asset.casefold()) or stems.get(asset.casefold(), ())) for asset in assets}


class UnresolvedPointer(ValueError):
    pass


def pointer_owner(file, file_id, allowed, files, open_bundle):
    if not 1 <= file_id <= len(file.externals):
        raise UnresolvedPointer('Source external file index out of range')
    name = file.externals[file_id-1].path.replace(chr(92), '/').rsplit('/', 1)[-1].casefold()
    candidates = files.get(name, set()).intersection(allowed)
    if len(candidates) != 1:
        raise UnresolvedPointer(f'{name}: {len(candidates)} matching carriers in declared dependencies')
    owner = candidates.pop()
    matches = [f for f in open_bundle(owner).assets if f.name.casefold() == name]
    if len(matches) != 1:
        raise UnresolvedPointer('Ambiguous serialized file '+name)
    return owner, matches[0]


def inspect_member(entries, selector, root_digest, resolve, include_layout=False):
    matches = {}
    for path, file, pointer, scene in member_candidates(entries, selector):
        file_id, local_id = pointer['m_FileID'], pointer['m_PathID']
        if scene and not file_id and not local_id:
            if selector['kind'] == 'scene':
                matches[path, file.name, 0] = dict(asset=path, sourceType='Scene', name=PurePosixPath(path).stem,
                                                   serializedFile=file.name, pathId='0')
            continue
        if selector['kind'] != 'asset':
            continue
        owner, file = resolve(file, file_id) if file_id else (root_digest, file)
        if local_id not in file.objects:
            return dict(status='missing-member-object', asset=path, fileId=str(file_id), pathId=str(local_id))
        obj = file.objects[local_id]
        if selector.get('type') and selector['type'] != obj.type.name:
            continue
        name = obj.peek_name() or ''
        if selector.get('name') and name != selector['name']:
            continue
        row = dict(asset=path, sourceType=obj.type.name, name=name, serializedFile=file.name,
                   memberCarrierSha256=owner, pathId=str(local_id))
        matches[path, owner, file.name, local_id] = row, obj
    if len(matches) != 1:
        return dict(status='ambiguous-member' if matches else 'missing-member', matches=len(matches))
    match = next(iter(matches.values()))
    if selector['kind'] == 'scene':
        return dict(match, status='ready')
    row, obj = match
    row['subAssets'] = len(member_candidates(entries, {'asset': row['asset']})) > 1
    if obj.type.name == 'MonoBehaviour':
        pointer = obj.read(check_read=False).m_Script
        script_file = resolve(obj.assets_file, pointer.file_id)[1] if pointer.file_id else obj.assets_file
        script = script_file.objects.get(pointer.path_id)
        if not script or script.type.name != 'MonoScript':
            return dict(row, status='unresolved-member-script')
        definition = script.read()
        row['scriptType'] = '.'.join(filter(None, (definition.m_Namespace, definition.m_ClassName)))
        row['assembly'] = definition.m_AssemblyName.removesuffix('.dll')
        row['scriptNamespace'], row['scriptClass'] = definition.m_Namespace, definition.m_ClassName
        if include_layout and obj.serialized_type.node:
            row['fieldTree'] = compact_tree(obj.serialized_type.node)
    if obj.type.name == 'TextAsset':
        text = obj.read()
        payload = text.m_Script.encode('utf-8', 'surrogateescape') if isinstance(text.m_Script, str) else bytes(text.m_Script)
        row.update(name=text.m_Name, contentSha256=hashlib.sha256(payload).hexdigest(), contentBytes=len(payload))
        image = code_image(payload, text.m_Name)
        if image:
            row['codeImage'] = image
    if selector.get('inspectPrefabGraph'):
        from grea.recovery.unity.unity_resource_prefab import prefab_graph
        if obj.type.name != 'GameObject':
            raise ValueError('Expected prefab GameObject')
        row['prefabGraph'] = prefab_graph(obj, resolve, selector.get('textureCaches', []))
    return dict(row, status='ready')


def member_table(bundle):
    entries = []
    for file in bundle.assets:
        for obj in file.objects.values():
            if obj.type.name == 'AssetBundle':
                tree = obj.read_typetree()
                entries.extend((path, file, value['asset'], tree['m_IsStreamedSceneAssetBundle'])
                               for path, value in tree['m_Container'])
    return entries


def locate(job):
    """Find which pinned carriers list the requested asset paths. Unreadable carriers are reported, not guessed."""
    import UnityPy
    from grea.recovery.sources.unity_worker import PROVIDER_VERSION
    from grea.recovery.unity.unity_source_formats import load as read_bundle
    if UnityPy.__version__ != PROVIDER_VERSION:
        raise ValueError(f'Expected UnityPy {PROVIDER_VERSION}')
    tables, unreadable = {}, {}
    for carrier in job['carriers']:
        raw = Path(carrier['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != carrier['sha256']:
            raise RuntimeError('Changed staged bundle')
        try:
            tables[carrier['sha256']] = [row[0] for row in member_table(read_bundle(raw))]
        except (ValueError, KeyError, IndexError, EOFError, TypeError, NotImplementedError) as exc:
            unreadable[carrier['sha256']] = str(exc)[:400]
    return dict(located=locate_assets(tables, job['assets']), unreadable=unreadable)


def export_text(job):
    """Write original TextAsset payloads, each checked against the content digest its source catalog recorded."""
    import UnityPy
    from grea.recovery.sources.unity_worker import PROVIDER_VERSION
    from grea.recovery.unity.unity_source_formats import load as read_bundle
    if UnityPy.__version__ != PROVIDER_VERSION:
        raise ValueError(f'Expected UnityPy {PROVIDER_VERSION}')
    paths = {carrier['sha256']: Path(carrier['path']) for carrier in job['carriers']}

    @lru_cache(maxsize=3)
    def open_bundle(identity):
        raw = paths[identity].read_bytes()
        if hashlib.sha256(raw).hexdigest() != identity:
            raise RuntimeError('Changed staged bundle')
        return read_bundle(raw)

    written = 0
    for member in sorted(job['members'], key=lambda row: row['carrier']):
        files = [f for f in open_bundle(member['carrier']).assets if f.name == member['serializedFile']]
        obj = files[0].objects.get(int(member['pathId'])) if len(files) == 1 else None
        if obj is None or obj.type.name != 'TextAsset':
            raise ValueError('Source text member is not where its catalog recorded it: ' + member['output'])
        text = obj.read()
        payload = text.m_Script.encode('utf-8', 'surrogateescape') if isinstance(text.m_Script, str) else bytes(text.m_Script)
        if hashlib.sha256(payload).hexdigest() != member['contentSha256'] or text.m_Name != member['name']:
            raise ValueError('Source text member differs from its catalog: ' + member['output'])
        Path(member['output']).write_bytes(payload)
        written += 1
    return dict(written=written)


def run(job):
    import UnityPy
    from grea.recovery.sources.unity_worker import PROVIDER_VERSION
    from grea.recovery.unity.unity_source_formats import load as read_bundle
    if UnityPy.__version__ != PROVIDER_VERSION:
        raise ValueError(f'Expected UnityPy {PROVIDER_VERSION}')
    rows, native_types, files = {}, set(), defaultdict(set)
    paths = {group['sha256']: Path(group['path']) for group in job}

    @lru_cache(maxsize=3)
    def open_bundle(identity):
        raw = paths[identity].read_bytes()
        if hashlib.sha256(raw).hexdigest() != identity:
            raise RuntimeError('Changed staged bundle')
        return read_bundle(raw)

    unreadable = {}
    for identity in paths:
        try:
            assets = open_bundle(identity).assets
            if not assets:
                raise ValueError('No Unity serialized files in the pinned carrier')
        except (ValueError, KeyError, IndexError, EOFError, TypeError, NotImplementedError) as exc:
            unreadable[identity] = str(exc)[:400]
            continue
        for file in assets:
            files[file.name.casefold()].add(identity)
            native_types.update(obj.type.name for obj in file.objects.values())
    for group in job:
        if not group['routes']:
            continue
        try:
            if group['sha256'] in unreadable:
                raise ValueError(unreadable[group['sha256']])
            entries = member_table(open_bundle(group['sha256']))
        except (ValueError, KeyError, IndexError, EOFError, TypeError, NotImplementedError) as exc:
            for selector in group['routes']:
                rows[selector['key']] = dict(status='unreadable-member-table', detail=str(exc)[:400])
            continue
        for selector in group['routes']:
            allowed = set(selector['carrierScope'])
            def resolve(file, file_id):
                return pointer_owner(file, file_id, allowed, files, open_bundle)
            try:
                rows[selector['key']] = inspect_member(entries, selector, group['sha256'], resolve, group['includeLayout'])
            except UnresolvedPointer as exc:
                rows[selector['key']] = dict(status='unresolved-external-pointer', detail=str(exc))
            except (ValueError, KeyError, IndexError, EOFError, TypeError, NotImplementedError) as exc:
                rows[selector['key']] = dict(status='unreadable-member', detail=str(exc)[:400])
    return dict(members=rows, nativeTypes=sorted(native_types))


if __name__ == '__main__':
    job_path, output_path = map(Path, sys.argv[1:])
    request = json.loads(job_path.read_bytes())
    if isinstance(request, dict):
        result = locate(request['locate']) if 'locate' in request else export_text(request['exportText'])
    else:
        result = run(request)
    output_path.write_text(json.dumps(result, ensure_ascii=True), encoding='utf-8', newline="\n")
