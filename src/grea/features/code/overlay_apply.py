"""Apply a reviewed Unity method overlay to an owned project (code use case).

Recovery proves each replacement from source evidence (``grea.recovery.code.wasm.unity_method_overlay``)
and validators; this module re-derives every fingerprint, observes the Editor lock through
``grea.development.adoption`` and only then writes scripts, metadata and native signatures.
"""
import argparse
import json
import re
from pathlib import Path

from grea.recovery.code.wasm.unity_method_overlay import digest, native_signature, owner_names, pinned, source_evidence, translate_method, validate_reviewed_corrections
from grea.recovery.unity.unity_visual_repair import replace_file, write_owned


def write_native_signatures(project, methods):
    """Extend an immutable baseline without replacing a previous batch's expectations."""
    baseline = project / 'expected-method-signatures.json'
    folder = project / 'expected-method-signatures.d'
    by_key = {}
    additions = {}
    if not baseline.exists() and any(folder.glob('*.json')):
        raise ValueError(f'Missing baseline for existing native signatures: {baseline}')
    if baseline.exists():
        records = json.loads(baseline.read_text())['methods']
        if not records:
            raise ValueError(f'Empty native signature baseline: {baseline}')
        for record in records:
            key = (record['scriptGuid'], record['index'])
            if key in by_key and record != by_key[key]:
                raise ValueError(f'Conflicting baseline overload: {key}')
            by_key[key] = record
    for record in methods:
        key = (record['scriptGuid'], record['index'])
        if key in by_key:
            if record != by_key[key]:
                raise ValueError(f'Conflicting compiled overload: {key}')
            continue
        by_key[key] = record
        item = folder / f'{key[0]}-{key[1]}.json'
        data = json.dumps(dict(methods=[record]), indent=2).encode()
        if item.exists() and item.read_bytes() != data:
            raise ValueError(f'Conflicting generated asset: {item}')
        additions[item] = data

    if not baseline.exists():
        write_owned(baseline, json.dumps(dict(methods=list(by_key.values())), indent=2).encode())
    else:
        for path, data in additions.items():
            write_owned(path, data)


