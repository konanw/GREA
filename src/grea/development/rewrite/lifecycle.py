"""Rename source-engine lifecycle hooks on MonoBehaviour components to the Unity messages that replace them.

A component class exported from the source engine keeps the engine's hook names: onLoad, start, update(dt),
lateUpdate(dt), onEnable, onDisable, onDestroy. While the source runtime hosts the game it calls those through the
wiring; once Unity drives the components, they must be Awake, Start, Update, LateUpdate, OnEnable, OnDisable and
OnDestroy. This step renames them semantically with Roslyn over the rewrite workspace's own compile projects
(GreaRewrite/compile_runtime.py): whole override chains and every call site in every assembly change together.
The frame hooks lose their time parameter; a body that reads it starts with `<type> <name> =
UnityEngine.Time.deltaTime;`, and call sites that passed a value are listed.

A hook is left alone, and reported, when it is static (a forward of a component the runtime still hosts), returns
a value (other than IEnumerator Start), takes other parameters, is declared outside the included folders, or when
the class, a base or a derived class already has a member with the Unity name. Apply this together with removing
the host (which still calls the hooks itself); until then Unity and the host would both call them.
"""
import json
import re
import subprocess
import sys
from html import unescape
from importlib.resources import files
from pathlib import Path

from grea.kernel.errors import fail

MAP = dict(onLoad='Awake', start='Start', update='Update', lateUpdate='LateUpdate', onEnable='OnEnable',
           onDisable='OnDisable', onDestroy='OnDestroy')
FRAME = ('update', 'lateUpdate')
HELPER = 'GreaRewriteLifecycle.cs'


def compile_workspace(work, *, projects_only=False):
    """Run the workspace's compile gate; returns (ok, output). Also refreshes GreaRewrite/.build/*/*.csproj."""
    script = Path(work, 'GreaRewrite', 'compile_runtime.py')
    if not script.is_file():
        fail('REWRITE_LIFECYCLE_COMPILE', str(script), 'Rewrite workspace with GreaRewrite/compile_runtime.py required')
    command = [sys.executable, str(script)] + (['--projects-only'] if projects_only else [])
    done = subprocess.run(command, cwd=work, capture_output=True, text=True)
    output = (done.stdout or '') + (done.stderr or '')
    return done.returncode == 0 and (projects_only or 'Build succeeded.' in output), output


def projects(work):
    """Assemblies of the workspace from the compile gate's generated projects."""
    build = Path(work, 'GreaRewrite', '.build')
    out = []
    for csproj in sorted(build.glob('*/*.csproj')):
        if csproj.stem == 'GreaRewriteAll':
            continue
        text = csproj.read_text(encoding='utf-8')
        defines = re.search(r'<DefineConstants>(.*?)</DefineConstants>', text, re.S)
        version = re.search(r'<LangVersion>(.*?)</LangVersion>', text)
        out.append(dict(
            name=csproj.stem,
            files=list(map(unescape, re.findall(r'<Compile Include="([^"]+)"', text))),
            references=list(map(unescape, re.findall(r'<HintPath>([^<]+)</HintPath>', text))),
            projects=[Path(unescape(p)).stem for p in re.findall(r'<ProjectReference Include="([^"]+)"', text)],
            defines=[d for d in re.split(r'[;\s]+', defines.group(1)) if d] if defines else [],
            unsafeCode='<AllowUnsafeBlocks>true</AllowUnsafeBlocks>' in text,
            langVersion=version.group(1) if version else '9.0'))
    if not out:
        fail('REWRITE_LIFECYCLE_PROJECTS', str(build), 'No generated compile projects; run the compile gate first')
    return out


def framework_references(toolchain):
    dotnet_root = Path(toolchain['sdkRoot']).parent.parent
    folders = sorted(dotnet_root.glob('packs/NETStandard.Library.Ref/*/ref/netstandard2.1'))
    if not folders:
        fail('REWRITE_LIFECYCLE_FRAMEWORK', str(dotnet_root), 'netstandard2.1 reference assemblies not found')
    return sorted(str(p) for p in folders[-1].glob('*.dll'))


