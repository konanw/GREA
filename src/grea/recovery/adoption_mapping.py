"""Reconcile source mappings with current native GUIDs without guessing by name.

A GUID match with changed bytes preserves identity, not prior acceptance. Duplicate
GUIDs stay ambiguous even when one path matches a historical destination.
"""
from collections import Counter, defaultdict
from pathlib import Path
import re
from grea.recovery.evidence.file_census import digest

GUID = re.compile(r'^guid:\s*([0-9a-f]{32})\s*$', re.M)


def reconcile(project, mappings):
    project = Path(project).resolve()
    assets = project/'Assets'
    if not assets.is_dir():
        raise ValueError('Unity Assets directory is required')
    index = defaultdict(list)
    for meta in sorted(assets.rglob('*.meta')):
        if meta.is_symlink() or any(p.is_symlink() for p in meta.parents if p.is_relative_to(assets)):
            raise ValueError('Symlink in Assets: '+str(meta))
        target = meta.with_suffix('')
        if target.is_symlink():
            raise ValueError('Symlink asset: '+str(target))
        if not target.is_file():
            continue
        match = GUID.search(meta.read_text(encoding='utf-8'))
        if match:
            index[match[1]].append(target)
    cache = {}
    rows = []
    for row in mappings:
        source, guid, expected = row.get('sourceId'), row.get('guid'), row.get('sha256')
        if not isinstance(source, str) or not source or not re.fullmatch('[0-9a-f]{32}', guid or ''):
            raise ValueError('Every mapping requires sourceId and native GUID')
        if expected is not None and not re.fullmatch('[0-9a-f]{64}', expected):
            raise ValueError('Invalid historical asset hash')
        matches = index.get(guid, [])
        status = 'missing_guid' if not matches else 'ambiguous_guid' if len(matches)>1 else 'identity_only'
        actual = None
        if len(matches)==1:
            p=matches[0]
            if p not in cache:
                before=p.stat(); cache[p]=digest(p); after=p.stat()
                if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                    raise ValueError('Asset changed during mapping: '+str(p))
            actual=cache[p]
            if expected is not None:
                status='same_bytes' if actual==expected else 'changed_bytes'
        rows.append(dict(row, status=status, currentPaths=[p.relative_to(project).as_posix() for p in matches],
                         currentSha256=actual, nativeValidation='not_run', semanticValidation='not_run'))
    return dict(schemaVersion=1, counts=dict(Counter(r['status']for r in rows)), mappings=rows,
                limitations=['GUID/hash association is not runtime or semantic acceptance.',
                             'Unmapped sources must remain in the caller source denominator.'])


def method_owners(raw, graph, modules, target_types):
    """Use enclosing, hash-verified module ranges; never nearest RF registration.

    A source method outside a registered range stays unowned. Matching target type
    names are navigation candidates only, not recovered-method assertions.
    """
    import hashlib
    h=lambda value:hashlib.sha256(value).hexdigest()
    source_hash=h(raw)
    if graph.get('source',{}).get('sha256')!=source_hash:
        raise ValueError('Graph source changed')
    verified=[]
    for module in modules:
        a,b=module['source_bytes']['start'],module['source_bytes']['end']
        if not 0<=a<b<=len(raw) or h(raw[a:b])!=module['sha256']:
            raise ValueError('Module span or hash changed')
        verified.append((a,b,module))
    rows=[]
    for method in graph['methods']:
        a,b=method['sourceBytes']['start'],method['sourceBytes']['end']
        if not 0<=a<b<=len(raw) or h(raw[a:b])!=method['sourceSha256']:
            raise ValueError('Method span or hash changed')
        enclosed=[m for start,end,m in verified if start<=a and b<=end]
        owner=enclosed[0] if len(enclosed)==1 else None
        name=owner['name'] if owner else ''
        targets=target_types.get(name,[]) if name else []
        rows.append(dict(sourceMethodId=method['id'],sourceSha256=source_hash,methodSha256=method['sourceSha256'],
                         sourceBytes=method['sourceBytes'],method=method['name'],module=name,
                         moduleIdentity=owner.get('sourceId',owner.get('candidate_id')) if owner else None,
                         ownership='verified_module_range' if owner else 'ambiguous_module_range' if enclosed else 'outside_registered_modules',
                         targetTypeCandidates=targets,methodImplementation='not_verified'))
    return rows


def untrimmed_replacements(mappings, missing_guids):
    """Suggest replacements only for removed @original sprites of identical bytes.

    Same source frame AND historical/current content hashes are required. Native
    sprite geometry and the exact serialized consumer still need verification.
    """
    by_guid = defaultdict(list)
    by_source = defaultdict(list)
    for row in mappings:
        by_guid[row['guid']].append(row)
        by_source[row['sourceId']].append(row)
    results = []
    for guid in sorted(set(missing_guids)):
        old = by_guid.get(guid, [])
        if len(old) != 1 or old[0]['status'] != 'missing_guid':
            continue
        old = old[0]
        if not old['sourceId'].endswith('@original') or not old.get('sha256'):
            continue
        candidates = [r for r in by_source[old['sourceId'].removesuffix('@original')]
                      if r['status'] in ('same_bytes', 'changed_bytes', 'identity_only')
                      and len(r['currentPaths']) == 1 and r.get('currentSha256') == old['sha256']]
        if len(candidates) == 1:
            results.append(dict(missingGuid=guid, sourceId=old['sourceId'], replacement=candidates[0],
                                contentSha256=old['sha256'], nativeGeometry='not_verified', applied=False))
    return results


def catalog_links(catalog, mappings, aliases, sprite_frames):
    """Keep the source denominator and distinguish adopted objects from derivatives.

    Alias edges must come from decoded source metadata, never name similarity.
    A texture's exported frame is a derivative link, not full texture recovery.
    """
    by_source = defaultdict(list)
    known = {row['sourceId'] for row in catalog}
    for row in mappings:
        source = row['sourceId']
        for key in (source, source.split('#')[0], source.split('@')[0].split('#')[0]):
            if key in known:
                by_source[key].append(row)
                break

    def resolve(source):
        trail = []
        while source in aliases:
            if source in trail:
                raise ValueError('Source alias cycle: ' + source)
            trail.append(source)
            source = aliases[source]
        return source, trail

    derivatives = defaultdict(list)
    for frame in sprite_frames:
        texture, _ = resolve(frame['textureRef'])
        derivatives[texture].append(frame['sourceId'])
    rows = []
    for item in catalog:
        source = item['sourceId']
        canonical, trail = resolve(source)
        evidence = by_source[source] + (by_source[canonical] if canonical != source else [])
        paths = sorted({p for r in evidence for p in r['currentPaths']})
        derived = []
        for frame in derivatives[canonical]:
            frame_key, _ = resolve(frame)
            targets = sorted({p for r in by_source[frame_key] for p in r['currentPaths']})
            if targets:
                derived.append(dict(sourceFrame=frame, currentPaths=targets))
        rows.append(dict(item, canonicalSourceId=canonical, aliasChain=trail,
                         currentPaths=paths, mappingEvidence=evidence, derivedSprites=derived,
                         status='current_target_located' if paths else 'derived_sprites_only' if derived else 'unmapped',
                         nativeValidation='not_run', semanticValidation='not_run'))
    return rows
