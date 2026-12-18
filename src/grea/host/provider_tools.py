"""Resolve external tools for installation, CLI and MCP using the same lock."""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

from grea.common import GreaError, package_root
from grea.host.acquisition import fetch, home, locked, target, unpack


def catalog():
    data = json.loads((package_root() / 'providers.lock.json').read_text(encoding='utf-8'))
    return {row['tool_id']: row for row in data['providers']}


def runtime_python(venv):
    return venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def run(args, **kwargs):
    subprocess.run([str(x) for x in args], check=True, stdout=sys.stderr, stdin=subprocess.DEVNULL, **kwargs)


def executable(name):
    found = shutil.which(name)
    if not found:
        raise GreaError('PROVIDER_PREREQUISITE', 'Missing executable on PATH: ' + name)
    return found


def directory(row):
    return home() / 'tools' / row['tool_id'] / row['version'] / target()


def receipt(row):
    root = directory(row)
    marker = root / 'installed.json'
    if marker.is_file():
        data = json.loads(marker.read_text(encoding='utf-8'))
        entry = root / data['entry']
        if data['recipe_sha256'] == identity(row) and entry.is_file():
            if 'bytes' not in data or entry.stat().st_size == data['bytes']:
                return entry
    return None


def identity(row):
    value = hashlib.sha256(json.dumps(row, sort_keys=True).encode())
    if row['kind'] == 'uv-project':
        value.update((package_root() / 'uv.lock').read_bytes())
    return value.hexdigest()


def pixi_environment(env):
    """Keep the packages Pixi downloads for managed tools in the managed root instead of the user's Rattler cache."""
    return {'RATTLER_CACHE_DIR': str(home() / 'pixi-cache'), **env}


def install_file(row, root):
    kind = row['kind']
    if kind == 'download':
        assets = row['artifacts']
        asset = assets.get(target(), assets.get('any'))
        if not asset:
            raise GreaError('UNSUPPORTED_HOST', 'Upstream has no locked build for this host.',
                            details={'tool_id': row['tool_id'], 'host': target(), 'available': list(assets)})
        entry = row.get('windows_entry', asset['entry']) if os.name == 'nt' else asset['entry']
        data = fetch(asset)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            stage = Path(tmp) / 'payload'
            stage.mkdir()
            path = unpack(data, asset['url'], stage, entry)
            if row['tool_id'] == 'cpp2il' and target() == 'darwin-arm64':
                # The verified upstream ARM64 apphost ships without a valid macOS signature.
                run(['codesign', '--force', '--sign', '-', path])
            relative = path.relative_to(stage)
            # Active processes can keep using an earlier generation during repair or a recipe update.
            payload = root / ('payload-' + uuid.uuid4().hex[:16])
            stage.rename(payload)
        return payload / relative
    if os.environ.get('GREA_OFFLINE') == '1':
        raise GreaError('PROVIDER_OFFLINE', 'The tool is not installed in this cache.', details={'tool_id': row['tool_id']})
    if kind == 'uv-project':
        env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(root/'venv'))
        command = [executable('uv'),'sync','--project',package_root(),'--frozen','--no-dev','--no-install-project',
                   '--extra','unity-visuals','--python','3.12']
        # PyPI supplies an sdist for Linux ARM64. Build it with a user-local compiler if needed.
        if target() == 'linux-arm64' and not (shutil.which('cc') and shutil.which('c++')):
            # Conda GCC embeds its prefix in compiler specs and splits it at whitespace.
            # Only the build toolchain needs a space-free prefix; the installed venv stays under root.
            build_parent = next(path for path in (root, tempfile.gettempdir(), '/tmp')
                                if not any(char.isspace() for char in str(path)))
            with tempfile.TemporaryDirectory(prefix='grea-compiler-', dir=build_parent) as build:
                manifest = Path(build)/'pixi.toml'
                manifest.write_text('[workspace]\nchannels=["conda-forge"]\nplatforms=["linux-aarch64"]\n'
                                    '[dependencies]\nc-compiler="==2.0.0"\ncxx-compiler="==2.0.0"\n',encoding='utf-8', newline="\n")
                run([resolve('pixi'), 'run', '--manifest-path', manifest, '--', *command], env=pixi_environment(env))
        else:
            run(command, env=env)
        return runtime_python(root/'venv')
    if kind == 'uv-tool':
        venv = root / 'venv'
        uv = executable('uv')
        run([uv,'venv','--allow-existing','--python','3.12',venv])
        run([uv,'pip','install','--python',runtime_python(venv),row['package']+'=='+row['version'],*row.get('constraints',[])])
        return runtime_python(venv).with_name(row['binary'] + ('.exe' if os.name == 'nt' else ''))
    if kind == 'conda':
        conda_platform = {'darwin-arm64':'osx-arm64','darwin-x64':'osx-64','linux-arm64':'linux-aarch64',
                          'linux-x64':'linux-64','windows-x64':'win-64','windows-arm64':'win-arm64'}[target()]
        manifest = root / 'pixi.toml'
        manifest.write_text(f'[workspace]\nchannels = ["conda-forge"]\nplatforms = ["{conda_platform}"]\n'
                            f'[dependencies]\n{row["package"]} = "=={row["version"]}"\n', encoding='utf-8', newline="\n")
        run([resolve('pixi'),'install','--manifest-path',manifest], cwd=root, env=pixi_environment(os.environ))
        prefix = root / '.pixi/envs/default'
        names = [row['binary']]
        if row['tool_id']=='7zz':
            names.append('7z')
        for part in ('bin','Library/bin','lib/jvm/bin','Library/lib/jvm/bin','lib/dotnet','Library/lib/dotnet','Scripts','.'):
            for name in names:
                found = shutil.which(name, path=str(prefix / part))
                if found:
                    return Path(found)
        raise ValueError('Missing conda executable: ' + row['binary'])
    if kind == 'go-tool':
        dest = root / 'bin'
        # GOPATH holds the checksum database (pkg/sumdb); its default is under the user's home.
        env = go_environment(GOBIN=str(dest), GOPATH=str(root/'gopath'), GOCACHE=str(root/'build-cache'),
                             GOMODCACHE=str(root/'modules'), GOTOOLCHAIN='local', GOWORK='off', GOFLAGS='')
        run([resolve('go'), 'install', row['package']+'@v'+row['version']], cwd=root, env=env)
        return dest / (row['tool_id'] + ('.exe' if os.name == 'nt' else ''))
    sdk = resolve('dotnet8')
    if kind == 'dotnet-tool':
        dest = root / 'bin'
        run([sdk,'tool','update','--tool-path',dest,row['package'],'--version',row['version']], env=environment(row['tool_id']))
        return dest / (row['binary'] + ('.exe' if os.name=='nt' else ''))
    if kind == 'dotnet-project':
        # Isolate MSBuild obj/ and NuGet writes from the read-only plugin.
        src = package_root() / row['project']
        local = root / 'source'
        shutil.copytree(src.parent, local, dirs_exist_ok=True, ignore=shutil.ignore_patterns('bin','obj'))
        env = dict(environment(row['tool_id']), DOTNET_CLI_HOME=str(root), NUGET_PACKAGES=str(root/'packages'))
        if (local/'packages.lock.json').is_file():
            run([sdk,'restore',local/src.name,'--locked-mode'], env=env, cwd=local)
            run([sdk,'publish',local/src.name,'--no-restore','-c','Release','-o',root/'bin'], env=env, cwd=local)
        else:
            run([sdk,'publish',local/src.name,'-c','Release','-o',root/'bin'], env=env, cwd=local)
        return root/'bin'/row['binary']
    raise ValueError('Unknown provider recipe: ' + kind)


