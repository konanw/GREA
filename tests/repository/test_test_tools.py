"""The shared .NET lookup and the single retry after a compiler crash."""
import os
import sys

import pytest

import dotnet_sdk

CRASH = 'import ctypes; ctypes.windll.kernel32.TerminateProcess(-1, 0xC0000005)' if os.name == 'nt' else 'import os; os.kill(os.getpid(), 9)'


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
