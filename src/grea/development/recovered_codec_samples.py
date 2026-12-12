"""Record the bytes recovered C# codec classes write for chosen sample values.

The recovered classes are compiled unchanged, together with the runtime files
the caller names (buffers, stack, error type), into a throwaway .NET console
project.  Only the source files reachable from the sample types are copied.
Each sample is packed by its own recovered ``pack`` method; where ``unpack`` is
recovered the bytes are read back and packed again so the result also states
whether the recovered reader agrees with the writer.  Static helpers (for
example a cipher of the transport layer) can be called with literal
arguments.  The output is evidence for codecs generated elsewhere.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from grea.kernel.io import load, read, write_json

PROGRAM = Path(__file__).resolve().parents[3] / "tools" / "dotnet" / "CodecSamples" / "Program.cs"
QUALIFIED = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+\b")
USING = re.compile(r"^using\s+([A-Za-z_][\w.]*)\s*;", re.M)
NAMESPACE = re.compile(r"^namespace\s+([A-Za-z_][\w.]*)", re.M)
PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <AssemblyName>CodecSamples</AssemblyName>
    <!-- run on whichever newer .NET runtime the installed SDK brings -->
    <RollForward>LatestMajor</RollForward>
    <ImplicitUsings>disable</ImplicitUsings>
    <Nullable>disable</Nullable>
    <AllowUnsafeBlocks>true</AllowUnsafeBlocks>
    <LangVersion>latest</LangVersion>
    <TreatWarningsAsErrors>false</TreatWarningsAsErrors>
    <NoWarn>$(NoWarn);CS0162;CS0164;CS0168;CS0169;CS0219;CS0414;CS0649;CS8981;CS0108;CS0114</NoWarn>
    <EnableDefaultCompileItems>true</EnableDefaultCompileItems>
    <InvariantGlobalization>true</InvariantGlobalization>
  </PropertyGroup>
</Project>
"""


class SampleError(RuntimeError):
    pass


def _source_files(description, roots, types):
    """Map every described type to the recovered file that declares it."""
    located = {}
    for name, entry in description["types"].items():
        relative = entry.get("source")
        for root in roots:
            candidate = root / relative if relative else None
            if candidate and candidate.is_file():
                located[name] = candidate
                break
    missing = sorted(t for t in types if t not in located)
    if missing:
        raise SampleError(f"no recovered source for {', '.join(missing)}")
    return located


def _closure(located, types):
    pending, seen = list(types), {}
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        path = located[name]
        seen[name] = path
        text = path.read_text(encoding="utf-8", errors="replace")
        namespace = NAMESPACE.search(text)
        prefix = namespace.group(1) + "." if namespace else ""
        for token in set(QUALIFIED.findall(text)) | {prefix + t for t in re.findall(r"\b[A-Z]\w+\b", text)}:
            if token in located and token not in seen:
                pending.append(token)
    return seen


def _support_files(support):
    files = []
    for item in support:
        path = Path(item)
        if path.is_dir():
            files.extend(sorted(path.rglob("*.cs")))
        elif path.is_file() and path.suffix == ".cs":
            files.append(path)
        else:
            raise SampleError(f"support path is not a C# file or directory: {item}")
    return files


def run(description, sources, support, spec, out, work=None):
    dotnet = shutil.which("dotnet")
    if not dotnet:
        raise SampleError("the .NET SDK (dotnet) is required to compile the recovered codec classes")
    document = load(read(Path(description), 256 << 20))
    plan = load(read(Path(spec), 16 << 20))
    if plan.get("schemaVersion") != 1 or not isinstance(plan.get("runtime"), dict):
        raise SampleError("expected a version 1 sample spec with a runtime section")
    roots = [Path(s) for s in sources]
    wanted = sorted({s["type"] for s in plan.get("samples", [])})
    located = _source_files(document, roots, wanted)
    chosen = _closure(located, wanted)
    extra = _support_files(support)
    owned = work is None
    base = Path(tempfile.mkdtemp(prefix="grea-codec-samples-")).resolve() if owned else Path(work).resolve()
    if not owned:
        if base.exists() and any(base.iterdir()):
            raise SampleError(f"work directory must be new or empty: {base}")
        base.mkdir(parents=True, exist_ok=True)
    try:
        project = base / "project"
        (project / "Recovered").mkdir(parents=True)
        digest = hashlib.sha256()
        copied = sorted(set(chosen.values()) | set(extra))
        declared, used = set(), set()
        for index, path in enumerate(copied):
            text = path.read_text(encoding="utf-8", errors="replace")
            digest.update(path.name.encode() + b"\0" + hashlib.sha256(text.encode()).digest())
            (project / "Recovered" / f"{index:05d}_{path.name}").write_text(text, encoding="utf-8", newline="\n")
            declared.update(NAMESPACE.findall(text))
            used.update(USING.findall(text))
        anchors = sorted(n for n in used - declared if n != "System" and not n.startswith("System."))
        (project / "Anchors.cs").write_text("".join(
            f"namespace {n} {{ internal static class GreaNamespaceAnchor{i} {{ }} }}\n" for i, n in enumerate(anchors)), encoding="utf-8", newline="\n")
        (project / "CodecSamples.csproj").write_text(PROJECT, encoding="utf-8", newline="\n")
        shutil.copyfile(PROGRAM, project / "Program.cs")
        env = {**os.environ, "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1"}
        build = subprocess.run([dotnet, "build", "-c", "Release", "-nologo", "-v", "q", "-o", str(base / "bin")],
                               cwd=project, capture_output=True, text=True, env=env, timeout=1800)
        if build.returncode != 0:
            errors = [line for line in build.stdout.splitlines() if ": error " in line][:20]
            raise SampleError("compiling the recovered codec classes failed:\n" + "\n".join(errors or build.stdout.splitlines()[-20:]))
        result_path = base / "samples.json"
        execute = subprocess.run([dotnet, str(base / "bin" / "CodecSamples.dll"), str(Path(spec).resolve()), str(result_path)],
                                 capture_output=True, text=True, env=env, timeout=600)
        if not result_path.is_file():
            raise SampleError("sample program produced no output: " + (execute.stderr or execute.stdout)[-2000:])
        result = load(read(result_path))
    finally:
        if owned:
            shutil.rmtree(base, ignore_errors=True)
    result["build"] = {"files": len(copied), "types": len(chosen), "sha256": digest.hexdigest(), "namespaceAnchors": anchors}
    result["description"] = {"sha256": hashlib.sha256(read(Path(description), 256 << 20)).hexdigest()}
    write_json(Path(out), result)
    failed = [r["name"] for r in result["samples"] + result["calls"] if "error" in r]
    return {
        "contract": result["contract"],
        "out": str(out),
        "samples": len(result["samples"]),
        "calls": len(result["calls"]),
        "unpack": {status: sum(1 for r in result["samples"] if r.get("unpack", "").split(":")[0] == status)
                   for status in sorted({r.get("unpack", "").split(":")[0] for r in result["samples"] if "unpack" in r})},
        "failed": failed,
        "build": result["build"],
    }
