"""Resolve portable compiler inputs for a Unity project from a closed WASM replay."""
import json
import re
from pathlib import Path

from grea.recovery.code.wasm.unity_method_overlay import owner_names
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
from grea.kernel.io import inside, read, safe, sha
from grea.kernel.managed_metadata import inspect_managed
from grea.recovery.code.wasm.corpus_replay import file_pin, hash_file, hash_value, read_spec


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verified(base, pin):
    file_pin(pin)
    path = safe(base / pin['path'])
    require(hash_file(path) == pin['sha256'], 'Pinned input changed: ' + str(path))
    return path


def sources_in(directory, prefix):
    if not directory.exists():
        return {}
    return {prefix + file.relative_to(directory).as_posix(): hash_file(safe(file))
            for file in sorted(directory.rglob('*.cs'))}


def replay_inputs(base, spec):
    receipt = verified(base, spec['replay'])
    root = receipt.parent
    replay = read_spec(receipt, spec['replay']['sha256'])
    require(replay['status'] == 'ok' and replay['remainingErrors'] == 0 and not replay['missingAssemblies'],
            'A closed, successful candidate corpus replay is required')
    kit = verified(base, spec['inputs'])
    require(spec['inputs']['sha256'] == replay['inputSha256'], 'Different replay input kit')
    lock = read_spec(kit, replay['inputSha256'])
    export = read_spec(inside(kit.parent, lock['exportRequest']['path']), lock['exportRequest']['sha256'])
    source = read_spec(inside(kit.parent, export['sourceRequest']['path']), export['sourceRequest']['sha256'])
    metadata = source['metadata']['sha256']
    require(hash_value([metadata, export['scope']]) == replay['scopeIdentity'], 'Source scope differs from replay')

    corpus = sources_in(root/'Corpus/Candidates', 'Candidates/')
    require(hash_value(corpus) == replay['candidatesSha256'], 'Recovered candidate source set differs')
    generated = sources_in(root/'Compilation/DeclarationClosure', 'DeclarationClosure/')
    support = sources_in(root/'Support', 'Support/')
    logical = {'Corpus/' + key: value for key, value in corpus.items()}
    logical.update(support)
    logical.update(generated)
    require(hash_value(sorted(logical.items())) == replay['compileSources']['portableSha256'],
            'Compiler source closure differs from replay')

    directories = {}
    for row in replay['binaries']:
        name = row['name']
        directory = re.sub(r'[^A-Za-z0-9_-]', '_', name)
        require(directory not in directories, 'Ambiguous generated declaration directory: ' + directory)
        directories[directory] = name
    groups = {}
    shared = []
    for path, digest in logical.items():
        parts = Path(path).parts
        if parts[0] == 'Corpus':
            group, rel = parts[2], Path(*parts[3:])
            item = (rel, inside(root, path), digest)
            if group == 'GreaRuntime':
                shared.append(item)
                continue
        elif parts[0] == 'DeclarationClosure':
            group = directories[parts[1]]
            item = (Path('DeclarationClosure', *parts[2:]), inside(root/'Compilation', path), digest)
        else:
            group = parts[1]
            item = (Path('Support', *parts[2:]), inside(root, path), digest)
        groups.setdefault(group, []).append(item)
    return root, kit.parent, lock, replay, source['metadata'], groups, shared


def source_methods(root, replay, kit, metadata_pin, scripts):
    """Credit a named entry only when its original owner and concrete WASM fragment agree."""
    pin = replay['methods']
    ledger = inside(root, pin['path'])
    wanted = {(s['assembly'], 'Candidates/' + s['assembly'] + '/' + s['type'].replace('.', '/') + '.cs', name): s['type']
              for s in scripts for name in s['methods']}
    matches = []
    require(hash_file(ledger) == pin['sha256'], 'Method ledger changed')
    with ledger.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            key = (row['assembly'], row['candidate'], row['name'])
            if key in wanted:
                matches.append((key, row))
    md = _metadata_v29(read(verified(kit, metadata_pin), max_bytes=256*1024**2))
    names = owner_names(md['types'], {r['typeIndex'] for _,r in matches})
    proof = {}
    for key, row in matches:
        index = row['metadataMethodIndex']
        owner = '.'.join(filter(None, names[row['typeIndex']]))
        if owner != wanted[key]:
            continue  # Nested compiled types share their outer source file.
        require(0 <= index < len(md['methods']), 'Invalid original method index')
        method = md['methods'][index]
        require(key not in proof and method['declaringType'] == row['typeIndex'] and method['name'] == row['name']
                and method['token'] == row['token'] and row['status'] in ('matched_nonempty','matched_original_noop')
                and row['sourceBody'] and row['fragmentSha256'], 'Missing or ambiguous recovered body: ' + owner + '.' + row['name'])
        proof[key] = dict(type=owner, **{k:row[k] for k in ('assembly','name','metadataMethodIndex','typeIndex','sourceBody',
                                                           'token','status','fragmentSha256')})
    require(proof.keys() == wanted.keys(), 'A requested entry has no matching recovered method')
    return [proof[key] for key in sorted(proof)]


def assembly_files(root, kit, lock, replay, source_groups, runtime_names):
    emitted = {r['name']: r for r in replay['binaries']}
    require(set(source_groups) <= set(emitted), 'Requested source assembly missing from compiler output')
    refs = {Path(r['path']).stem: r for r in lock['compilation']['references']}
    require(len(runtime_names) == len(set(runtime_names)) and set(runtime_names) <= refs.keys()
            and not set(runtime_names) & emitted.keys(), 'Runtime providers must be distinct pinned target references')
    binaries = {}
    for name, row in emitted.items():
        if name in source_groups:
            continue
        p = inside(root, row['path'])
        binaries[name] = (p, row['sha256'], 'declarations' if row['closureOnly'] else 'recovered')
    for name in runtime_names:
        row = refs[name]
        binaries[name] = (inside(kit, row['path']), row['sha256'], 'target-reference')
    surfaces = {r['assembly']: r for r in replay.get('providerSurfaces', [])}
    for name, (path, digest, _) in binaries.items():
        data = read(path, max_bytes=64*1024**2)
        info = inspect_managed(data)
        require(sha(data) == digest and info['name'] == name, 'Managed assembly name or content differs: ' + name)
        if name in surfaces:
            require(set(surfaces[name]['types']) <= set(info['publicTypes']),
                    'Runtime provider lacks the reviewed public API: ' + name)
    return binaries
