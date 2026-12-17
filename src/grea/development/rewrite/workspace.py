"""Code-only snapshots of a Unity project, cheap clones and the git baseline every measurement compares to."""
import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from grea.common import package_root
from grea.kernel.errors import fail

from . import ASSETS, SPEC

CODE_SUFFIXES = ('.cs', '.asmdef', '.asmref', '.rsp')
OS_METADATA = ('.DS_Store', '._*', 'Thumbs.db', 'desktop.ini')
ROOT_FILES = ('AGENTS.md', 'README.md', 'manifest.json')
ROOT_DIRS = ('Docs', 'ProjectSettings', 'Packages')
GITIGNORE = '/Analysis\n/GreaRewrite/.build/\n/GreaRewrite/.baseline/\n'
IDENTITY = ('-c', 'user.name=grea-rewrite', '-c', 'user.email=grea-rewrite@localhost', '-c', 'commit.gpgsign=false',
            # Git for Windows converts line endings by default; every comparison here is by exact bytes.
            '-c', 'core.autocrlf=false')


def git(work, *args, check=True, input=None, env=None):
    result = subprocess.run(['git', '-C', str(work), *IDENTITY, *args], capture_output=True, text=True,
                            input=input, stdin=None if input is not None else subprocess.DEVNULL,
                            env=dict(os.environ, **env) if env else None)
    if check and result.returncode != 0:
        fail('REWRITE_GIT', str(work), 'git ' + ' '.join(args[:2]) + ' failed: ' + result.stderr.strip()[:400])
    return result


def snapshot(project, dest, *, link_analysis=True):
    """Copy the code of a Unity project (scripts, assembly definitions, their .meta files, packages and
    settings) into dest; Analysis is linked read-only. Returns counts."""
    project, dest = Path(project).resolve(), Path(dest)
    if not (project / 'Assets').is_dir():
        fail('REWRITE_PROJECT', str(project), 'Expected a Unity project with an Assets folder')
    if dest.exists():
        fail('REWRITE_OUTPUT_EXISTS', str(dest), 'Snapshot destination already exists')
    dest.mkdir(parents=True)
    files = 0
    for folder, dirs, names in os.walk(project / 'Assets'):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
        kept = [n for n in names if n.endswith(CODE_SUFFIXES)]
        if not kept:
            continue
        rel = Path(folder).relative_to(project)
        (dest / rel).mkdir(parents=True, exist_ok=True)
        for name in kept:
            for item in (name, name + '.meta'):
                if (Path(folder) / item).is_file():
                    shutil.copy2(Path(folder) / item, dest / rel / item); files += 1
    # Folder .meta files of every copied folder keep folder GUIDs stable when the change is applied back.
    for folder in sorted(p for p in dest.joinpath('Assets').rglob('*') if p.is_dir()):
        meta = project / (str(folder.relative_to(dest)) + '.meta')
        if meta.is_file() and not (dest / meta.relative_to(project)).exists():
            shutil.copy2(meta, dest / meta.relative_to(project)); files += 1
    for name in ROOT_FILES:
        if (project / name).is_file():
            shutil.copy2(project / name, dest / name); files += 1
    for name in ROOT_DIRS:
        if (project / name).is_dir():
            shutil.copytree(project / name, dest / name, symlinks=True,
                            ignore=shutil.ignore_patterns('.git', 'node_modules'))
    if link_analysis and (project / 'Analysis').is_dir():
        (dest / 'Analysis').symlink_to(project / 'Analysis', target_is_directory=True)
    return dict(files=files)


def init(work):
    """A new repository whose history never takes operating-system metadata (Finder, Explorer); clones copy
    .git/info/exclude, so every workspace and the integration copy inherit it."""
    git(work, 'init', '--quiet')
    git(work, 'config', 'core.autocrlf', 'false')  # an agent's own Git commands see the same bytes
    exclude = Path(work) / '.git' / 'info' / 'exclude'
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open('a', encoding='utf-8', newline="\n") as stream:
        stream.write('\n'.join(OS_METADATA) + '\n')


def baseline(work, message):
    work = Path(work)
    (work / '.gitignore').write_text(GITIGNORE, encoding='utf-8', newline="\n")
    init(work)
    git(work, 'add', '-A')
    git(work, 'commit', '--quiet', '--allow-empty', '-m', message)
    return head(work)


@contextlib.contextmanager
def scratch_index(work):
    """Git environment that stages into a temporary index and object directory, reading the clone's objects as
    alternates: measuring a workspace then writes nothing under .git, which an agent's sandbox may forbid."""
    git_dir = Path(work) / '.git'
    with tempfile.TemporaryDirectory(prefix='grea-index-') as temp:
        index = Path(temp) / 'index'
        if (git_dir / 'index').is_file():
            shutil.copyfile(git_dir / 'index', index)  # keeps the stat cache: only changed files are hashed
        (Path(temp) / 'objects').mkdir()
        yield dict(GIT_INDEX_FILE=str(index), GIT_OBJECT_DIRECTORY=str(Path(temp) / 'objects'),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=str((git_dir / 'objects').resolve()))


def head(work):
    return git(work, 'rev-parse', 'HEAD').stdout.strip()


def name_status(work, *args):
    """[(status letter, path)] of a `git diff --name-status --no-renames` run with -z, so paths with spaces, tabs,
    newlines or non-ASCII characters come back exactly as stored instead of quoted and escaped."""
    # Read as bytes: text mode would turn a carriage return inside a path into a newline.
    result = subprocess.run(['git', '-C', str(work), *IDENTITY, 'diff', '--name-status', '--no-renames', '-z', *args],
                            capture_output=True, stdin=subprocess.DEVNULL)
    if result.returncode != 0:
        fail('REWRITE_GIT', str(work), 'git diff failed: ' + result.stderr.decode('utf-8', 'replace').strip()[:400])
    fields = result.stdout.split(b'\0')
    return [(fields[i][:1].decode(), os.fsdecode(fields[i + 1])) for i in range(0, len(fields) - 1, 2) if fields[i]]


