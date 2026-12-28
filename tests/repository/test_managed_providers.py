import hashlib
import io
import json
import os
from pathlib import Path
import platform
import sys
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import zipfile

import pytest
from grea import registry, runner
from grea.common import GreaError
from grea.host import acquisition, provider_tools


@pytest.fixture
def tools_home(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv('GREA_TOOLS_HOME',str(root/'tools home'))
    monkeypatch.delenv('GREA_PROVIDERS',raising=False)
    monkeypatch.delenv('GREA_SYSTEM_BIN',raising=False)
    monkeypatch.delenv('GREA_OFFLINE',raising=False)
    return root


def payload(name='program', data=b'known upstream bytes'):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream,'w') as archive:
        archive.writestr(name,data)
    return stream.getvalue()


def recipe(data):
    asset = dict(url='https://example.invalid/test.zip',sha256=hashlib.sha256(data).hexdigest(),entry='program')
    return {'fixture':dict(tool_id='fixture',version='1',kind='download',artifacts={'any':asset})}


def test_parallel_first_use_and_offline_reentry(tools_home,monkeypatch):
    data=payload()
    with patch.object(provider_tools,'catalog',return_value=recipe(data)), \
         patch.object(acquisition.urllib.request,'urlopen',side_effect=lambda *a,**k:io.BytesIO(data)) as download:
        with ThreadPoolExecutor(4) as pool:
            paths=list(pool.map(provider_tools.resolve,['fixture']*4))
        assert len(set(paths))==1 and download.call_count==1
        assert paths[0].read_bytes()==b'known upstream bytes'
        monkeypatch.setenv('GREA_OFFLINE','1')
        assert provider_tools.resolve('fixture')==paths[0]
        assert download.call_count==1


@pytest.mark.parametrize('invalid', ['checksum','traversal'])
def test_failed_install_has_no_ready_marker_or_escape(tools_home,invalid):
    data=payload('../escaped') if invalid=='traversal' else payload()
    rows=recipe(data)
    raw=b'wrong' if invalid=='checksum' else data
    with patch.object(provider_tools,'catalog',return_value=rows), \
         patch.object(acquisition.urllib.request,'urlopen',return_value=io.BytesIO(raw)):
        with pytest.raises(GreaError):
            provider_tools.resolve('fixture')
    assert not list(tools_home.rglob('installed.json'))
    assert not list(tools_home.rglob('escaped'))


class Response(io.BytesIO):
    def __init__(self, data, declared=None):
        super().__init__(data)
        self.headers = {'Content-Length': str(declared or len(data))}


def test_a_download_is_tried_again_after_a_network_error(tools_home, monkeypatch, capsys):
    data, waits = payload(), []
    monkeypatch.setattr(acquisition.time, 'sleep', waits.append)
    # The second answer stops half-way, which reads like the end of the file.
    answers = [URLError(TimeoutError('The handshake operation timed out')), Response(data[:20], len(data)), Response(data)]
    with patch.object(provider_tools, 'catalog', return_value=recipe(data)), \
         patch.object(acquisition.urllib.request, 'urlopen', side_effect=answers):
        assert provider_tools.resolve('fixture').read_bytes() == b'known upstream bytes'
    assert waits == [2, 8]
    assert 'handshake' in (shown := capsys.readouterr().err) and f'after 20 of {len(data)} bytes' in shown


@pytest.mark.parametrize(('error', 'tries'), [(HTTPError('https://example.invalid', 404, 'Not Found', None, None), 1),
                                              (HTTPError('https://example.invalid', 503, 'Busy', None, None), 3),
                                              (URLError('no route'), 3), (PermissionError('disk'), 1)])
def test_a_download_that_cannot_succeed_says_why(tools_home, monkeypatch, error, tries):
    monkeypatch.setattr(acquisition.time, 'sleep', lambda seconds: None)
    with patch.object(provider_tools, 'catalog', return_value=recipe(payload())), \
         patch.object(acquisition.urllib.request, 'urlopen', side_effect=error) as asked, pytest.raises(GreaError) as failed:
        provider_tools.resolve('fixture')
    assert asked.call_count == tries and failed.value.code == 'PROVIDER_INSTALL_FAILED'
    assert 'Cannot download https://' in str(failed.value)


