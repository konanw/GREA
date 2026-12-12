"""Assemble frozen recovered code into the original script slots, retaining asset and scene identity."""
import shutil
from pathlib import Path

from grea.kernel.io import inside, read, sha
from grea.kernel.managed_metadata import inspect_managed
from grea.recovery.code.wasm.corpus_closure import PREDEFINED_ASSEMBLIES
from grea.recovery.code.wasm.corpus_replay import hash_file
from grea.recovery.layout.standard import find_analysis
from grea.recovery.unity.unity_field_scripts import guid
from grea.recovery.unity.unity_native import document
from grea.recovery.unity.unity_replay_sources import require


def batch_resources(project, model_source, resource):
    """Containers of an export-scope-all conversion: its code model is bound to the batch input ledger."""
    ledger = find_analysis(project, 'all-inputs.json')
    if model_source == resource or not ledger.is_file() or hash_file(ledger) != model_source:
        return {resource}
    files = {row['sha256'] for row in document(ledger)['files']}
    require(resource in files, 'Batch input ledger does not list the project source')
    return files


def known_scripts(project, resource, metadata):
    fields = document(find_analysis(project, 'unity-field-scripts.json'))['generatedHashes']
    schemas = document(find_analysis(project, 'unity-code-quarantine.json'))['schemaApplied']
    model = document(find_analysis(project, 'unity-code-model.json'))
    resources = batch_resources(project, model['sourceSha256'], resource)
    require(model['sourceSha256'] == resource or len(resources) > 1, 'Code model is bound to a different Unity source')
    # A stripped script provides a bridge between the archive and IL2CPP metadata, even after relocation.
    origins = [i.get('schemaEvidence', {}).get('provenance', {})
               for r in [*model['classes'], *schemas] for i in r.get('instances', r.get('sourceInstances', []))]
    require(any(p.get('resourceSha256') in resources and p.get('declarationId', '').split('/')[0] == metadata
                for p in origins), 'No candidate layout binds this source archive to the replay metadata')
    moves = {r['source']: r['target'] for r in document(find_analysis(project, 'unity-relocation.json'))['moves']}
    return {moves.get(k, k): v for k, v in {**{r['path']: r['sha256'] for r in schemas}, **fields}.items()}


def asset_path(project, relative):
    require(isinstance(relative, str) and relative.startswith('Assets/') and '\\' not in relative
            and not set(relative.split('/')) & {'', '.', '..'}, 'Canonical Assets path required')
    return inside(project, relative)


def put(project, target, source, digest):
    require(not target.exists() and not Path(str(target)+'.meta').exists(),
            'Occupied recovered asset destination: ' + str(target.relative_to(project)))
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    require(hash_file(target) == digest, 'Source changed while copying: ' + str(source))


def assembly_root(project, name, relative):
    root = asset_path(project, relative)
    require(root.is_dir(), 'Original script assembly root is missing: ' + relative)
    defs = list(root.glob('*.asmdef'))
    if name in PREDEFINED_ASSEMBLIES:
        ancestors = [p for p in root.parents if p.is_relative_to(project/'Assets')]
        require(not any(list(p.glob('*.asmdef')) or list(p.glob('*.asmref')) for p in ancestors),
                'Predefined source root is inside another assembly: ' + relative)
        require(not defs, 'Predefined Unity assembly cannot own an asmdef')
    else:
        require(len(defs) == 1 and document(defs[0])['name'] == name, 'Original asmdef name differs: ' + name)
    require(not any(f.parent != root for f in root.rglob('*.asmdef')) and not list(root.rglob('*.asmref')),
            'Nested or redirected assembly root requires a separate projection: ' + relative)
    return root


def add_sources(project, spec, known, groups, shared):
    bindings = {}
    for row in spec['bindings']:
        require(isinstance(row, dict) and set(row) in ({'path','type','methods'}, {'path','type','methods','members'})
                and row['path'] not in bindings and isinstance(row['methods'], list) and row['methods']
                and all(isinstance(m, str) and m for m in row['methods']), 'Expected distinct bound scripts and methods')
        if 'members' in row:
            require(isinstance(row['members'], list) and row['members'] and all(isinstance(k,str) and k for k in row['members']),
                    'Expected nonempty exact member selectors')
            selected_methods = {selector.split('(', 1)[0] for selector in row['members'] if '(' in selector}
            require(set(row['methods']) <= selected_methods, 'Required method absent from member selection')
        bindings[row['path']] = row
    require(bindings, 'At least one scene-bound script is required')
    source_roots = spec['sourceRoots']
    require(isinstance(source_roots, dict) and source_roots and len(set(source_roots.values())) == len(source_roots),
            'Expected distinct source assembly roots')
    jobs, native, retained, written = [], [], [], set()
    for group, relative in sorted(source_roots.items()):
        root = assembly_root(project, group, relative)
        require(group in groups, 'No compiled source for ' + group)
        # DeclarationClosure writes namespace-qualified names into a flat folder. Match the
        # assembly and qualified type before allocating a second script with its own GUID.
        declarations = {'.'.join(Path(path).relative_to(relative).with_suffix('').parts) + '.cs': path
                        for path in known if Path(path).is_relative_to(relative) and path.endswith('.cs')}
        for rel, src, digest in groups[group] + [(Path('GreaRuntime')/p, s, d) for p,s,d in shared]:
            existing = declarations.get(rel.name) if rel.parts[0] == 'DeclarationClosure' else None
            if existing:
                require(hash_file(inside(project, existing)) == known[existing],
                        'Original declaration changed: ' + existing)
                retained.append(existing)
                continue
            dest = inside(root, rel.as_posix())
            path = dest.relative_to(project).as_posix()
            require(path.casefold() not in written, 'Duplicate compiler source destination: ' + path)
            written.add(path.casefold())
            if not dest.exists():
                require(path not in bindings, 'Original component missing: ' + path)
                put(project, dest, src, digest)
                continue
            require(known.get(path) == hash_file(dest), 'Occupied source is not an original generated declaration: ' + path)
            row = bindings.get(path)
            if not row:
                retained.append(path)
                continue
            require(rel == Path(*row['type'].split('.')).with_suffix('.cs'), 'Owner type does not match its source path: ' + path)
            native.append(dict(path=path, type=row['type'], assembly=group, methods=row['methods'],
                               guid=guid(Path(str(dest)+'.meta'))))
            if 'members' in row:
                require(hash_file(src) == digest, 'Member source changed')
                jobs.append(dict(source=str(src), sha256=digest, destination=str(dest), type=row['type'], members=row['members']))
            else:
                shutil.copyfile(src, dest)
                require(hash_file(dest) == digest, 'Component source changed while copying')
    require({s['path'] for s in native} == bindings.keys(), 'Some requested script has no recovered owner')
    return jobs, native, retained


