#!/usr/bin/env python3
"""Compile the runtime scripts of a rewrite workspace without starting Unity, one project per assembly.

Reads GreaRewrite/compile.json next to this file: {"unityManaged": <dir of UnityEngine*.dll>,
"references": [<extra dll>...], "defines": [...], "langVersion": "9.0", "slots": {"dir": ..., "count": n},
"assemblyBoundaries": true}, or {"command": [...]} to run a project-specific compile command instead. With
"slots", the build waits for one of the run's shared slot files and holds a lock on it, so parallel agents
never run more compilers at once than the machine serves (the files are opened read-only, which agent
sandboxes allow). Sources are every .cs file under Assets/ and Packages/ outside Editor, Tests and Samples
folders. Prints "Build succeeded." or the C# errors (paths relative to the workspace) and exits non-zero on
failure. The shared compiler server is disabled so that parallel sandboxed agents never reuse a server
started under another sandbox. With GREA_REWRITE_OBSOLETE=1 the build is full (not incremental) and every use
of an [Obsolete] member (CS0618) is written to GreaRewrite/.build/obsolete.json as {path, line, message}.

Assembly boundaries follow Unity's rules: each script belongs to the nearest .asmdef or .asmref folder, else
Assembly-CSharp (Assembly-CSharp-firstpass under Assets/Plugins and Assets/Standard Assets); an assembly
definition sees only the project assemblies it references, precompiled plugins unless it overrides them, and
no Unity modules with "noEngineReferences". Assemblies whose platforms exclude the player or whose define
constraints are unmet are skipped. A reference dll named in any definition's "references" counts as a package
assembly and is visible only where referenced. "assemblyBoundaries": false compiles everything as one
assembly. This is a fast static gate; Unity import remains the authority.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SKIPPED = {'Editor', 'Tests', 'Samples', 'Samples~', '.baseline', '.build'}
NO_WARN = 'CS0162;CS0164;CS0219;CS0168;CS0649;CS0414;CS0108;CS0114;CS1998;CS0618;CS0067'
OBSOLETE = os.environ.get('GREA_REWRITE_OBSOLETE') == '1'
WARNING = re.compile(r'^(.+?)\((\d+),\d+\): warning CS0618: (.*?)(?:\s*\[[^\]]*\.csproj\])?$')


def sources():
    for top in ('Assets', 'Packages'):
        for folder, dirs, files in os.walk(ROOT / top):
            dirs[:] = sorted(d for d in dirs if d not in SKIPPED and not d.startswith('.'))
            for name in sorted(files):
                if name.endswith('.cs'):
                    yield Path(folder) / name


def try_lock(handle):
    """Exclusive, non-blocking lock on an open file: flock on POSIX, a one-byte msvcrt lock on Windows.
    The lock is released when the handle is closed."""
    if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def slot(config):
    spec = config.get('slots') or {}
    folder = Path(spec.get('dir') or '/nonexistent')
    files = [folder / f'slot-{i}' for i in range(int(spec.get('count') or 0)) if (folder / f'slot-{i}').is_file()]
    while files:
        for path in files:
            handle = open(path, 'rb')
            try:
                try_lock(handle)
                return handle
            except OSError:
                handle.close()
        time.sleep(1)
    return None


def esc(text):
    return str(text).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


def meta_guid(path):
    meta = path.with_name(path.name + '.meta')
    try:
        match = re.search(r'^guid:\s*([0-9a-f]{32})\s*$', meta.read_text(encoding='utf-8', errors='replace'), re.M)
    except OSError:
        return None
    return match[1] if match else None


def runtime_definition(data, defines):
    if (data.get('includePlatforms') or []) == ['Editor']:
        return False
    for constraint in data.get('defineConstraints') or []:
        # Each constraint is a symbol or a "!symbol"; '||' alternatives are satisfied by any part.
        if not any((part[1:] not in defines) if part.startswith('!') else (part in defines)
                   for part in constraint.replace(' ', '').split('||')):
            return False
    return True


def assemblies(defines):
    """{name: {sources, data}} following Unity's assignment rules; None definition data means a default assembly."""
    definitions, by_guid, folders = {}, {}, {}
    for top in ('Assets', 'Packages'):
        for path in sorted((ROOT / top).rglob('*.asmdef')) if (ROOT / top).is_dir() else []:
            if SKIPPED & set(path.relative_to(ROOT).parts):
                continue
            data = read_json(path) or {}
            if not data.get('name'):
                continue
            definitions[data['name']] = data
            by_guid[meta_guid(path)] = data['name']
            folders[path.parent] = data['name']
    for top in ('Assets', 'Packages'):
        for path in sorted((ROOT / top).rglob('*.asmref')) if (ROOT / top).is_dir() else []:
            if SKIPPED & set(path.relative_to(ROOT).parts):
                continue
            target = str((read_json(path) or {}).get('reference', ''))
            folders.setdefault(path.parent, by_guid.get(target[5:]) if target.startswith('GUID:') else target)
    result = {name: dict(sources=[], data=data) for name, data in definitions.items()}
    assets = ROOT / 'Assets'
    for path in sources():
        owner, folder = None, path.parent
        while True:
            if folder in folders:
                owner = folders[folder]
                break
            if folder in (ROOT, assets) or folder.parent == folder:
                break
            folder = folder.parent
        if owner is None:
            first = path.relative_to(ROOT).parts[:2] in (('Assets', 'Plugins'), ('Assets', 'Standard Assets'))
            owner = 'Assembly-CSharp-firstpass' if first else 'Assembly-CSharp'
            result.setdefault(owner, dict(sources=[], data=None))
        if owner in result:
            result[owner]['sources'].append(path)
    live = {name: entry for name, entry in result.items()
            if entry['sources'] and (entry['data'] is None or runtime_definition(entry['data'], defines))}
    for entry in live.values():
        data = entry['data']
        if data is None:
            continue
        names = []
        for ref in data.get('references') or []:
            ref = str(ref)
            names.append(by_guid.get(ref[5:], ref) if ref.startswith('GUID:') else ref)
        entry['references'] = names
    return live, by_guid


