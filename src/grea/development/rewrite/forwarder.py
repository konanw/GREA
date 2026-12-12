"""Generate a forwarding implementation of an interface for a composition root.

A native composition root builds services that need each other: navigation needs the guide, the guide needs
navigation. Unity's IL2CPP has no runtime proxies, so this step writes a plain class instead. It implements the
interface and every base interface explicitly, and each member forwards to an instance resolved when the member
is called (for example `CoreServices.Get<IStageNavigation>()`). The root then passes this forwarder to every
constructor and installs the real services afterwards, in any order. Default interface members are forwarded too,
so no call falls back to an interface's placeholder body. The interfaces are read with Roslyn from the rewrite
workspace's compile projects; regenerate after they change.
"""
import json
import re
import subprocess
from importlib.resources import files
from pathlib import Path

from grea.kernel.errors import fail

HELPER = 'GreaRewriteForwarder.cs'


def _declaring_assembly(projects, interface):
    short = interface.rsplit('.', 1)[-1].split('`')[0]
    pattern = re.compile(rf'\binterface\s+{re.escape(short)}\b')
    for project in projects:
        for path in project['files']:
            try:
                if pattern.search(Path(path).read_text(encoding='utf-8-sig')):
                    return project['name']
            except (OSError, UnicodeDecodeError):
                continue
    fail('REWRITE_FORWARDER_INTERFACE', interface, 'No compile project declares this interface')


def generate(work, interface, resolve, class_name, output, accessibility='internal', toolchain=None, dry_run=False):
    from grea.development.csharp import _resolve_toolchain, build_roslyn_tool
    from grea.development.rewrite import lifecycle
    work = Path(work).resolve()
    if '{0}' not in resolve:
        fail('REWRITE_FORWARDER_RESOLVE', resolve, 'The resolve expression needs {0} for the interface type')
    namespace, _, name = class_name.rpartition('.')
    if not namespace or not re.fullmatch(r'[A-Za-z_]\w*', name):
        fail('REWRITE_FORWARDER_CLASS', class_name, 'Give the class as Namespace.Name')
    if not (work / 'GreaRewrite' / '.build').is_dir():
        ok, text = lifecycle.compile_workspace(work)
        if not ok:
            fail('REWRITE_FORWARDER_COMPILE', str(work), text[-3000:])
    projects = lifecycle.projects(work)
    chain = _resolve_toolchain(toolchain)
    request = dict(assemblies=projects, frameworkReferences=lifecycle.framework_references(chain),
                   assembly=_declaring_assembly(projects, interface), interface=interface, resolve=resolve,
                   namespace=namespace, className=name, accessibility=accessibility)
    source = files('grea.development').joinpath('targets', HELPER).read_text(encoding='utf-8')
    temp, dll, _ = build_roslyn_tool(source, HELPER, toolchain)
    try:
        root = Path(temp.name)
        (root / 'input.json').write_text(json.dumps(request), encoding='utf-8', newline="\n")
        done = subprocess.run([chain['dotnet'], str(dll), str(root / 'input.json'), str(root / 'output.json')],
                              capture_output=True, text=True)
        if done.returncode != 0:
            fail('REWRITE_FORWARDER_HELPER', str(dll), (done.stderr or done.stdout)[-4000:])
        result = json.loads((root / 'output.json').read_text(encoding='utf-8'))
    finally:
        temp.cleanup()
    target = Path(output) if Path(output).is_absolute() else work / output
    changed = not target.is_file() or target.read_text(encoding='utf-8') != result['source']
    if changed and not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(result['source'], encoding='utf-8', newline="\n")
    return dict(work=str(work), output=str(target), dryRun=dry_run, changed=changed, assembly=request['assembly'],
                interfaces=len(result['interfaces']), members=len(result['members']), skipped=result['skipped'],
                compileErrors=result['compileErrors'], status='ok' if not result['skipped'] else 'partial')