def test_discovery_is_read_only_and_override_runs_in_attempt_dir(tools_home,monkeypatch):
    with patch.object(acquisition.urllib.request,'urlopen',side_effect=AssertionError('discovery used network')):
        assert registry.presence(registry.tool('assetripper'))['state']=='unavailable'
        assert not acquisition.home().exists()
    config=tools_home/'bindings.json'
    config.write_text(json.dumps(dict(schema_version=1,providers={'assetripper':dict(systems=[platform.system()],
                              command=[sys.executable,'-c','import os;print(os.getcwd())'])})))
    monkeypatch.setenv('GREA_PROVIDERS',str(config))
    result,_,error=runner.execute('assetripper',[],tools_home/'attempt')
    assert error is None
    assert Path(result['stdout'].strip()).samefile(tools_home/'attempt')
    assert not acquisition.home().exists()


def test_one_cli_template_and_pinned_artifacts_for_all_six_hosts():
    rows=provider_tools.catalog()
    for tool_id in ('unity_cli','assetripper','cpp2il'):
        assert set(rows[tool_id]['artifacts'])=={s+'-'+a for s in ('darwin','linux','windows') for a in ('arm64','x64')}
    for row in rows.values():
        for asset in row.get('artifacts',{}).values():
            assert asset['url'].startswith('https://')
            assert len(bytes.fromhex(asset['sha256']))==32


@pytest.mark.skipif(os.name != 'posix', reason='Linux-only compiler provisioning')
def test_arm64_compiler_uses_temporary_prefix_but_keeps_the_requested_venv(tools_home, monkeypatch):
    root = tools_home/'managed tools'/'unitypy'
    root.mkdir(parents=True)
    monkeypatch.setattr(provider_tools, 'target', lambda: 'linux-arm64')
    monkeypatch.setattr(provider_tools.shutil, 'which', lambda name: '/bin/uv' if name == 'uv' else None)
    monkeypatch.setattr(provider_tools, 'resolve', lambda name: '/bin/pixi')
    monkeypatch.setattr(provider_tools.tempfile, 'gettempdir', lambda: str(root))
    manifests = []

    def build(command, env):
        manifest = Path(command[command.index('--manifest-path') + 1])
        assert manifest.is_file() and not any(char.isspace() for char in str(manifest))
        assert 'cxx-compiler' in manifest.read_text(encoding='utf-8')
        assert Path(env['UV_PROJECT_ENVIRONMENT']) == root/'venv'
        manifests.append(manifest)

    monkeypatch.setattr(provider_tools, 'run', build)
    assert provider_tools.install_file({'kind': 'uv-project'}, root) == root/'venv/bin/python'
    assert len(manifests) == 1 and not manifests[0].parent.exists()


def test_go_tool_install_keeps_go_directories_in_the_managed_root(tools_home, monkeypatch):
    # Without GOPATH, go install writes its checksum database to ~/go/pkg/sumdb (#17).
    for name in ('GOPATH', 'GOBIN', 'GOCACHE', 'GOMODCACHE'):
        monkeypatch.setenv(name, str(tools_home/'user'/name))
    monkeypatch.setattr(provider_tools, 'resolve', lambda name: '/bin/go')
    seen = []
    monkeypatch.setattr(provider_tools, 'run', lambda args, **kwargs: seen.append((args, kwargs)))
    row = provider_tools.catalog()['protoc-gen-go']
    root = provider_tools.directory(row)
    entry = provider_tools.install_file(row, root)
    assert entry.parent == root/'bin'
    [(args, kwargs)] = seen
    assert args[1:] == ['install', row['package']+'@v'+row['version']] and kwargs['cwd'] == root
    env = kwargs['env']
    for name in ('GOPATH', 'GOBIN', 'GOCACHE', 'GOMODCACHE'):
        assert Path(env[name]).is_relative_to(root), name
    assert (env['GOTOOLCHAIN'], env['GOWORK'], env['GOFLAGS']) == ('local', 'off', '')
    assert Path(env['TEST_TELEMETRY_DIR']) == acquisition.home()/'go-telemetry'


def home_files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file())