def clone(src, dest):
    """Copy-on-write clone where the file system supports it (APFS, Btrfs, XFS), plain copy otherwise."""
    src, dest = Path(src), Path(dest)
    if dest.exists():
        fail('REWRITE_OUTPUT_EXISTS', str(dest), 'Clone destination already exists')
    dest.parent.mkdir(parents=True, exist_ok=True)
    system = platform.system()
    command = (['cp', '-cR', str(src), str(dest)] if system == 'Darwin'
               else ['cp', '-R', '--reflink=auto', str(src), str(dest)] if system == 'Linux' else None)
    if not (command and subprocess.run(command, capture_output=True).returncode == 0):
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest, symlinks=True)
    if (dest / '.git').is_dir():
        # A copied index carries the source's file stat data; refresh it before git compares or applies.
        git(dest, 'update-index', '-q', '--refresh', check=False)
    return dest


def asset(name):
    path = package_root() / ASSETS / name
    if not path.is_file():
        fail('REWRITE_ASSET_MISSING', str(path), 'GREA full-rewrite asset is missing')
    return path


def install_tools(work, compile_config):
    """Write the agent-facing spec, the compile gate and its configuration into GreaRewrite/."""
    target = Path(work) / 'GreaRewrite'
    target.mkdir(exist_ok=True)
    spec = package_root() / SPEC
    if not spec.is_file():
        fail('REWRITE_ASSET_MISSING', str(spec), 'GREA rewrite specification is missing')
    shutil.copy2(spec, target / 'REWRITE-SPEC.md')
    shutil.copy2(asset('compile_runtime.py'), target / 'compile_runtime.py')
    if 'dotnet' not in compile_config:
        compile_config = dict(compile_config, dotnet=_pinned_dotnet())
    (target / 'compile.json').write_text(json.dumps(compile_config, ensure_ascii=False, indent=2), encoding='utf-8', newline="\n")


def _pinned_dotnet():
    """The compile gate restores with no package feeds, so it needs an SDK that ships the netstandard2.1
    targeting pack. GREA's pinned .NET 8 does; a PATH dotnet without it fails with NU1100."""
    from grea.common import GreaError
    from grea.host.provider_tools import resolve
    try:
        return str(resolve('dotnet8'))
    except GreaError:
        return 'dotnet'


def compile_command():
    return [sys.executable, 'GreaRewrite/compile_runtime.py']


def compile_text():
    return 'python3 GreaRewrite/compile_runtime.py'


def compile_work(work, timeout=1800, obsolete=False):
    """Compile a workspace. With `obsolete`, the build is full and `obsolete` lists every use of an [Obsolete]
    member ({path, line, message}); None when the compile command does not report them (project command)."""
    env = dict(os.environ, GREA_REWRITE_OBSOLETE='1') if obsolete else None
    report = Path(work) / 'GreaRewrite/.build/obsolete.json'
    if obsolete:
        report.unlink(missing_ok=True)
    try:
        result = subprocess.run(compile_command(), cwd=str(work), capture_output=True, text=True, timeout=timeout,
                                env=env)
    except subprocess.TimeoutExpired:
        return dict(ok=False, errors=['compile timeout'], output='')
    output = result.stdout + result.stderr
    errors = [line for line in output.splitlines() if 'error ' in line]
    found = dict(ok=result.returncode == 0 and 'Build succeeded.' in output, errors=errors[:80], errorCount=len(errors))
    if obsolete:
        found['obsolete'] = json.loads(report.read_text(encoding='utf-8')) if report.is_file() else None
    return found


def unity_managed(editor):
    """Find the UnityEngine module folder and Microsoft.CSharp.dll of a Unity Editor installation."""
    root = Path(editor).expanduser().resolve()
    for scripting in (root / 'Contents/Resources/Scripting', root / 'Data', root / 'Editor/Data', root):
        managed = scripting / 'Managed/UnityEngine'
        if managed.is_dir():
            extra = [p for p in (scripting / 'NetStandard/EditorExtensions/Microsoft.CSharp.dll',) if p.is_file()]
            return managed, extra
    fail('REWRITE_UNITY_EDITOR', str(root), 'Managed/UnityEngine was not found under the Unity Editor path')


def project_references(project, snapshot_root):
    """Assemblies the copied sources compile against but do not build: package assemblies compiled into
    Library/ScriptAssemblies and precompiled plugins under Assets/ (editor and test assemblies excluded)."""
    project = Path(project)
    own = set()
    for path in Path(snapshot_root).rglob('*.asmdef'):
        try:
            own.add(json.loads(path.read_text(encoding='utf-8-sig'))['name'])
        except (ValueError, KeyError):
            continue
    found = []
    library = project / 'Library/ScriptAssemblies'
    if library.is_dir():
        found += [p for p in library.glob('*.dll') if p.stem not in own and not p.stem.startswith('Assembly-CSharp')]
    for folder, dirs, names in os.walk(project / 'Assets'):
        dirs[:] = [d for d in dirs if d not in ('Editor', 'Tests') and not d.startswith('.')]
        found += [Path(folder) / n for n in names if n.endswith('.dll')]
    return sorted({p for p in found if 'Editor' not in p.stem and not p.stem.endswith('.Tests')}, key=str)