def project_file(out, name, entry, live, managed, dlls, packages, config):
    data = entry['data']
    refs, projects = [], []
    if data is None:
        projects = [n for n, e in live.items() if e['data'] is not None and e['data'].get('autoReferenced', True)
                    and n != name]
        if name == 'Assembly-CSharp' and 'Assembly-CSharp-firstpass' in live:
            projects.append('Assembly-CSharp-firstpass')
        refs = list(dlls)
    else:
        wanted = entry['references']
        projects = [n for n in wanted if n in live and n != name]
        # A GUID that names no project definition is a package assembly this static copy cannot identify.
        unresolved = any(n.startswith('GUID:') for n in wanted)
        hints = set((config.get('assemblyReferenceHints') or {}).get(name, []))
        refs = [p for p in dlls if p.stem in packages and (p.stem in wanted or p.stem in hints or unresolved)]
        if data.get('overrideReferences'):
            allowed = {str(n).removesuffix('.dll') for n in data.get('precompiledReferences') or []}
            refs += [p for p in dlls if p.stem not in packages and p.stem in allowed]
        else:
            refs += [p for p in dlls if p.stem not in packages]
    if data is None or not data.get('noEngineReferences'):
        refs = sorted(managed) + refs
    lines = ['<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>',
             '<TargetFramework>netstandard2.1</TargetFramework><LangVersion>%s</LangVersion>' % esc(config.get('langVersion', '9.0')),
             '<Nullable>disable</Nullable><EnableDefaultCompileItems>false</EnableDefaultCompileItems>',
             '<AllowUnsafeBlocks>true</AllowUnsafeBlocks><NoWarn>%s</NoWarn>' % (
                 NO_WARN.replace(';CS0618', '') if OBSOLETE else NO_WARN),
             '<DefineConstants>%s</DefineConstants>' % esc(';'.join(config.get('defines', []))),
             # Unity assembly references are not transitive; dotnet's are unless disabled.
             '<DisableTransitiveProjectReferences>true</DisableTransitiveProjectReferences>',
             '<AssemblyName>%s</AssemblyName></PropertyGroup><ItemGroup>' % esc(name)]
    lines += ['<Compile Include="%s" />' % esc(p) for p in entry['sources']]
    lines += ['<Reference Include="%s"><HintPath>%s</HintPath></Reference>' % (esc(p.stem), esc(p)) for p in refs]
    lines += ['<ProjectReference Include="../%s/%s.csproj" />' % (esc(n), esc(n)) for n in sorted(set(projects))]
    lines.append('</ItemGroup></Project>')
    # One folder per project: MSBuild projects sharing a folder also share obj/ and break restore.
    (out / name).mkdir(exist_ok=True)
    (out / name / f'{name}.csproj').write_text('\n'.join(lines), encoding='utf-8')
    return out / name / f'{name}.csproj'