def test_go_commands_leave_no_telemetry_and_keep_the_settings_of_the_user(tools_home, monkeypatch):
    go = provider_tools.shutil.which('go')
    if not go:
        pytest.skip('go is not installed')
    user = tools_home/'user'
    for name in ('HOME', 'USERPROFILE'):
        monkeypatch.setenv(name, str(user))
    for name, folder in (('XDG_CONFIG_HOME', '.config'), ('APPDATA', 'AppData/Roaming'), ('LOCALAPPDATA', 'AppData/Local')):
        monkeypatch.setenv(name, str(user/folder))
    for name in ('GOENV', 'GOPROXY', 'GONOSUMDB', 'TEST_TELEMETRY_DIR'):
        monkeypatch.delenv(name, raising=False)

    def run(env, *arguments):
        return provider_tools.subprocess.run([go, *arguments], env=env, capture_output=True, text=True, check=True).stdout

    environment = provider_tools.go_environment(GOTOOLCHAIN='local')
    run(environment, 'env', '-w', 'GOPROXY=https://proxy.invalid', 'GONOSUMDB=modules.invalid')
    settings = home_files(user)
    assert len(settings) == 1 and settings[0].endswith('go/env')
    assert run(environment, 'env', 'GOPROXY', 'GONOSUMDB').split() == ['https://proxy.invalid', 'modules.invalid']
    assert home_files(user) == settings
    assert home_files(acquisition.home()/'go-telemetry') == ['mode']
    # Without it the same command does write there, so a Go release that drops the variable is noticed above.
    run(dict(environment, TEST_TELEMETRY_DIR=''), 'version')
    assert any('telemetry' in name for name in home_files(user))


def test_managed_programs_unpack_and_cache_inside_the_managed_root(tools_home, monkeypatch):
    monkeypatch.delenv('DOTNET_BUNDLE_EXTRACT_BASE_DIR', raising=False)
    monkeypatch.delenv('RATTLER_CACHE_DIR', raising=False)
    monkeypatch.setattr(provider_tools, 'resolve', lambda name: '/bin/pixi')
    for tool_id in ('cpp2il', 'assetripper', 'il2cpp-inspector'):
        assert Path(provider_tools.environment(tool_id)['DOTNET_BUNDLE_EXTRACT_BASE_DIR']).is_relative_to(acquisition.home())
    seen = []
    monkeypatch.setattr(provider_tools, 'run', lambda args, **kwargs: seen.append(kwargs['env']))
    row = provider_tools.catalog()['pngquant']
    root = provider_tools.directory(row)
    root.mkdir(parents=True)
    with pytest.raises(ValueError, match='Missing conda executable'):
        provider_tools.install_file(row, root)
    assert Path(seen[0]['RATTLER_CACHE_DIR']).is_relative_to(acquisition.home())
    # A folder the user chose stays in use.
    monkeypatch.setenv('DOTNET_BUNDLE_EXTRACT_BASE_DIR', '/chosen')
    assert provider_tools.environment('cpp2il')['DOTNET_BUNDLE_EXTRACT_BASE_DIR'] == '/chosen'


@pytest.mark.skipif(os.name != 'posix', reason='POSIX conda SDK layout')
def test_conda_sdk_finds_host_in_lib_dotnet_without_a_bin_link(tools_home, monkeypatch):
    monkeypatch.setattr(provider_tools, 'target', lambda: 'linux-arm64')
    monkeypatch.setattr(provider_tools, 'resolve', lambda name: '/bin/pixi')
    monkeypatch.setattr(provider_tools, 'run', lambda *args, **kwargs: None)
    monkeypatch.setenv('LD_LIBRARY_PATH', '/existing')
    sdk = provider_tools.catalog()['dotnet8']
    root = provider_tools.directory(sdk)
    lib = root/'.pixi/envs/default/lib'
    host = lib/'dotnet/dotnet'
    host.parent.mkdir(parents=True)
    host.touch(mode=0o755)
    assert provider_tools.install_file(sdk, root) == host
    (root/'installed.json').write_text(json.dumps({'entry': str(host.relative_to(root)),
                                                  'recipe_sha256': provider_tools.identity(sdk)}))
    for provider in ('cpp2il', 'dotnet8'):
        env = provider_tools.environment(provider)
        assert env['DOTNET_ROOT'] == str(host.parent)
        assert env['LD_LIBRARY_PATH'].split(os.pathsep) == [str(lib), '/existing']
    assert os.environ['LD_LIBRARY_PATH'] == '/existing'
