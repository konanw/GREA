"""The shared .NET lookup, the single retry after a compiler crash, and the guard against unnoticed skips."""
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

import dotnet_sdk

ROOT = Path(__file__).resolve().parents[2]
CRASH = ('import ctypes; ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), ctypes.c_uint(0xC0000005))'
         if os.name == 'nt' else 'import os; os.kill(os.getpid(), 9)')


def compiler(tmp_path, body):
    """A stand-in compiler that counts its runs; `runs` is the number of this run."""
    script = tmp_path / 'compiler.py'
    script.write_text('import pathlib, sys\nlog = pathlib.Path(__file__).with_name("runs")\n'
                      'runs = len(log.read_text()) + 1 if log.exists() else 1\nlog.write_text("x" * runs)\n' + body,
                      encoding='utf-8')
    return [sys.executable, '-I', '-X', 'utf8', str(script)], lambda: len((tmp_path / 'runs').read_text())


def test_one_compiler_crash_is_reported_and_repeated_once(tmp_path):
    command, runs = compiler(tmp_path, 'if runs == 1:\n    print("half", flush=True)\n'
                             f'    print("Process terminated.", file=sys.stderr, flush=True)\n    {CRASH}\nprint("compiled")\n')
    with pytest.warns(UserWarning, match=r'crashed and was started once more: exit code -?\d+\nhalf\n\nProcess terminated\.'):
        done = dotnet_sdk.run_compiler(command)
    assert (done.returncode, done.stdout.strip(), runs()) == (0, 'compiled', 2)


def test_a_second_compiler_crash_fails_with_exit_code_and_output(tmp_path):
    command, runs = compiler(tmp_path, f'print("last words", flush=True)\n{CRASH}\n')
    with pytest.warns(UserWarning), pytest.raises(pytest.fail.Exception, match=r'crashed twice: exit code -?\d+\nlast words'):
        dotnet_sdk.run_compiler(command)
    assert runs() == 2


def test_a_compiler_error_is_never_repeated(tmp_path):
    command, runs = compiler(tmp_path, 'print("error CS0103")\nraise SystemExit(1)\n')
    done = dotnet_sdk.run_compiler(command)
    assert (done.returncode, done.stdout.strip(), runs()) == (1, 'error CS0103', 1)


@pytest.mark.parametrize('machine, single', [('arm64', True), ('aarch64', True), ('AMD64', False), ('x86_64', False)])
def test_only_arm64_compiles_on_one_thread(tmp_path, monkeypatch, machine, single):
    command, _ = compiler(tmp_path, 'print(sys.argv[1:])\n')
    monkeypatch.setattr(dotnet_sdk.platform, 'machine', lambda: machine)
    assert dotnet_sdk.run_compiler(command).stdout.strip() == ("['-parallel-']" if single else '[]')


def test_versions_are_compared_as_numbers(tmp_path):
    for version in ('8.0.9', '8.0.34', '8.0.4'):
        (tmp_path / version).mkdir()
    assert dotnet_sdk._newest(tmp_path, '8.*').name == '8.0.34'
    assert dotnet_sdk._newest(tmp_path, '9.*') is None


def test_unity_comes_first_and_then_every_usual_dotnet_location(tmp_path, monkeypatch):
    name = 'dotnet.exe' if os.name == 'nt' else 'dotnet'
    monkeypatch.delenv('GREA_TEST_DOTNET', raising=False)
    monkeypatch.setenv('DOTNET_ROOT', str(tmp_path / 'root'))
    monkeypatch.setenv('DOTNET_INSTALL_DIR', str(tmp_path / 'installed'))
    monkeypatch.setattr(dotnet_sdk, 'resolve', lambda tool, install: tmp_path / 'path' / name)
    assert list(dotnet_sdk._candidates()) == [dotnet_sdk.UNITY_SDK / 'dotnet', tmp_path / 'root' / name,
                                              tmp_path / 'installed' / name, tmp_path / 'path' / name]
    monkeypatch.setenv('GREA_TEST_DOTNET', str(tmp_path / 'chosen'))
    assert list(dotnet_sdk._candidates()) == [tmp_path / 'chosen']


def outcomes(tmp_path, declared, module=True):
    """Run skipped tests under the real conftest, as a CI job that declares `declared` would."""
    (tmp_path / 'pytest.ini').write_text('[pytest]\n', encoding='utf-8')
    (tmp_path / 'conftest.py').write_bytes((ROOT / 'tests/conftest.py').read_bytes())
    (tmp_path / 'test_skips.py').write_text('''import pytest

@pytest.mark.skipif(True, reason='requires Unicorn and .NET 8')
def test_mark(): pass

def test_call(): pytest.skip('Installed .NET SDK unavailable')

def test_unity(): pytest.skip('Unity .NET compiler unavailable')

def test_platform(): pytest.skip('requires Darwin process introspection')

@pytest.mark.xfail(reason='dotnet')
def test_expected_failure(): raise AssertionError
''', encoding='utf-8')
    absent = tmp_path / 'test_module.py'
    absent.write_text("import pytest\npytest.importorskip('unicorn_is_absent')\n" if module else '', encoding='utf-8')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('GREA_TEST_', 'PYTEST_'))}
    done = subprocess.run([sys.executable, '-X', 'utf8', '-m', 'pytest', '-q', '-rA', '-p', 'no:cacheprovider',
                           str(tmp_path)], cwd=tmp_path, capture_output=True, text=True,
                          encoding='utf-8', timeout=60, env=dict(env, GREA_TEST_REQUIRED_TOOLS=declared))
    return done.returncode, done.stdout + done.stderr


def test_skips_stay_skips_where_no_tool_is_declared(tmp_path):
    code, output = outcomes(tmp_path, '')
    assert code == 0 and '5 skipped, 1 xfailed' in output, output


def test_a_declared_tool_turns_only_its_own_skips_into_failures(tmp_path):
    code, output = outcomes(tmp_path, 'dotnet')
    assert code == 1 and '1 failed, 4 skipped, 1 xfailed' in output, output
    assert 'FAILED test_skips.py::test_call' in output
    assert 'Installed .NET SDK unavailable' in output and 'declares dotnet in GREA_TEST_REQUIRED_TOOLS' in output


def test_marks_and_module_skips_are_covered_too(tmp_path):
    code, output = outcomes(tmp_path, 'dotnet,unicorn')
    assert code == 2 and 'ERROR test_module.py' in output, output
    code, output = outcomes(tmp_path, 'dotnet,unicorn', module=False)
    assert code == 1 and '1 failed, 2 skipped, 1 xfailed, 1 error' in output, output
    assert 'ERROR test_skips.py::test_mark' in output


def test_an_unknown_tool_name_is_refused(tmp_path):
    code, output = outcomes(tmp_path, 'dotnet,dotent')
    assert code == 4 and 'Unknown tool in GREA_TEST_REQUIRED_TOOLS: dotent' in output, output


def test_the_workflow_declares_known_tools_and_the_locked_unicorn():
    from conftest import TOOLS
    from grea.host.provider_tools import catalog
    workflow = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
    declared = set(re.search(r'GREA_TEST_REQUIRED_TOOLS: ([\w,]+)', workflow)[1].split(','))
    assert 'dotnet' in declared and declared <= set(TOOLS)
    requirements = (ROOT / 'tests/requirements-unicorn.txt').read_text(encoding='utf-8')
    assert re.findall(r'(?m)^(\w+)==(\S+)', requirements) == [('unicorn', catalog()['unicorn']['version'])]