def _runtime_version_matches(tool_id, path):
    if tool_id == 'node':
        return True
    flag = '-version' if tool_id == 'java' else '--list-sdks'
    try:
        result = subprocess.run([path, flag], stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, errors='replace', timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    if tool_id == 'java':
        match = re.search(r'version "(\d+)', result.stderr + result.stdout)
        return bool(match and int(match[1]) >= 21)
    major = tool_id.removeprefix('dotnet')
    return any(line.startswith(major + '.') for line in result.stdout.splitlines())


def resolve(tool_id, *, install=True, verify_runtime=True):
    row = catalog()[tool_id]
    if row['kind'] == 'system':
        binary = shutil.which(row['binary'])
        if binary:
            return Path(binary).resolve()
        raise GreaError('PROVIDER_UNAVAILABLE', f"Missing {row['binary']} on PATH.",
                        details={'tool_id': tool_id}, next_action=row['install_hint'])
    if row.get('artifacts') and target() not in row['artifacts'] and 'any' not in row['artifacts']:
        raise GreaError('UNSUPPORTED_HOST', 'No locked upstream build for this host.',
                        details={'tool_id':tool_id,'host':target(),'available':list(row['artifacts'])})
    if tool_id == 'unitypy':
        try:
            if importlib.metadata.version('UnityPy') == row['version']:
                return Path(sys.executable).absolute()
        except importlib.metadata.PackageNotFoundError:
            pass
    cached = receipt(row)
    if cached:
        return cached
    if tool_id in ('java','node','dotnet8','dotnet10'):
        binary = shutil.which(row['binary'])
        if binary:
            path = Path(binary).absolute()
            if not verify_runtime or _runtime_version_matches(tool_id, path):
                return path
    if not install:
        raise GreaError('PROVIDER_UNAVAILABLE', 'Tool can be installed on first use.', details={'tool_id': tool_id})
    root = directory(row)
    with locked(tool_id+'-'+target()):
        cached = receipt(row)
        if cached:
            return cached
        root.mkdir(parents=True, exist_ok=True)
        try:
            installed = install_file(row, root)
            if not installed.is_file():
                raise ValueError('Upstream did not supply the expected executable')
            marker = root / 'installed.tmp'
            marker.write_text(json.dumps(dict(tool_id=tool_id,version=row['version'],recipe_sha256=identity(row),
                                              entry=installed.relative_to(root).as_posix(), bytes=installed.stat().st_size)),encoding='utf-8', newline="\n")
            marker.replace(root / 'installed.json')
        except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
            raise GreaError('PROVIDER_INSTALL_FAILED', str(exc), details={'tool_id':tool_id,'directory':str(root)}, retryable=True) from exc
        return installed


def executable_or_install(name, tool_id=None):
    """Keep existing native CLI bindings and provision a missing executable from its locked package."""
    local = shutil.which(name)
    if local and (tool_id or name) == 'go':
        go = shutil.which('go')
        pin = catalog()['go']['version']
        if not go or ('go'+pin) not in subprocess.run([go, 'version'], capture_output=True, text=True, timeout=10,
                                                     env=go_environment()).stdout.split():
            local = None
    if local:
        return local
    path = resolve(tool_id or name)
    candidate = path.with_name(name + ('.exe' if os.name == 'nt' else ''))
    if not candidate.is_file():
        raise GreaError('PROVIDER_UNAVAILABLE', f'{name} is missing from {tool_id or name}')
    return str(candidate)


def argv(tool_id, *, install=True, verify_runtime=True):
    row = catalog()[tool_id]
    path = str(resolve(tool_id, install=install, verify_runtime=verify_runtime))
    runtime = row.get('runtime')
    if tool_id == 'unitypy':
        return [path, '-c', 'from UnityPy.cli import main; main()']
    if tool_id == 'il2cpp-inspector' and install:
        resolve(row['host_runtime'])
        return [sys.executable, str(Path(__file__).with_name('inspector.py')), path]
    if row.get('host_runtime') and install:
        resolve(row['host_runtime'])
    if runtime in ('java','jadx'):
        java = str(resolve('java', install=install, verify_runtime=verify_runtime))
        return [java,'-jar',path] if runtime=='java' else [java,'-cp',path,'jadx.cli.JadxCLI']
    if runtime=='dotnet8' or row['kind']=='dotnet-project':
        dotnet = str(resolve('dotnet8', install=install, verify_runtime=verify_runtime))
        return [dotnet,'--roll-forward','Major',path]
    return [path]


def go_environment(**values):
    """Environment for every Go command GREA starts, with Go's local telemetry kept under the managed root.

    Go 1.23+ counts each go, gofmt, compile and link run in the user's configuration directory, and GOTELEMETRY is
    read-only. Moving HOME or the configuration directory would also hide the user's `go env -w` settings, .netrc and
    Git configuration. The Go commands read this one variable for the telemetry directory alone."""
    folder = home() / 'go-telemetry'
    mode = folder / 'mode'
    if not mode.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        mode.write_text('off', encoding='utf-8', newline='\n')
    return {**os.environ, 'TEST_TELEMETRY_DIR': str(folder), **values}


def environment(tool_id):
    env = dict(os.environ)
    providers = catalog()
    row = providers.get(tool_id, {})
    # Single-file .NET programs such as Cpp2IL unpack their native libraries here, by default into ~/.net.
    env.setdefault('DOTNET_BUNDLE_EXTRACT_BASE_DIR', str(home() / 'dotnet-bundles'))
    runtime = tool_id if tool_id in ('dotnet8', 'dotnet10') else row.get('host_runtime')
    if row.get('kind') in ('dotnet-tool', 'dotnet-project') or row.get('runtime') == 'dotnet8':
        runtime = 'dotnet8'
    if runtime:
        spec = providers[runtime]
        installed = receipt(spec)
        exe = installed or shutil.which(spec['binary'])
        if exe:
            parent = Path(exe).resolve().parent
            if runtime.startswith('dotnet'):
                env['DOTNET_ROOT'] = str(parent)
                env['DOTNET_ROOT_'+('ARM64' if target().endswith('arm64') else 'X64')] = str(parent)
                if installed and target().startswith('linux-'):
                    # The SDK's conda ICU and C++ libraries also serve framework-dependent apphosts.
                    lib = str(directory(spec)/'.pixi/envs/default/lib')
                    env['LD_LIBRARY_PATH'] = os.pathsep.join(filter(None, (lib, env.get('LD_LIBRARY_PATH'))))
            if runtime == 'java':
                env['JAVA_HOME'] = str(parent.parent)
            env['PATH'] = str(parent) + os.pathsep + env.get('PATH','')
    if tool_id == 'il2cpp-inspector':
        env['ASPNETCORE_URLS'] = 'http://127.0.0.1:0'
    return env


def node_executable():
    return shutil.which('node') or str(resolve('node'))


def acorn_file():
    import grea
    return str(Path(grea.__file__).parent/'recovery/sources/acorn.cjs')


def installed_editor(cli, version):
    response = subprocess.check_output([*cli, 'editors', '--installed', '--json'], text=True, timeout=60)
    data = json.loads(response).get('data', [])
    rows = data.get('items', []) if isinstance(data, dict) else data
    for row in rows:
        if row.get('version') == version and row.get('location'):
            root = Path(row['location'])
            for candidate in (root/'Contents/MacOS/Unity', root/'Editor/Unity.exe', root/'Editor/Unity',
                              root/'Unity.exe', root/'Unity', root):
                if candidate.is_file():
                    return str(candidate)
    return None
