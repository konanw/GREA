"""Build and locate local Roslyn analysis tools without package feeds."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from xml.sax.saxutils import escape

from grea.host.provider_tools import resolve
from grea.kernel.errors import fail


def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_toolchain(toolchain=None):
    requested = toolchain if isinstance(toolchain, dict) else {"dotnet": toolchain} if toolchain else {}
    dotnet = requested.get("dotnet") or resolve("dotnet8")
    dotnet = str(Path(dotnet).expanduser().resolve())
    if not Path(dotnet).is_file():
        fail("CSHARP_TOOLCHAIN_MISSING", dotnet, "Selected dotnet executable does not exist")
    sdk_root = requested.get("sdkRoot")
    if sdk_root:
        sdk_root = Path(sdk_root).expanduser().resolve()
        sdk_version = sdk_root.name
    else:
        try:
            listing = subprocess.run([dotnet, "--list-sdks"], check=True, capture_output=True,
                                     text=True, timeout=15).stdout
        except (OSError, subprocess.SubprocessError) as error:
            fail("CSHARP_TOOLCHAIN_PROBE_FAILED", dotnet, str(error))
        sdk_rows = []
        for line in listing.splitlines():
            match = re.match(r"([^ ]+) \[(.+)\]", line.strip())
            if match and match.group(1).startswith("8."):
                sdk_rows.append((match.group(1), Path(match.group(2)) / match.group(1)))
        sdk_rows.sort(key=lambda row: tuple(int(x) if x.isdigit() else x for x in re.split(r"[.+-]", row[0])))
        if not sdk_rows:
            fail("CSHARP_TOOLCHAIN_MISSING", dotnet, "The net8.0 analysis helper requires a .NET 8 SDK")
        sdk_version, sdk_root = sdk_rows[-1]
    roslyn = Path(requested.get("roslynDirectory") or (sdk_root / "Roslyn" / "bincore")).resolve()
    compiler = roslyn / "csc.dll"
    code_analysis = roslyn / "Microsoft.CodeAnalysis.dll"
    csharp_analysis = roslyn / "Microsoft.CodeAnalysis.CSharp.dll"
    missing = [str(path) for path in (compiler, code_analysis, csharp_analysis) if not path.is_file()]
    if missing:
        fail("CSHARP_ROSLYN_MISSING", str(roslyn), "Roslyn compiler/runtime assemblies are missing: " + ", ".join(missing))
    return {
        "dotnet": dotnet,
        "sdkVersion": sdk_version,
        "sdkRoot": str(sdk_root),
        "roslynDirectory": str(roslyn),
        "compiler": str(compiler),
        "hashes": {"csc": file_sha256(compiler), "Microsoft.CodeAnalysis": file_sha256(code_analysis),
                   "Microsoft.CodeAnalysis.CSharp": file_sha256(csharp_analysis)},
    }


def build_helper(toolchain, source, name, *, additional_sources=None, references=()):
    additional_sources = additional_sources or {}
    references = tuple(references)
    digest = hashlib.sha256(source.encode("utf-8"))
    for filename, code in sorted(additional_sources.items()):
        digest.update(b"\0" + filename.encode("utf-8") + b"\0" + code.encode("utf-8"))
    for reference in sorted(map(str, references)):
        digest.update(b"\0ref\0" + reference.encode("utf-8"))
    helper_hash = digest.hexdigest()
    temp = tempfile.TemporaryDirectory(prefix="grea-roslyn-")
    root = Path(temp.name)
    (root / "global.json").write_text(json.dumps({"sdk": {"version": toolchain["sdkVersion"],
                                                         "rollForward": "disable"}}), encoding="utf-8", newline="\n")
    (root / name).write_text(source, encoding="utf-8", newline="\n")
    for filename, code in additional_sources.items():
        (root / filename).write_text(code, encoding="utf-8", newline="\n")
    roslyn_dir = Path(toolchain["roslynDirectory"])
    extra_references = "".join(
        f'<Reference Include="{escape(path.stem)}"><HintPath>{escape(str(path))}</HintPath>'
        '<Private>true</Private></Reference>' for path in map(Path, references)
    )
    csproj = f'''<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework><ImplicitUsings>disable</ImplicitUsings><Nullable>disable</Nullable><RestoreIgnoreFailedSources>true</RestoreIgnoreFailedSources></PropertyGroup>
  <ItemGroup>
    <Reference Include="Microsoft.CodeAnalysis"><HintPath>{roslyn_dir / 'Microsoft.CodeAnalysis.dll'}</HintPath><Private>true</Private></Reference>
    <Reference Include="Microsoft.CodeAnalysis.CSharp"><HintPath>{roslyn_dir / 'Microsoft.CodeAnalysis.CSharp.dll'}</HintPath><Private>true</Private></Reference>
    {extra_references}
  </ItemGroup>
</Project>
'''
    (root / "helper.csproj").write_text(csproj, encoding="utf-8", newline="\n")
    (root / "NuGet.Config").write_text("<?xml version=\"1.0\" encoding=\"utf-8\"?><configuration><packageSources><clear /></packageSources></configuration>", encoding="utf-8", newline="\n")
    try:
        restore = subprocess.run([toolchain["dotnet"], "restore", "helper.csproj", "--configfile", "NuGet.Config"],
                                 cwd=root, capture_output=True, text=True, timeout=90)
        if restore.returncode != 0:
            fail("CSHARP_HELPER_RESTORE_FAILED", str(root), short_output(restore.stderr or restore.stdout))
        build = subprocess.run([toolchain["dotnet"], "build", "helper.csproj", "--no-restore", "-c", "Release",
                                "-p:UseSharedCompilation=false"],
                               cwd=root, capture_output=True, text=True, timeout=120)
        if build.returncode != 0:
            fail("CSHARP_HELPER_BUILD_FAILED", str(root), short_output(build.stderr or build.stdout))
        dll = root / "bin" / "Release" / "net8.0" / "helper.dll"
        if not dll.is_file():
            fail("CSHARP_HELPER_BUILD_FAILED", str(root), "dotnet build succeeded but helper.dll is missing")
        identity = dict(toolchain, helperSha256=helper_hash, helperBinarySha256=file_sha256(dll),
                        helperBuild="ephemeral offline .NET Release build",
                        distribution="helper source is GREA package data; compiler and Roslyn DLLs are local toolchain only")
        return temp, dll, identity
    except Exception:
        temp.cleanup()
        raise


def short_output(value):
    return "\n".join(value.splitlines()[-20:])[:6000]
