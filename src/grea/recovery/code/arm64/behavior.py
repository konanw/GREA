"""Run selected generated bodies against an isolated AArch64 execution oracle."""

from collections import Counter
from dataclasses import dataclass
from itertools import zip_longest
import json
from pathlib import Path
import shutil
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from elftools.common.exceptions import ELFError

from grea.common import package_root
from grea.host import provider_tools
from grea.host.roslyn import resolve_toolchain
from grea.recovery.io import load, new_output, safe, write_json
from grea.recovery.output_limits import digest_file
from .android_inputs import BINARY_LIMIT, METADATA_LIMIT, pinned_bytes
from .behavior_cases import Cases, SCALARS
from .corpus import pinned
from .image import Image, RuntimeFunctions
from .layout import Layout
from .publication import verified_run
from .player_eh import scalar_null_helper


def _process(command, log, *, env, cwd, timeout):
    with log.open("w", encoding="utf-8", newline="\n") as stream:
        try:
            return subprocess.run([str(arg) for arg in command], stdout=stream, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, cwd=cwd, env=env, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            stream.write(f"\nExecution exceeded {timeout} seconds.\n")
            return None


def _compare_traces(native, managed, expected_count):
    with native.open(encoding="utf-8") as a, managed.open(encoding="utf-8") as b:
        count = 0
        for count, (left, right) in enumerate(zip_longest(a, b), start=1):
            native_row = json.loads(left) if left else None
            managed_row = json.loads(right) if right else None
            if native_row != managed_row:
                return dict(call=count - 1, native=native_row, managed=managed_row)
    if count != expected_count:
        return dict(expectedCalls=expected_count, actualCalls=count)
    return None


def _native_throws(image, rows, selected):
    runtime = RuntimeFunctions(image)
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    targets, seen = {}, set()
    pending = list(selected)
    while pending:
        mid = pending.pop()
        if mid in seen:
            continue
        seen.add(mid)
        row = rows[mid]
        pending.extend(row.get("callees", ()))
        for binding in row.get("callBindings", ()):
            if "returnedField" in binding:
                helper = binding["nullHelper"]
                if runtime.role(helper) != "NullReferenceException":
                    raise ValueError("Unverified shared getter null helper")
                targets[helper] = "NullReferenceException"
            role = binding.get("runtime")
            if role not in ("NullReferenceException", "IndexOutOfRangeException"):
                continue
            address = binding["target"]
            if address in targets:
                continue
            if runtime.role(address) != role and not (
                    role == "NullReferenceException" and scalar_null_helper(image, decoder, address)):
                raise ValueError("Unverified native exception helper in recovery ledger")
            targets[address] = role
    return targets


@dataclass
class _Inputs:
    report: dict
    cases: Cases
    bundles: dict
    paths: list[Path]


def _load_inputs(manifest, expected_manifest, run):
    manifest, run = safe(manifest), safe(run)
    request = load(pinned_bytes(manifest, expected_manifest, 1024**2))
    if (not isinstance(request, dict) or request.get("schemaVersion") != 1
            or not {"binary", "metadata", "codeRegistration", "metadataRegistration"} <= request.keys()):
        raise ValueError("Invalid ARM64 recovery request")
    report, ledger, bundles = verified_run(run)
    path, binary = pinned(manifest.parent, request["binary"], BINARY_LIMIT)
    meta_path, metadata = pinned(manifest.parent, request["metadata"], METADATA_LIMIT)
    if (report["manifestSha256"] != expected_manifest or report["binarySha256"] != request["binary"]["sha256"]
            or report["metadataSha256"] != request["metadata"]["sha256"]):
        raise ValueError("Recovery run does not match the pinned binary and metadata request")
    try:
        image = Image(binary)
        layout = Layout(metadata, image, request["codeRegistration"], request["metadataRegistration"])
    except (ELFError, struct.error, OverflowError) as error:
        raise ValueError(f"Invalid ELF or registration evidence: {error}") from error
    cases = Cases(layout, ledger, report["namespace"])
    return _Inputs(report, cases, bundles, [run, path, meta_path, manifest])


def _plan(source, *, suite, expected_suite, assemblies, boundary, relocation_hash=None):
    from copy import copy

    # Share the verified ledger and registration, never suite-dependent bindings.
    cases = copy(source.cases)
    cases.bindings = {}
    layout, report = cases.layout, source.report
    image = layout.elf
    cases.boundary_mode = boundary
    skipped = {}
    if suite:
        suite = safe(suite)
        selection = load(pinned_bytes(suite, expected_suite, 32 * 1024**2))
        sequences = cases.explicit(selection)
    else:
        sequences, skipped = cases.automatic(assemblies)
    calls = [step["method"] for sequence in sequences for step in sequence["steps"]]
    selected = sorted(set(calls))
    methods = {mid: cases.bindings[mid] for mid in selected}
    image_end = max(max(end for _, end, _, _ in image.segments),
                    max((end for _, _, end in image.writable), default=0))
    plan = dict(schemaVersion=1, binarySha256=report["binarySha256"], segments=image.segments, imageEnd=image_end,
                widths=SCALARS,
                methods=methods, sequences=sequences,
                throws=_native_throws(image, cases.rows, selected))
    if relocation_hash is None:
        plan["relocations"] = sorted(image.relocations.items())
    else:
        plan["relocationsSha256"] = relocation_hash
    from .record_copy import copy_sites
    from .scalar_eh import native_handlers

    plan["handlers"] = native_handlers(layout, cases, selected)
    plan["recordCopies"] = copy_sites(cases, selected)
    if boundary:
        from .behavior_boundary import BoundaryCases

        boundary_cases = BoundaryCases(cases, selection.get("observeCallees", ()))
        plan["boundary"] = boundary_cases.apply(sequences, int(expected_suite, 16))
    result = dict(schemaVersion=1, status="execution_failed", methods=len(selected),
                  cases=len(calls), sequences=len(sequences),
                  byAssembly=dict(Counter(method["assembly"] for method in methods.values())),
                  skipped=skipped, suiteSha256=expected_suite,
                  manifestSha256=report["manifestSha256"], metadataSha256=report["metadataSha256"],
                  binarySha256=report["binarySha256"],
                  methodsLedgerSha256=report["methodsLedgerSha256"], sourceTreeSha256=report["sourceTreeSha256"],
                  nativeMethods={str(mid): {key: method[key] for key in ("rva", "byteLength", "bodySha256")}
                                 for mid, method in sorted(cases.bindings.items()) if suite or mid in methods})
    if boundary:
        result["mode"] = "boundary"
        result["boundaryTargets"] = len(plan["boundary"]["targets"])
    return plan, result, calls


@dataclass
class _Host:
    build: Path
    dotnet: dict
    python: Path
    env: dict
    unsafe: bool = False

    @property
    def dll(self):
        return self.build / "bin/Release/net8.0/Arm64Trace.dll"

    def compiler(self):
        return [self.dotnet["dotnet"], "build", "Arm64Trace.csproj", "-c", "Release",
                "--nologo", "--disable-build-servers", f"-p:PathMap={self.build}=/_/",
                *(["-p:AllowUnsafeBlocks=true"] if self.unsafe else [])]


def _prepare_build(build, bundles):
    dotnet = resolve_toolchain()
    python = provider_tools.resolve("unicorn")
    build.mkdir()
    harness = package_root() / "tools/dotnet/Arm64Trace"
    for name in ("Arm64Trace.csproj", "Program.cs", "HeapTrace.cs", "BoundaryTrace.cs"):
        shutil.copyfile(harness / name, build / name)
    (build / "global.json").write_text(json.dumps(dict(sdk=dict(version=dotnet["sdkVersion"], rollForward="disable"))),
                                     encoding="utf-8", newline="\n")
    (build / "NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources></configuration>",
                                       encoding="utf-8", newline="\n")
    sources = build / "Sources"
    sources.mkdir()
    for name, content in bundles.items():
        (sources / name).write_bytes(content)
    env = dict(provider_tools.environment("dotnet8"), DOTNET_CLI_HOME=str(build),
               NUGET_PACKAGES=str(build / "packages"), DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
    # Only registered pointer signatures need unsafe code.
    return _Host(build, dotnet, python, env, any(b" unsafe " in content for content in bundles.values()))


def _execute(source, prepared, host, out, *, assembly_hash=None, relocations=None):
    plan, result, calls = prepared
    boundary = "boundary" in plan
    selected = plan["methods"]
    plan_file = out / "plan.json"
    write_json(plan_file, plan)
    result.update(planSha256=digest_file(plan_file), dotnetSdk=host.dotnet["sdkVersion"])
    native, managed = out / "arm64.jsonl", out / "dotnet.jsonl"
    runner = [host.python, "-I", "-X", "utf8", "-X", "faulthandler", Path(__file__).with_name("unicorn_trace.py"),
              plan_file, source.paths[1], native]
    if relocations is not None:
        runner.append(relocations)
    stages = [("unicorn", runner, 600)]
    if assembly_hash is None:
        stages.append(("dotnet-build", host.compiler(), 300))
    stages.append(("dotnet-run", [host.dotnet["dotnet"], host.dll, plan_file, managed], 300))
    for stage, command, timeout in stages:
        if stage == "dotnet-run" and assembly_hash and digest_file(host.dll) != assembly_hash:
            raise ValueError("Shared managed assembly changed before execution")
        log = out / f"{stage}.log"
        code = _process(command, log, env=host.env, cwd=host.build, timeout=timeout)
        if code != 0:
            result.update(failedStage=stage, exitCode=code, log=log.name)
            break
    else:
        if digest_file(plan_file) != result["planSha256"]:
            raise ValueError("Behavior plan changed during execution")
        actual_hash = digest_file(host.dll)
        if assembly_hash and actual_hash != assembly_hash:
            raise ValueError("Shared managed assembly changed during execution")
        info = load((out / "unicorn.log").read_bytes())
        version = provider_tools.catalog()["unicorn"]["version"]
        if "heapCalls" in info:
            result.update(heapFixtureCalls=info["heapCalls"], heapFixtureMethods=info["heapMethods"])
        if info["unicorn"] != version:
            raise ValueError("Unicorn provider version differs from its recipe")
        mismatch = _compare_traces(native, managed, len(calls))
        if boundary:
            with native.open(encoding="utf-8") as stream:
                events = [(mid, json.loads(line)["boundary"]) for mid, line in zip(calls, stream)]
            reached = {mid for mid, trace in events if trace}
            result.update(boundaryCalls=sum(len(trace) for _, trace in events),
                          methodsReachingBoundary=len(reached), methodsWithoutBoundary=sorted(set(selected) - reached),
                          boundaryHits=info["boundaryHits"])
        result.update(status="matched" if mismatch is None else "mismatch",
                      hosts=["unicorn-aarch64", "dotnet"], unicornVersion=version,
                      nativeTopLevelCalls=info["calls"], nativeTraceSha256=digest_file(native),
                      managedTraceSha256=digest_file(managed),
                      managedAssemblySha256=actual_hash)
        if mismatch is not None:
            at = mismatch.get("call")
            if at is not None and at < len(calls):
                mismatch["methodIndex"] = calls[at]
            result["firstMismatch"] = mismatch
    write_json(out / "behavior.json", result)
    return result


def verify(manifest, expected_manifest, run, output, *, suite=None, expected_suite=None, assemblies=None, boundary=False):
    if bool(suite) == bool(assemblies) or bool(suite) != bool(expected_suite):
        raise ValueError("Use a pinned --suite or one or more --assembly selections")
    if boundary and not suite:
        raise ValueError("Call-boundary verification requires a pinned --suite")
    source = _load_inputs(manifest, expected_manifest, run)
    prepared = _plan(source, suite=suite, expected_suite=expected_suite, assemblies=assemblies, boundary=boundary)
    bundles = source.bundles
    if boundary:
        from .behavior_boundary import instrument

        bindings = prepared[0]["boundary"]
        bundles = instrument(bundles, bindings["targets"], fixture_types=bindings["fixtureTypes"])
    from .stack_fixtures import reflection_adapters

    reflection_adapters(source.cases.layout, bundles, prepared[0])
    out = new_output(output, [*source.paths, *([suite] if suite else [])])
    host = _prepare_build(out / "managed", bundles)
    return _execute(source, prepared, host, out)
