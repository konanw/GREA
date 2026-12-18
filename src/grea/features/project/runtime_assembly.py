"""Publish an independent Unity recovery candidate after two native binding observations."""
from importlib.resources import files
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

from grea.development.csharp import build_roslyn_tool
from grea.kernel.io import new_output, safe, write_json
from grea.recovery.code.wasm.corpus_replay import hash_file, read_spec
from grea.recovery.unity.unity_editable_bindings import pin_missing_metadata
from grea.recovery.unity.unity_native import owned
from grea.recovery.unity.unity_project_runtime import add_libraries, add_sources, compare_bindings, known_scripts
from grea.recovery.unity.unity_replay_sources import assembly_files, replay_inputs, require, source_methods
from grea.kernel.unity_version import require_project


def template(name):
    return files('grea.recovery').joinpath('targets', 'unity_source', name).read_text(encoding='utf-8')


def project_members(jobs, out, deadline):
    if not jobs:
        return
    request = out/'member-selection.json'
    write_json(request, jobs)
    tool = 'UnityRuntimeMembers.cs'
    temp, dll, identity = build_roslyn_tool(template(tool), tool)
    try:
        with (out/'member-selection.log').open('w', newline="\n") as log:
            result = subprocess.run([identity['dotnet'], str(dll), str(request)], stdout=log, stderr=subprocess.STDOUT,
                                    timeout=max(.01, deadline-time.monotonic()))
        require(result.returncode == 0, 'Roslyn could not select the exact members. See ' + str(log.name))
        require(all(hash_file(Path(j['source'])) == j['sha256'] for j in jobs), 'Source changed during member selection')
    finally:
        temp.cleanup()


def loader_errors(log):
    signatures = re.compile(r"Could not (?:load signature of|resolve type with token|load file or assembly)|"
                            r"Unable to resolve reference '|Assembly '[^']+' will not be loaded|"
                            r"(?:ReflectionTypeLoadException|TypeLoadException|MissingMethodException):")
    with log.open(encoding='utf-8', errors='replace') as stream:
        return {line.strip() for line in stream if signatures.search(line)}


def observe(candidate, work, scripts, editor, deadline, **dependency_job):
    for tree in ('Assets','Packages','ProjectSettings'):
        shutil.copytree(candidate/tree, work/tree)
    probe = work/'Assets/GreaRuntimeVerification/Editor/UnityRuntimeBindings.cs'
    require(not (work/'Assets/GreaRuntimeVerification').exists(), 'Native verification path occupied')
    probe.parent.mkdir(parents=True)
    probe.write_text(template(probe.name), encoding='utf-8', newline="\n")
    (probe.parent/'UnityRuntimeDependencies.cs').write_text(template('UnityRuntimeDependencies.cs'), encoding='utf-8', newline="\n")
    write_json(work/'runtime-job.json', dict(scripts=scripts, **dependency_job))
    log = work.parent/(work.name+'.log')
    with log.with_suffix('.console').open('w', newline="\n") as console:
        require_project(work)
        result = subprocess.run([str(editor), '-batchmode', '-nographics', '-quit', '-projectPath', str(work),
                                 '-executeMethod', 'Grea.Recovery.RuntimeBindings.Observe', '-logFile', str(log)],
                                stdout=console, stderr=subprocess.STDOUT, timeout=max(.01, deadline-time.monotonic()))
    proof = work/'runtime-bindings.json'
    require(result.returncode == 0 and proof.is_file(), 'Native binding verification failed. See ' + str(log))
    return json.loads(proof.read_bytes())


