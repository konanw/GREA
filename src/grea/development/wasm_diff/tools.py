"""Local toolchain resolution and isolated managed builds for method probes."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

from grea.common import GreaError
from grea.host.provider_tools import catalog, resolve
from grea.kernel.io import sha

TARGETS = Path(__file__).parent


def run(command, cwd, *, timeout=120, data=None, env=None):
    try:
        result = subprocess.run([str(x) for x in command], cwd=cwd, input=data,
                                stdin=subprocess.DEVNULL if data is None else None,
                                capture_output=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"{Path(command[0]).name}: {error}") from error
    if result.returncode:
        error = (result.stderr + b"\n" + result.stdout).decode("utf-8", "replace")
        raise ValueError(f"{Path(command[0]).name} exited {result.returncode}: {error.strip()[-4000:]}")
    return result.stdout


def local(name, instructions):
    path = shutil.which(name)
    if path:
        return Path(path).resolve()
    raise ValueError(f"Missing {name}. {instructions}")


@dataclass(frozen=True)
class Tools:
    wasm2c: Path
    validate: Path
    include: Path
    runtime_headers: Path
    runtime_library: Path
    clang: Path
    dotnet: Path
    sdk: str
    versions: dict


def discover(out):
    on_path = shutil.which("wasm2c")
    roots = [Path(on_path).resolve().parent.parent] if on_path else []
    try:
        roots.append(resolve("wabt", install=False).resolve().parent.parent)
    except GreaError:
        pass
    pin = catalog()["wabt"]["version"]
    candidates = []
    for root in dict.fromkeys(roots):
        wasm2c = root / "bin" / ("wasm2c.exe" if os.name == "nt" else "wasm2c")
        validate = wasm2c.with_name("wasm-validate" + wasm2c.suffix)
        include = root / "include"
        runtime = root / "share" / "wabt" / "wasm2c"
        library = root / "lib" / "libwasm-rt-impl.a"
        if all(path.is_file() for path in (wasm2c, validate, include / "wasm-rt.h",
                                           include / "wasm-rt-exceptions.h", runtime / "wasm-rt-impl.h", library)):
            version = run([wasm2c, "--version"], out, timeout=10).decode().strip()
            if version == pin:
                candidates.append((wasm2c, validate, include, runtime, library))
    if not candidates:
        raise ValueError(f"WABT {pin} wasm2c and its matching C runtime are required. Run 'grea install wabt' "
                         f"or put a complete WABT {pin} distribution (bin, include, lib, share) on PATH.")
    wasm2c, validate, include, runtime, library = candidates[0]
    clang = resolve("clang", install=False)
    dotnet = local("dotnet", "Install a .NET SDK (8 or newer) and make dotnet visible on PATH.")
    sdk = run([dotnet, "--version"], out, timeout=15).decode().strip()
    if not (match := re.match(r"(\d+)\.", sdk)) or int(match[1]) < 8:
        raise ValueError(f".NET SDK 8 or newer is required (found {sdk})")
    versions = dict(wabt=pin, wasm2c=str(wasm2c), runtimeSha256=sha(library.read_bytes()),
                    clang=run([clang, "--version"], out, timeout=15).decode().splitlines()[0],
                    clangPath=str(clang), dotnetSdk=sdk, dotnetPath=str(dotnet))
    return Tools(wasm2c, validate, include, runtime, library, clang, dotnet, sdk, versions)


def build(tools, folder, sources, references=(), *, name, executable=False):
    folder.mkdir()
    project = ET.Element("Project", Sdk="Microsoft.NET.Sdk")
    props = ET.SubElement(project, "PropertyGroup")
    properties = {
        "OutputType": "Exe" if executable else "Library", "AssemblyName": name,
        "TargetFramework": f"net{tools.sdk.split('.')[0]}.0", "Nullable": "enable" if executable else "disable",
        "EnableDefaultCompileItems": "false", "EnableNETAnalyzers": "false",
        "AllowUnsafeBlocks": "true", "NuGetAudit": "false", "ImportDirectoryBuildProps": "false",
        "ImportDirectoryBuildTargets": "false", "ImportDirectoryPackagesProps": "false",
    }
    for key, value in properties.items():
        ET.SubElement(props, key).text = value
    items = ET.SubElement(project, "ItemGroup")
    for source in sources:
        ET.SubElement(items, "Compile", Include=str(source))
    for reference in references:
        item = ET.SubElement(items, "Reference", Include=reference.stem)
        ET.SubElement(item, "HintPath").text = str(reference)

    path = folder / "probe.csproj"
    ET.ElementTree(project).write(path, encoding="utf-8")
    config = folder / "NuGet.Config"
    config.write_text("<configuration><packageSources><clear /></packageSources></configuration>\n", encoding="utf-8", newline="\n")
    env = dict(os.environ, DOTNET_CLI_HOME=str(folder), NUGET_PACKAGES=str(folder / "packages"),
               DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
    # Supplying import switches on the command line disables parent MSBuild
    # settings during early project evaluation as well as during the build.
    run([tools.dotnet, "build", path, "--nologo", "-c", "Release", "-o", folder / "bin",
         "--configfile", config, "--disable-build-servers", "-p:ImportDirectoryBuildProps=false",
         "-p:ImportDirectoryBuildTargets=false", "-p:ImportDirectoryPackagesProps=false",
         "-p:ManagePackageVersionsCentrally=false"], folder, env=env)
    return folder / "bin" / (name + ".dll")