def add_libraries(project, binaries, provider_patches=None):
    assets = project/'Assets'
    existing = {}
    for f in assets.rglob('*.dll'):
        try:
            name = inspect_managed(read(f, max_bytes=64*1024**2))['name']
        except ValueError as error:
            if str(error) == 'PE has no CLI header':
                continue  # Native Windows plugins can coexist with managed providers.
            raise
        require(name not in existing, 'Duplicate managed library: ' + name)
        existing[name] = f
    asmdefs = {document(p)['name'] for p in assets.rglob('*.asmdef')}
    installed = []
    provider_patches = provider_patches or {}
    for name, (source, digest, kind) in sorted(binaries.items()):
        require(name not in asmdefs and name not in PREDEFINED_ASSEMBLIES, 'Source and binary assembly overlap: ' + name)
        dest = existing.get(name)
        patch = provider_patches.get(name)
        if patch:
            data, receipt = patch
            require(kind == 'target-reference' and receipt['inputSha256'] == digest,
                    'Provider patch must match the pinned target reference: ' + name)
            digest = receipt['outputSha256']
            current = None
            if dest:
                dest = inside(project, dest.relative_to(project).as_posix())
                meta = inside(project, dest.relative_to(project).as_posix() + '.meta')
                require(meta.is_file(), 'Existing provider DLL requires its original .meta: ' + name)
                receipt = dict(receipt, preservedMetaGuid=guid(meta), preservedMetaSha256=sha(read(meta)))
                current = hash_file(dest)
                require(current in (receipt['inputSha256'], digest),
                        'Different managed library already owns ' + name)
            else:
                dest = inside(assets/'GreaRecoveredRuntime/Plugins', name + '.dll')
                require(not dest.exists() and not Path(str(dest) + '.meta').exists(),
                        'Occupied recovered asset destination: ' + str(dest.relative_to(project)))
                dest.parent.mkdir(parents=True, exist_ok=True)
            if current != digest:
                dest.write_bytes(data)
                require(hash_file(dest) == digest, 'Provider patch write differs: ' + name)
        elif dest:
            require(hash_file(dest) == digest, 'Different managed library already owns ' + name)
        else:
            dest = inside(assets/'GreaRecoveredRuntime/Plugins', name + '.dll')
            put(project, dest, source, digest)
        row = dict(name=name, path=dest.relative_to(project).as_posix(), sha256=digest, kind=kind)
        if patch:
            row['patch'] = receipt
        installed.append(row)
    return installed


def compare_bindings(before, after, scripts, version):
    require(before['version'] == after['version'] == version and before['scenes'] == after['scenes']
            and any(s['enabled'] and s['path'] for s in after['scenes']), 'Default scene order or native target changed')
    def indexed(rows, keys):
        index = {tuple(row[k] for k in keys): row for row in rows}
        require(len(index) == len(rows), 'Duplicate native readback identity')
        return index
    old_scripts = indexed(before['scripts'], ['path'])
    new_scripts = indexed(after['scripts'], ['path'])
    require(old_scripts.keys() == new_scripts.keys() == {(s['path'],) for s in scripts}, 'Incomplete native script set')
    for s in scripts:
        old, new = old_scripts[s['path'],], new_scripts[s['path'],]
        require(all(old[k] == new[k] == s[k] for k in ('type','assembly','guid')) and
                old['localId'] == new['localId'] and set(s['methods']) <= set(new['methods']),
                'Bound MonoScript identity or selected methods differ: ' + s['path'])
    keys = ['scene','identity','script']
    old, new = indexed(before['instances'], keys), indexed(after['instances'], keys)
    require(old.keys() == new.keys() and {key[2] for key in new} == {s['path'] for s in scripts},
            'Original enabled-scene component instances are missing or changed')
    for key, original in old.items():
        fields = indexed(new[key]['fields'], ['path'])
        require(all(fields.get((f['path'],)) == f for f in original['fields']),
                'Serialized field or object reference changed: ' + str(key))
    return dict(scenes=after['scenes'], scripts=after['scripts'], instances=len(new),
                preservedProperties=sum(len(row['fields']) for row in old.values()))
