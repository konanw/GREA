"""Apply selected compiled members to a pinned, already assembled managed provider."""
import os
from pathlib import Path
import subprocess
import tempfile

from grea.common import package_root
from grea.kernel.io import new_output, safe, sha, write_json
from grea.recovery.code.wasm.corpus_replay import file_pin, read_spec
from grea.recovery.code.wasm.unity_method_overlay import pinned


def prepare(args):
    manifest = safe(args.manifest)
    spec = read_spec(manifest, args.expected_manifest)
    if spec.get('schemaVersion') != 1:
        raise ValueError('Unsupported provider overlay version')
    methods = spec['methods']
    if not isinstance(methods, list) or not 1 <= len(methods) <= 256:
        raise ValueError('Expected 1 to 256 selected provider members')
    requested = []
    names = set()
    for row in methods:
        signature, action = row['signature'], row['action']
        if (action not in ('add', 'replace-declaration') or not isinstance(signature, str) or
                not 1 <= len(signature) <= 2048 or any(ord(c) < 32 for c in signature) or signature in names):
            raise ValueError('Invalid or repeated provider member request')
        names.add(signature)
        requested.append(action+'\t'+signature)
    inputs = {}
    for role in ('assembly', 'donor'):
        pin = file_pin(spec[role])
        path = safe(manifest.parent / pin['path'])
        if path.suffix.lower() != '.dll' or path.stat().st_size > 64*1024**2:
            raise ValueError('Expected a managed provider DLL of at most 64 MiB')
        inputs[role] = pinned(path, pin['sha256'])
    editor = safe(args.unity_editor)
    roots = [editor/'Contents/Resources', editor/'Data', editor.parent/'Data']
    home = next((p for p in roots if (p/'Scripting/MonoBleedingEdge').is_dir() or (p/'MonoBleedingEdge').is_dir()), None)
    if home is None:
        raise ValueError('Cannot locate the requested Unity Editor managed toolchain')
    mono_home = next(p for p in (home/'Scripting/MonoBleedingEdge',home/'MonoBleedingEdge') if p.is_dir())
    runtime = mono_home/'bin'/('mono.exe' if os.name == 'nt' else 'mono')
    compiler = mono_home/'lib/mono/4.5/mcs.exe'
    facade = mono_home/'lib/mono/4.7.2-api/Facades/netstandard.dll'
    cecil = next((p for p in (home/'BuildPipeline/Compilation/ApiUpdater/Mono.Cecil.dll',
                              home/'Tools/Compilation/ApiUpdater/Mono.Cecil.dll') if p.is_file()), None)
    if cecil is None or not all(p.is_file() for p in (runtime, compiler, facade)):
        raise ValueError('Missing managed compiler or Cecil in the requested Editor')
    source = package_root()/'tools/dotnet/ProviderMemberOverlay/ProviderMemberOverlay.cs'
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for key, value in inputs.items():
            (stage/(key+'.dll')).write_bytes(value)
        (stage/'methods.txt').write_text('\n'.join(requested)+'\n', encoding='utf-8', newline="\n")
        tool = stage/'overlay.exe'
        env = dict(os.environ, MONO_PATH=str(cecil.parent))
        for command in ([runtime,compiler,'-r:'+str(cecil),'-r:'+str(facade),'-out:'+str(tool),source],
                        [runtime,tool,stage/'assembly.dll',stage/'donor.dll',stage/'methods.txt',stage/'result.dll']):
            result = subprocess.run(command, cwd=stage, env=env, capture_output=True, timeout=120)
            if result.returncode:
                raise ValueError((result.stderr or result.stdout).decode('utf-8','replace')[:2500])
        binary = (stage/'result.dll').read_bytes()
    target = new_output(args.output, [manifest, *(safe(manifest.parent/spec[k]['path']) for k in inputs)])
    name = Path(spec['assembly']['path']).name
    (target/name).write_bytes(binary)
    write_json(target/'provider-overlay.json', dict(schemaVersion=1, requestSha256=args.expected_manifest,
               assemblySha256=sha(inputs['assembly']), donorSha256=sha(inputs['donor']), methods=methods,
               output=dict(path=name,sha256=sha(binary)), toolSha256=sha(source.read_bytes()), cecilSha256=sha(cecil.read_bytes())))
    return dict(status='prepared', methods=len(methods), report=str(target/'provider-overlay.json'))
