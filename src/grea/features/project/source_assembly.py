"""Project every assembly of a closed WASM replay as editable sources into a converted Unity project.

`assemble-unity-runtime` binds a few scene scripts and ships the other assemblies as compiled plugins. A full
refactor project needs every recovered assembly as source, in its own assembly definition, and every recovered
MonoBehaviour or ScriptableObject at the identity (script GUID) the converted assets already reference. The
conversion quarantines those original script slots with their `.meta` files; this projection puts each
recovered source back at the slot of the same assembly and relative path, so Prefab, scene and asset
references bind without remapping.

Inputs stay frozen: the converted project is sealed by its recovery manifest and the replay is a closed,
successful compilation. Every write is recorded; the parent's own files change only where a generated
field-schema declaration is replaced by its recovered source, where a reviewed root is superseded by a
provider, and in the single PlayerSettings unsafe-code switch a predefined assembly requires.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from grea.development.rewrite.workspace import clone
from grea.kernel.io import inside, new_output, safe, write_json
from grea.recovery.code.wasm.corpus_replay import hash_file, read_spec
from grea.recovery.code.wasm.corpus_closure import PREDEFINED_ASSEMBLIES
from grea.recovery.layout.standard import find_analysis
from grea.recovery.unity.provider_patches import prepare_provider_patches
from grea.recovery.unity.unity_native import document, owned
from grea.recovery.unity.unity_project_runtime import add_libraries, known_scripts
from grea.recovery.unity.unity_replay_sources import assembly_files, replay_inputs, require
from grea.features.project.third_party_scripts import remap_third_party
from grea.kernel.unity_version import require_project

KEYS = {'schemaVersion', 'project', 'manifestSha256', 'inputs', 'replay', 'scriptsRoot', 'providers', 'replacedRoots'}
QUARANTINE_PREFIX = 'Assets/Scripts/'
SUPERSEDED = 'SourceRecovery/Code/ReplacedByProvider'
UNSAFE = re.compile(rb'^(  allowUnsafeCode: )([01])(\r?)$', re.M)


def canonical(relative, prefix='Assets/'):
    require(isinstance(relative, str) and relative.startswith(prefix) and '\\' not in relative
            and not set(relative.split('/')) & {'', '.', '..'}, 'Canonical project path required: ' + str(relative))
    return relative


def quarantined_slots(project):
    """Original script source path (Assets/Scripts/<assembly>/...) -> preserved `.meta` of that slot."""
    report = document(find_analysis(project, 'unity-code-quarantine.json'))
    slots = {}
    for row in report['providerCode']:
        source = row['source']
        if not source.startswith(QUARANTINE_PREFIX) or not source.endswith('.cs'):
            continue
        meta = inside(project, row['preserved'] + '.meta')
        if meta.is_file():
            require(source not in slots, 'Ambiguous quarantined script slot: ' + source)
            slots[source] = meta
    return slots


def source_slot(slots, assembly, relative):
    return slots.get(QUARANTINE_PREFIX + assembly + '/' + relative)


def scripts_root_of(project, requested):
    """The converted layout must have relocated original scripts below the requested root."""
    requested = canonical(requested.rstrip('/') if isinstance(requested, str) else requested)
    moves = document(find_analysis(project, 'unity-relocation.json'))['moves']
    roots = {m['target'][:len(m['target'])-len(m['source'])+len(QUARANTINE_PREFIX)]
             for m in moves if m.get('kind') == 'script' and m['source'].startswith(QUARANTINE_PREFIX)
             and m['target'].endswith(m['source'][len(QUARANTINE_PREFIX):])}
    require(roots <= {requested + '/'}, 'Converted scripts were relocated elsewhere: ' + ', '.join(sorted(roots)))
    return requested


def definitions(root, replay):
    closure = json.loads(inside(root, replay['closure']).read_bytes())
    rows = {}
    for row in closure['assemblyDefinitions']:
        name = row['assembly']
        require(name not in rows, 'Duplicate assembly definition: ' + name)
        if row.get('predefined'):
            require(name in PREDEFINED_ASSEMBLIES and not row.get('path'), 'Predefined assembly cannot own an asmdef: ' + name)
            rows[name] = dict(predefined=True, unsafe=bool(row.get('allowUnsafeCodeRequired')))
            continue
        path = inside(root/'Compilation', row['path'])
        data = json.loads(path.read_bytes())
        require(data.get('name') == name, 'Generated asmdef name differs: ' + name)
        if row.get('allowUnsafeCodeRequired'):
            data['allowUnsafeCode'] = True
        rows[name] = dict(predefined=False, asmdef=data, source=row['path'], sha256=hash_file(path),
                          closureOnly=bool(row.get('closureOnly')))
    return rows


def place_assembly(staged, root_rel, name, files, known, slots, definition):
    root = inside(staged, root_rel + '/' + name)
    for parent in [p for p in root.parents if p.is_relative_to(staged/'Assets')]:
        require(not list(parent.glob('*.asmdef')) and not list(parent.glob('*.asmref')),
                'Assembly root is inside another assembly: ' + name)
    for nested in [p for p in root.rglob('*.asmdef') if p.parent != root] + list(root.rglob('*.asmref')):
        require(False, 'Nested assembly definition below ' + name + ': ' + nested.relative_to(staged).as_posix())
    existing_defs = list(root.glob('*.asmdef')) if root.exists() else []
    if definition['predefined']:
        require(not existing_defs, 'Predefined Unity assembly cannot own an asmdef: ' + name)
    else:
        for old in existing_defs:
            require(document(old)['name'] == name, 'Different assembly definition occupies ' + name)
    # A declaration generated for a type the converted project already declares stays the original file.
    declared = {'.'.join(Path(p).relative_to(root_rel + '/' + name).with_suffix('').parts) + '.cs': p
                for p in known if Path(p).is_relative_to(root_rel + '/' + name) and p.endswith('.cs')}
    report = dict(files=0, replacedDeclarations=[], restoredSlots=0, retainedDeclarations=[], written=[])
    seen = set()
    for rel, src, digest in files:
        if rel.parts[0] == 'DeclarationClosure' and rel.name in declared:
            original = declared[rel.name]
            require(known[original] == hash_file(inside(staged, original)), 'Original declaration changed: ' + original)
            report['retainedDeclarations'].append(original)
            continue
        dest = inside(root, rel.as_posix())
        path = dest.relative_to(staged).as_posix()
        require(path.casefold() not in seen, 'Duplicate source destination: ' + path)
        seen.add(path.casefold())
        if dest.exists():
            require(known.get(path) == hash_file(dest), 'Occupied source is not a generated declaration: ' + path)
            report['replacedDeclarations'].append(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        require(hash_file(dest) == digest, 'Source changed while copying: ' + str(src))
        meta = Path(str(dest) + '.meta')
        slot = source_slot(slots, name, rel.as_posix())
        if slot is not None and not meta.exists():
            shutil.copyfile(slot, meta)
            report['restoredSlots'] += 1
        report['files'] += 1
        report['written'].append(path)
    if not definition['predefined']:
        for old in existing_defs:
            old.unlink()
        root.mkdir(parents=True, exist_ok=True)
        asmdef = root/(name + '.asmdef')
        asmdef.write_text(json.dumps(definition['asmdef'], indent=2) + '\n', encoding='utf-8', newline="\n")
        report['asmdef'] = asmdef.relative_to(staged).as_posix()
    return report


def supersede(staged, scripts_root, relative, known):
    """Move a generated declaration root whose types a provider assembly now supplies out of Assets."""
    canonical(relative)
    require(Path(relative).is_relative_to(scripts_root) and relative != scripts_root, 'Superseded root must be below the scripts root')
    folder = inside(staged, relative)
    require(folder.is_dir(), 'Superseded root is missing: ' + relative)
    for f in (p for p in folder.rglob('*') if p.is_file() and p.suffix == '.cs'):
        rel = f.relative_to(staged).as_posix()
        require(known.get(rel) == hash_file(f), 'Superseded root holds a non-generated source: ' + rel)
    dest = inside(staged, SUPERSEDED + '/' + relative)
    require(not dest.exists(), 'Superseded destination occupied: ' + relative)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(folder), str(dest))
    meta = Path(str(folder) + '.meta')
    if meta.exists():
        shutil.move(str(meta), str(dest) + '.meta')
    return dict(source=relative, preserved=dest.relative_to(staged).as_posix())


# UGUI declares these UIBehaviour virtuals only under UNITY_EDITOR: their overrides compile in the Editor and break
# every Player build. A recovered override of them is guarded the same way, unless recovered code declares its own
# virtual of that name (then the override may be runtime behavior and is left alone).
EDITOR_ONLY_OVERRIDE = re.compile(r'^[ \t]*protected override void (OnValidate|Reset)\(\)', re.M)
OWN_VIRTUAL = re.compile(r'\b(?:virtual|abstract) void (OnValidate|Reset)\(\)')
TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|//[^\n]*|/\*.*?\*/|[{}]', re.S)


def member_end(text, start):
    depth = 0
    for token in TOKENS.finditer(text, start):
        if token[0] == '{':
            depth += 1
        elif token[0] == '}':
            depth -= 1
            if depth == 0:
                return token.end()
    raise ValueError('Unbalanced recovered member')


def guard_editor_overrides(files):
    """Wrap overrides of editor-only UIBehaviour virtuals in `#if UNITY_EDITOR`; returns the guarded members."""
    texts = {f: f.read_text(encoding='utf-8') for f in files}
    own = {m for t in texts.values() for m in OWN_VIRTUAL.findall(t)}
    guarded = []
    for file, text in texts.items():
        hits = [m for m in EDITOR_ONLY_OVERRIDE.finditer(text) if m[1] not in own
                and not text[:m.start()].rstrip().endswith('#if UNITY_EDITOR')]
        for match in reversed(hits):
            end = member_end(text, match.start())
            text = text[:match.start()] + '#if UNITY_EDITOR\n' + text[match.start():end] + '\n#endif' + text[end:]
            guarded.append(dict(path=file, member=match[1]))
        if hits:
            file.write_text(text, encoding='utf-8', newline="\n")
    return guarded


def allow_unsafe(staged):
    settings = staged/'ProjectSettings/ProjectSettings.asset'
    data = settings.read_bytes()
    matches = UNSAFE.findall(data)
    require(len(matches) == 1, 'Exactly one PlayerSettings allowUnsafeCode entry required')
    if matches[0][1] == b'1':
        return False
    settings.write_bytes(UNSAFE.sub(rb'\g<1>1\g<3>', data))
    return True


def import_and_compile(project, work, editor, deadline):
    """Import a disposable copy in batch mode and read the compiler result from the Editor log."""
    clone(project, work)
    log = work.parent/(work.name + '.log')
    with log.with_suffix('.console').open('w', newline="\n") as console:
        require_project(work)
        result = subprocess.run([str(editor), '-batchmode', '-nographics', '-quit', '-projectPath', str(work), '-logFile', str(log)],
                                stdout=console, stderr=subprocess.STDOUT, timeout=max(.01, deadline-time.monotonic()))
    text = log.read_text(encoding='utf-8', errors='replace')
    errors = sorted(set(re.findall(r'^(\S+\(\d+,\d+\): error CS\d+: .*)$', text, re.M)))
    warnings = {}
    for code in re.findall(r'warning (CS\d+)', text):
        warnings[code] = warnings.get(code, 0) + 1
    gaps = {}
    for reason in re.findall(r'GreaGapException: GREA unrecovered instruction #\d+: root: ([^\n]+)', text):
        gaps[reason] = gaps.get(reason, 0) + 1
    emitted = sorted(p.stem for p in (work/'Library/ScriptAssemblies').glob('*.dll'))
    return dict(exitCode=result.returncode, log=str(log), errors=len(errors), firstErrors=errors[:20],
                warnings=sum(warnings.values()), warningCodes=dict(sorted(warnings.items(), key=lambda kv: -kv[1])[:12]),
                emittedAssemblies=emitted, importTimeGaps=dict(sorted(gaps.items(), key=lambda kv: -kv[1])))


def assemble_sources(request, expected, output, editor=None, budget=3600):
    request = safe(request)
    require(60 <= budget <= 21600, 'A 60..21600 second budget is required')
    if editor is not None:
        editor = safe(editor)
        require(editor.is_file() and editor.name in ('Unity', 'Unity.exe'), 'A Unity Editor executable is required')
    spec = read_spec(request, expected)
    require(set(spec) - {'providerPatches'} == KEYS and spec['schemaVersion'] == 1, 'Invalid Unity source assembly request')
    require(isinstance(spec['providers'], list) and isinstance(spec['replacedRoots'], list), 'Providers and replaced roots are lists')
    parent = safe(request.parent/spec['project'])
    seal, inventory = owned(parent)
    require(spec['manifestSha256'] == seal, 'Frozen parent manifest changed')
    original = json.loads((parent/'recovery-manifest.json').read_bytes())
    root, kit, lock, replay, metadata, groups, shared = replay_inputs(request.parent, spec)
    known = known_scripts(parent, original['source']['sha256'], metadata['sha256'])
    scripts_root = scripts_root_of(parent, spec['scriptsRoot'])
    slots = quarantined_slots(parent)
    defs = definitions(root, replay)
    emitted = {r['name'] for r in replay['binaries']}
    require(set(groups) <= emitted and emitted <= set(defs), 'Replay assemblies and definitions differ')
    libs = assembly_files(root, kit, lock, replay, emitted, spec['providers'])
    patches = prepare_provider_patches(request.parent, spec.get('providerPatches', []), libs)
    out = new_output(output, [parent, root, kit, request] + ([editor] if editor else []))
    deadline = time.monotonic() + budget
    staged = out/'StagedProject'
    clone(parent, staged)
    require(owned(staged)[0] == seal, 'Parent changed during snapshot')
    superseded = [supersede(staged, scripts_root, r, known) for r in spec['replacedRoots']]
    assemblies = {}
    for name in sorted(emitted):
        files = list(groups.get(name, [])) + [(Path('GreaRuntime')/rel, src, digest) for rel, src, digest in shared]
        assemblies[name] = place_assembly(staged, scripts_root, name, files, known, slots, defs[name])
    sources = sorted(staged/p for a in assemblies.values() for p in a['written'] if p.endswith('.cs'))
    editor_only = [dict(g, path=g['path'].relative_to(staged).as_posix()) for g in guard_editor_overrides(sources)]
    unsafe = any(d['predefined'] and d['unsafe'] for d in defs.values()) and allow_unsafe(staged)
    libraries = add_libraries(staged, libs, patches)
    third_party, rebound, _ = remap_third_party(staged, slots, emitted, libraries)
    previous = {r['path']: r for r in inventory}
    written = {p for a in assemblies.values() for p in a['written']} | {a['asmdef'] for a in assemblies.values() if 'asmdef' in a}
    allowed = written | rebound | {row['path'] for row in libraries if 'patch' in row}
    if unsafe:
        allowed.add('ProjectSettings/ProjectSettings.asset')
    moved = {r['source'] for r in superseded}
    rows = []
    for file in sorted(p for p in staged.rglob('*') if p.is_file()):
        rel = file.relative_to(staged).as_posix()
        if rel == 'recovery-manifest.json':
            continue
        digest = hash_file(file)
        prior = previous.get(rel, {})
        require(not prior or prior['sha256'] == digest or rel in allowed, 'Parent file outside the projection changed: ' + rel)
        rows.append(dict(prior, path=rel, bytes=file.stat().st_size, sha256=digest))
    removed = sorted(set(previous) - {r['path'] for r in rows})
    require(all(any(Path(p).is_relative_to(m) for m in moved) or p.endswith('.asmdef') for p in removed),
            'Parent files disappeared outside superseded roots: ' + ', '.join(removed[:5]))
    evidence = dict(schemaVersion=1, operation='assemble-unity-sources', requestSha256=expected, parentManifestSha256=seal,
                    replaySha256=spec['replay']['sha256'], inputSha256=replay['inputSha256'], metadataSha256=metadata['sha256'],
                    scriptsRoot=scripts_root, assemblies={k: {x: v for x, v in a.items() if x != 'written'} for k, a in assemblies.items()},
                    definitions={k: {x: v for x, v in d.items() if x != 'asmdef'} for k, d in defs.items()},
                    restoredSlots=sum(a['restoredSlots'] for a in assemblies.values()), quarantinedSlots=len(slots),
                    superseded=superseded, unsafeCodeEnabled=unsafe, editorOnlyOverrides=editor_only, libraries=libraries, thirdPartyScripts=third_party,
                    editor='not_run', player='not_run')
    relative = 'Analysis/Readback/unity-source-assembly.json'
    require(not (staged/relative).exists(), 'Source assembly evidence path occupied')
    write_json(staged/relative, evidence)
    rows.append(dict(path=relative, bytes=(staged/relative).stat().st_size, sha256=hash_file(staged/relative)))
    derivation = {key: evidence[key] for key in ('operation', 'requestSha256', 'parentManifestSha256', 'replaySha256')}
    write_json(staged/'recovery-manifest.json', dict(original, files=sorted(rows, key=lambda r: r['path']), derivation=derivation))
    digest, _ = owned(staged)
    require(owned(parent)[0] == seal, 'Frozen parent changed during assembly')
    project = out/'UnityProject'
    staged.rename(project)
    result = dict(status='assembled', project=str(project), manifestSha256=digest,
                  assemblies={k: a['files'] for k, a in assemblies.items()}, restoredSlots=evidence['restoredSlots'],
                  libraries=[l['name'] for l in libraries], thirdPartyScripts=dict(mapped=len(third_party['mapped']),
                  unmapped=len(third_party['unmapped']), references=third_party['references'], rewrittenFiles=third_party['rewrittenFiles']),
                  editorOnlyOverrides=len(editor_only), evidence=str(project/relative), editor='not_run', player='not_run')
    if editor is not None:
        compiled = import_and_compile(project, out/'Import', editor, deadline)
        expected_dlls = sorted(emitted)
        compiled['missingAssemblies'] = sorted(set(expected_dlls) - set(compiled['emittedAssemblies']))
        result['editor'] = 'compiled' if not compiled['errors'] and not compiled['missingAssemblies'] else 'compile_errors'
        result['compile'] = compiled
    write_json(out/'result.json', result)
    return result