def analyse(work, include, toolchain=None):
    from grea.development.csharp import _resolve_toolchain, build_roslyn_tool
    chain = _resolve_toolchain(toolchain)
    source = files('grea.development').joinpath('targets', HELPER).read_text(encoding='utf-8')
    temp, dll, _ = build_roslyn_tool(source, HELPER, toolchain)
    try:
        root = Path(temp.name)
        request = dict(assemblies=projects(work), frameworkReferences=framework_references(chain),
                       # The helper compares paths with forward slashes on every system.
                       include=[Path(work, p).resolve().as_posix() + ('/' if p.endswith('/') else '') for p in include],
                       map=MAP, frame=list(FRAME))
        (root / 'input.json').write_text(json.dumps(request), encoding='utf-8', newline="\n")
        done = subprocess.run([chain['dotnet'], str(dll), str(root / 'input.json'), str(root / 'output.json')],
                              capture_output=True, text=True)
        if done.returncode != 0:
            fail('REWRITE_LIFECYCLE_HELPER', str(dll), (done.stderr or done.stdout)[-4000:])
        return json.loads((root / 'output.json').read_text(encoding='utf-8'))
    finally:
        temp.cleanup()


def apply_edits(edits):
    """Apply UTF-16 offset edits per file (keeps BOM and line endings). Returns changed paths."""
    by_path = {}
    for e in edits:
        by_path.setdefault(e['path'], set()).add((e['start'], e['length'], e['text']))
    changed = []
    for path, rows in sorted(by_path.items()):
        raw = Path(path).read_bytes()
        bom = raw.startswith(b'\xef\xbb\xbf')
        data = raw[3:].decode('utf-8') if bom else raw.decode('utf-8')
        units = bytearray(data.encode('utf-16-le'))
        ordered = sorted(rows, key=lambda r: (r[0], r[1]))
        for (a, la, _), (b, _, _) in zip(ordered, ordered[1:]):
            if b < a + la:
                fail('REWRITE_LIFECYCLE_OVERLAP', path, f'Overlapping edits at {a} and {b}')
        for start, length, text in reversed(ordered):
            units[2 * start:2 * (start + length)] = text.encode('utf-16-le')
        out = bytes(units).decode('utf-16-le').encode('utf-8')
        Path(path).write_bytes((b'\xef\xbb\xbf' if bom else b'') + out)
        changed.append(path)
    return changed


def rename(work, include=('Assets/',), dry_run=False, report_path=None, toolchain=None, check_compile=True):
    work = Path(work).resolve()
    ok, output = compile_workspace(work)
    if not ok:
        fail('REWRITE_LIFECYCLE_BASELINE', str(work), 'The workspace must compile before the rename:\n' + output[-3000:])
    result = analyse(work, include, toolchain)
    groups = result['groups']
    summary = dict(work=str(work), dryRun=dry_run, include=list(include),
                   renamed={}, skipped={}, staticForms=len(result['staticForms']),
                   argumentCallSites=sum(1 for c in result['callSites'] if c['kind'] == 'argument-dropped'),
                   methodGroups=sum(1 for c in result['callSites'] if c['kind'] == 'method-group'),
                   edits=len({(e['path'], e['start']) for e in result['edits']}))
    for g in groups:
        bucket = summary['renamed'] if g['status'] == 'ok' else summary['skipped']
        if g['status'] == 'ok':
            bucket[g['source']] = bucket.get(g['source'], 0) + len(g['members'])
        else:
            reason = g['reasons'][0].split(':')[0]
            bucket[reason] = bucket.get(reason, 0) + len(g['members'])
    if result.get('compileErrors'):
        summary['analysisCompileErrors'] = result['compileErrors']
    if not dry_run:
        summary['changedFiles'] = len(apply_edits(result['edits']))
        if check_compile:
            ok, output = compile_workspace(work)
            summary['compiled'] = ok
            if not ok:
                summary['compileOutput'] = output[-6000:]
    summary['status'] = 'ok' if summary.get('compiled', True) else 'partial'
    if report_path:
        Path(report_path).write_text(json.dumps(dict(summary, groups=groups, callSites=result['callSites'],
                                                     staticForms=result['staticForms']), ensure_ascii=False, indent=1),
                                     encoding='utf-8', newline="\n")
        summary['report'] = str(report_path)
    return summary