def dotnet_executable(config):
    """The SDK must ship the netstandard2.1 targeting pack: restore runs with no package feeds.
    GREA writes its pinned .NET 8 into compile.json; GREA_DOTNET overrides; PATH dotnet is the fallback."""
    return os.environ.get('GREA_DOTNET') or config.get('dotnet') or 'dotnet'


def write_projects(out, config, managed, dlls):
    defines = set(config.get('defines', []))
    if not config.get('assemblyBoundaries', True):
        whole = dict(sources=list(sources()), data=None)
        return project_file(out, 'GreaRewriteRuntime', whole, {}, managed, dlls, set(), config)
    live, _ = assemblies(defines)
    named = {str(r) for e in live.values() if e['data'] for r in e.get('references', [])}
    hinted = {ref for refs in (config.get('assemblyReferenceHints') or {}).values() for ref in refs}
    packages = {p.stem for p in dlls} & (named | hinted)
    for name, entry in live.items():
        project_file(out, name, entry, live, managed, dlls, packages, config)
    lines = ['<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>netstandard2.1</TargetFramework>',
             '<EnableDefaultCompileItems>false</EnableDefaultCompileItems><AssemblyName>GreaRewriteAll</AssemblyName>',
             '</PropertyGroup><ItemGroup>']
    lines += ['<ProjectReference Include="../%s/%s.csproj" />' % (esc(n), esc(n)) for n in sorted(live)]
    lines.append('</ItemGroup></Project>')
    (out / 'GreaRewriteAll').mkdir(exist_ok=True)
    (out / 'GreaRewriteAll' / 'GreaRewriteAll.csproj').write_text('\n'.join(lines), encoding='utf-8')
    return out / 'GreaRewriteAll' / 'GreaRewriteAll.csproj'


def main():
    config = json.loads((HERE / 'compile.json').read_text(encoding='utf-8'))
    if config.get('command'):
        # A project-specific compile command replaces the built-in one; it runs from the workspace root and
        # must print "Build succeeded." on success.
        result = subprocess.run(config['command'], cwd=str(ROOT), capture_output=True, text=True)
        print((result.stdout + result.stderr).strip())
        return result.returncode
    managed = sorted(Path(config['unityManaged']).glob('*.dll'))
    dlls = [Path(p) for p in config.get('references', [])]
    out = HERE / '.build'
    if out.is_dir():
        for old in out.glob('**/*.csproj'):
            old.unlink()  # assemblies that no longer exist must not stay in the build
    out.mkdir(exist_ok=True)
    entry = write_projects(out, config, managed, dlls)
    if '--projects-only' in sys.argv[1:]:
        return 0
    (out / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>', encoding='utf-8')
    env = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT='1', DOTNET_NOLOGO='1', MSBUILDDISABLENODEREUSE='1')
    held = slot(config)
    try:
        result = subprocess.run([dotnet_executable(config), 'build', str(entry), '--nologo',
                                 '--property:UseSharedCompilation=false', '--disable-build-servers',
                                 '--property:RestoreConfigFile=' + str(out / 'NuGet.Config'), '-v:q']
                                + (['--no-incremental'] if OBSOLETE else []),
                                cwd=str(out), env=env, capture_output=True, text=True)
    finally:
        if held:
            held.close()
    text = result.stdout + result.stderr
    errors = sorted({re.sub(r'\s*\[[^\]]*\.csproj\]$', '', line.replace(str(ROOT) + os.sep, '').strip())
                     for line in text.splitlines() if 'error ' in line})
    if OBSOLETE:
        uses = {}
        for line in text.splitlines():
            match = WARNING.match(line.strip())
            if match:
                path = match.group(1).replace(str(ROOT) + os.sep, '').replace(os.sep, '/')
                uses[(path, int(match.group(2)), match.group(3))] = None
        rows = [dict(path=p, line=n, message=m) for p, n, m in sorted(uses)]
        (out / 'obsolete.json').write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding='utf-8')
        print('Obsolete uses: %d (GreaRewrite/.build/obsolete.json)' % len(rows))
    if result.returncode == 0 and not errors:
        print('Build succeeded.')
        return 0
    print('\n'.join(errors[:80]) or text[-4000:])
    print('Build failed: %d error(s).' % len(errors))
    return 1


if __name__ == '__main__':
    sys.exit(main())