def apply(project, manifest, *, native_signatures=False):
    from grea.development.adoption import native_lock  # looked up per call (tests patch it)
    project, manifest = Path(project).resolve(), Path(manifest).resolve()
    native_lock(project)
    spec = json.loads(manifest.read_text())
    if not spec['scripts'] and not spec.get('companions'):
        raise ValueError('Expected reviewed scripts or pinned runtime support')
    base = manifest.parent
    validate_reviewed_corrections(base, spec.get('reviewedCorrections', []), spec['scripts'])
    support_types = [t for row in spec.get('companions', []) for t in row.get('sourceTypes', [])]
    indices = {t['typeIndex'] for t in support_types} | {row['typeIndex']for row in spec['scripts']} | {method.get('typeIndex',row['typeIndex']) for row in spec['scripts'] for method in row['methods']}
    metadata, declared, fields, functions = source_evidence(base, spec, indices)
    declaration_dump = pinned(base / spec['dump']['path'], spec['dump']['sha256']).decode('utf-8-sig')
    changes = {}
    creation_meta = {}
    for row in spec['scripts']:
        target = (project / row['asset']).resolve()
        shared_source = row.get('sharedSource', False)
        if type(shared_source) is not bool or shared_source and (row.get('create') or not row.get('before')):
            raise ValueError('Shared source requires an existing pinned owner file')
        if (not target.is_relative_to(project / 'Assets') or target.suffix != '.cs' or target in changes
                or not shared_source and re.sub(r'`[0-9]+', '', row['type'].split('.')[-1]) != target.stem):
            raise ValueError(f'Invalid or duplicate script path: {target}')
        meta_path = Path(str(target) + '.meta')
        create = row.get('create', False)
        if type(create) is not bool or create and row.get('before') is not None:
            raise ValueError('New source scripts require create=true and before=null')
        if create:
            if any(p.is_symlink() for p in (project / row['asset'], *(project / row['asset']).parents)):
                raise ValueError('Symbolic source creation path')
            meta_bytes = pinned(base / row['metaTranslation'], row['metaSha256'])
            meta = meta_bytes.decode('utf-8')
            if meta_path.exists() and meta_path.read_bytes() != meta_bytes:
                raise ValueError('New source script metadata is occupied')
            if target.exists() and digest(target.read_bytes()) != row['after']:
                raise ValueError('New source script destination is occupied')
            creation_meta[meta_path] = meta_bytes
        else:
            if not target.is_file():
                raise ValueError('Existing source script is absent; explicit creation is required')
            meta = meta_path.read_text()
        if not re.fullmatch(r'[0-9a-f]{32}',row['guid']) or not re.search(r'^guid: '+re.escape(row['guid'])+r'$', meta, re.M):
            raise ValueError(f'Component GUID mismatch: {target}')
        replacement = pinned(base / row['translation'], row.get('templateSha256',row['after']))
        before = digest(target.read_bytes()) if target.exists() else None
        if before not in (row['before'], row['after']):
            raise ValueError(f'Component source has changed: {target}')
        if shared_source:
            from grea.recovery.code.wasm.method_type_owners import ordinary_types
            old_owners = ordinary_types(target.read_bytes())
            new_owners = ordinary_types(replacement)
            owners = {row['type']} | {m.get('type', row['type']) for m in row['methods']}
            if not owners <= old_owners or old_owners != new_owners:
                raise ValueError('Shared source must retain its proven ordinary owner declarations')
        from grea.recovery.code.wasm.method_declarations import validate as validate_abstract
        validate_abstract(metadata, declaration_dump, row)
        if not row['methods'] and not row.get('abstractDeclarations'):
            raise ValueError(f'No reviewed methods for {target}')
        for method in row['methods']:
            replacement = translate_method(method, row, metadata, declared, fields, functions, replacement)
        if digest(replacement)!=row['after']:
            raise ValueError(f'Reconstructed script fingerprint mismatch: {target}')
        changes[target] = (before, replacement)
    # Declaration companions carry original type identities, but no recovered-method credit.
    from grea.recovery.code.wasm.method_type_owners import ordinary_types
    for companion in spec.get('companions', []):
        source_types = companion.get('sourceTypes', [])
        if source_types:
            names = owner_names(metadata['types'], [t['typeIndex'] for t in source_types])
            actual = ordinary_types(pinned(base / companion['translation'], companion['after']))
            if any('.'.join(x for x in names[t['typeIndex']] if x) != t['type'] for t in source_types) or actual != {t['type'] for t in source_types}:
                raise ValueError('Declaration companion differs from original source type identity')
    assembly_owners = spec['scripts'] + [dict(t, asset=c['asset'], methods=[], create=not (project/c['asset']).exists()) for c in spec.get('companions', []) for t in c.get('sourceTypes', [])]
    from grea.recovery.code.wasm.method_assemblies import validate as validate_assemblies
    assembly_changes, assembly_meta = validate_assemblies(
        project, base, spec.get('assemblyDefinitions', []), assembly_owners,
        pinned(base / spec['dump']['path'], spec['dump']['sha256']).decode('utf-8-sig'))
    creation_meta.update(assembly_meta)
    if creation_meta:
        owners = {}
        for path, content in creation_meta.items():
            guid = re.search(rb'^guid: ([a-f0-9]{32})\r?$', content, re.M)[1].decode()
            if guid in owners:
                raise ValueError('Duplicate new source GUID')
            owners[guid] = path
        for path in (project / 'Assets').rglob('*.meta'):
            match = re.search(rb'^guid: ([a-f0-9]{32})\r?$', path.read_bytes(), re.M)
            if match and match[1].decode() in owners and owners[match[1].decode()] != path:
                raise ValueError('New source GUID already belongs to another asset')
    from grea.recovery.code.wasm.method_companions import validate as validate_companions
    companions = validate_companions(project, base, spec.get('companions', []), changes)
    from grea.recovery.code.wasm.method_type_owners import validate as validate_type_owners
    validate_type_owners(project, assembly_owners,
                         {**{path: content for path, (_, content) in changes.items()}, **companions},
                         assembly_changes)
    companion_revisions = {project / row['asset']: row['before']
                           for row in spec.get('companions', []) if 'before' in row}
    for path, content in creation_meta.items():
        guid = re.search(rb'^guid: ([a-f0-9]{32})\r?$', content, re.M)[1].decode()
        if any(row['guid']==guid for row in spec.get('companions', [])):
            raise ValueError('New source GUID collides with runtime support')
    # Source/metadata and project-wide GUID checks may take minutes. An Editor
    # opened meanwhile must be rejected before signatures or source are written.
    # This observes Editor state; it is not an OS lock or an atomic transaction.
    native_lock(project)
    if native_signatures:
        methods = [native_signature(script, method, normalize_generics='genericInstance' in method)
                   for script in spec['scripts'] for method in script['methods']+script.get('abstractDeclarations',[])]
        write_native_signatures(project, methods)
    for target, (before, replacement) in {**changes, **assembly_changes}.items():
        current = digest(target.read_bytes()) if target.exists() else None
        if current == digest(replacement):
            continue
        if current != before:
            raise ValueError(f'Concurrent edit: {target}')
        if current is None:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(replacement)
        else:
            replace_file(target, replacement)
    for target, data in {**creation_meta, **companions}.items():
        if target.exists():
            if target.read_bytes() != data:
                if target not in companion_revisions or digest(target.read_bytes()) != companion_revisions[target]:
                    raise ValueError(f'Concurrent runtime support edit: {target}')
                replace_file(target, data)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(data)
    result = {'scripts': len(changes), 'methods': sum(len(s['methods']) for s in spec['scripts'])}
    abstract_count=sum(len(s.get('abstractDeclarations',[]))for s in spec['scripts'])
    if abstract_count:result['abstractDeclarations']=abstract_count
    if companions:
        result['runtimeSupportFiles'] = len(spec['companions'])
    if assembly_changes:
        result['assemblyDefinitions'] = len(assembly_changes)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--native-signatures', action='store_true')
    args = parser.parse_args()
    print(json.dumps(apply(args.project, args.manifest, native_signatures=args.native_signatures)))


if __name__ == '__main__':
    main()
