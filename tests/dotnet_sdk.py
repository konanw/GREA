"""One place to find a .NET 8 SDK for tests that compile and run C#, and to run its compiler.

The SDK that ships inside the Unity editor comes first, because recovered code is compiled there. Without Unity,
for example on CI, any installed .NET 8 SDK is used. Set GREA_TEST_DOTNET to a `dotnet` executable to choose one.
"""
import functools
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import warnings

import pytest

from grea.common import GreaError
from grea.host.provider_tools import resolve
from grea.host.roslyn import resolve_toolchain
from grea.kernel.errors import DevelopmentError

UNITY_SDK = Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')


def _newest(folder, pattern):
    """The path with the highest version directory directly under `folder` ('8.0.9' sorts before '8.0.34')."""
    found = [(tuple(map(int, re.findall(r'\d+', p.relative_to(folder).parts[0]))), p) for p in folder.glob(pattern)]
    return max(found)[1] if found else None


def _candidates():
    if chosen := os.environ.get('GREA_TEST_DOTNET'):
        yield Path(chosen)
        return
    executable = 'dotnet.exe' if os.name == 'nt' else 'dotnet'
    yield UNITY_SDK / 'dotnet'
    for variable in ('DOTNET_ROOT', 'DOTNET_INSTALL_DIR'):
        if root := os.environ.get(variable):
            yield Path(root) / executable
    try:
        yield resolve('dotnet8', install=False)
    except GreaError:
        pass


class Sdk:
    """The compiler, reference assemblies and runtime that belong to one `dotnet` executable."""

    def __init__(self, dotnet):
        self.tools = resolve_toolchain(dict(dotnet=str(dotnet)))
        self.dotnet, self.compiler = self.tools['dotnet'], self.tools['compiler']
        root = Path(self.tools['sdkRoot']).parents[1]
        pack = _newest(root / 'packs/Microsoft.NETCore.App.Ref', '8.*/ref/net8.0')
        runtime = _newest(root / 'shared/Microsoft.NETCore.App', '8.*')
        if not pack or not runtime:
            raise FileNotFoundError('No .NET 8 reference assemblies or runtime under ' + str(root))
        self.references = sorted(str(p) for p in pack.glob('*.dll'))
        self.framework, self.runtime = pack.name, runtime.name

    def compile(self, assembly, *sources, target='exe', references=()):
        """Compile `sources` into `assembly`; any compiler error fails the test with the complete output."""
        assembly = Path(assembly)
        response = assembly.with_suffix('.rsp')
        response.write_text('\n'.join(['-nologo', '-target:' + target, f'-out:"{assembly}"',
                                       *(f'-r:"{p}"' for p in (*self.references, *references)),
                                       *(f'"{p}"' for p in sources)]), encoding='utf-8')
        done = run_compiler([self.dotnet, self.compiler, '@' + str(response)])
        assert done.returncode == 0, describe(done)
        return assembly

    def run(self, assembly, timeout=30, arguments=()):
        """Run a compiled program; a non-zero exit code fails the test with the complete output."""
        assembly = Path(assembly)
        assembly.with_suffix('.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(
            tfm=self.framework, framework=dict(name='Microsoft.NETCore.App', version=self.runtime)))), encoding='utf-8')
        done = _run([self.dotnet, str(assembly), *arguments], timeout, cwd=assembly.parent)
        assert done.returncode == 0, describe(done)
        return done


def _run(command, timeout, **options):
    return subprocess.run(list(map(str, command)), capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, **options)


def describe(done):
    return f'exit code {done.returncode}\n{done.stdout}\n{done.stderr}'


def crashed(returncode):
    """Whether the process died instead of exiting: a signal on POSIX, an NTSTATUS value on Windows."""
    return returncode < 0 or returncode > 255


def run_compiler(command, timeout=60):
    """Run a `dotnet csc.dll` command; repeat it once, with a warning, only when the compiler process itself died.

    The .NET 8 runtime reads its method tables without a memory barrier. On ARM64 a compiler thread can therefore
    see an existing method as missing, throw MissingMethodException and abort, about once in a thousand runs. This
    is https://github.com/dotnet/runtime/issues/120754, fixed for .NET 10 and 11 only. Compiling on one thread
    avoids it, at about a tenth of a second per run. Compiler errors exit with 1 and are never repeated.
    """
    if platform.machine().lower() in ('arm64', 'aarch64'):
        command = [*command, '-parallel-']
    done = _run(command, timeout)
    if crashed(done.returncode):
        warnings.warn('The C# compiler process crashed and was started once more: ' + describe(done), stacklevel=2)
        done = _run(command, timeout)
        if crashed(done.returncode):
            pytest.fail('The C# compiler process crashed twice: ' + describe(done), pytrace=False)
    return done


@functools.cache
def find_sdk():
    """The first usable .NET 8 SDK, or None. An SDK named by GREA_TEST_DOTNET must work."""
    for dotnet in _candidates():
        try:
            return Sdk(dotnet)
        except (DevelopmentError, OSError):
            if 'GREA_TEST_DOTNET' in os.environ:
                raise
    return None


def require_sdk():
    return find_sdk() or pytest.skip('.NET 8 SDK unavailable')