def assemble(request, expected, editor, output, budget):
    request, editor = safe(request), safe(editor)
    require(editor.is_file() and editor.name in ('Unity','Unity.exe') and 60 <= budget <= 21600,
            'A Unity Editor executable and a 60..21600 second budget are required')
    spec = read_spec(request, expected)
    require(set(spec) - {'dependencyRoots'} == {'schemaVersion','project','manifestSha256','inputs','replay','sourceRoots','bindings',
                          'runtimeReferences'} and spec['schemaVersion'] == 1, 'Invalid Unity assembly request')
    parent = safe(request.parent/spec['project'])
    seal, inventory = owned(parent)
    require(spec['manifestSha256'] == seal, 'Frozen parent manifest changed')
    original = json.loads((parent/'recovery-manifest.json').read_bytes())
    root, kit, lock, replay, metadata, groups, shared = replay_inputs(request.parent, spec)
    known = known_scripts(parent, original['source']['sha256'], metadata['sha256'])
    libs = assembly_files(root, kit, lock, replay, spec['sourceRoots'], spec['runtimeReferences'])
    out = new_output(output, [parent, root, kit, request, editor])
    deadline = time.monotonic() + budget
    staged = out/'StagedProject'
    shutil.copytree(parent, staged)
    require(owned(staged)[0] == seal, 'Parent changed during snapshot')
    jobs, scripts, retained = add_sources(staged, spec, known, groups, shared)
    recovered = source_methods(root, replay, kit, metadata, scripts)
    libraries = add_libraries(staged, libs)
    project_members(jobs, out, deadline)
    pin_missing_metadata(staged, [])
    before = observe(parent, out/'Before', scripts, editor, deadline)
    assemblies = [row['name'] for row in replay['binaries']]
    roots = [dict(assembly=script['assembly'], type=script['type'], method=method)
             for script in scripts for method in script['methods']]
    extra = spec.get('dependencyRoots', [])
    require(isinstance(extra, list) and len(extra) <= 256, 'Expected a bounded list of additional dependency entries')
    for row in extra:
        require(isinstance(row, dict) and set(row) - {'parameters'} == {'assembly','type','method'}
                and all(isinstance(row[key], str) and row[key] for key in ('type','method','assembly'))
                and row['assembly'] in assemblies and isinstance(row.get('parameters', []), list)
                and all(isinstance(v, str) and v for v in row.get('parameters', [])), 'Invalid dependency entry')
    roots.extend(dict(row, matchParameters='parameters' in row) for row in extra)
    after = observe(staged, out/'After', scripts, editor, deadline, roots=roots, assemblies=assemblies)
    dependencies = json.loads((out/'After/runtime-dependencies.json').read_bytes())
    introduced = loader_errors(out/'After.log') - loader_errors(out/'Before.log')
    require(not introduced, 'Unity could not load the recovered dependency graph: ' + ' | '.join(sorted(introduced)[:3]))
    checks = compare_bindings(before, after, scripts, original['targetVersion'])
    evidence = dict(schemaVersion=1, operation='assemble-unity-runtime', metadataSha256=metadata['sha256'], recoveredMethods=recovered,
                    requestSha256=expected, parentManifestSha256=seal, replaySha256=spec['replay']['sha256'],
                    inputSha256=replay['inputSha256'], sourceRoots=spec['sourceRoots'], bindings=spec['bindings'],
                    runtimeDependencies=dict(dependencies, roots=roots),
                    retainedDeclarations=sorted(set(retained)), libraries=libraries, native=checks, player='not_run')
    relative = 'Analysis/Readback/unity-runtime-assembly.json'
    require(not (staged/relative).exists(), 'Runtime assembly evidence path occupied')
    write_json(staged/relative, evidence)
    previous = {r['path']: r for r in inventory}
    bound_paths = {s['path'] for s in scripts}
    rows = []
    for file in sorted(p for p in staged.rglob('*') if p.is_file()):
        rel = file.relative_to(staged).as_posix()
        if rel != 'recovery-manifest.json':
            digest = hash_file(file)
            prior = previous.get(rel, {})
            require(not prior or prior['sha256'] == digest or
                    (rel in bound_paths and prior.get('owner', 'generated') == 'generated'),
                    'Parent asset outside the selected generated scripts changed: ' + rel)
            rows.append(dict(prior, path=rel, bytes=file.stat().st_size, sha256=digest))
    derivation = {key:evidence[key] for key in ('operation','requestSha256','parentManifestSha256','replaySha256')}
    write_json(staged/'recovery-manifest.json', dict(original, files=rows, derivation=derivation))
    digest, _ = owned(staged)
    require(owned(parent)[0] == seal, 'Frozen parent changed during assembly')
    project = out/'UnityProject'
    staged.rename(project)
    result = dict(status='verified', project=str(project), manifestSha256=digest, components=len(scripts),
                  instances=checks['instances'], runtimeDependencies=dependencies['status'],
                  dependencyFindings=len(dependencies['findings']), player='not_run', evidence=str(project/relative))
    write_json(out/'result.json', result)
    return result
