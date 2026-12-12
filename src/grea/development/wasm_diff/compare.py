"""Run exact numeric method probes without a Unity editor or Player."""

from bisect import bisect_right
from time import monotonic

from grea.kernel.io import load, new_output, read, safe, sha, write_json
from grea.kernel.output_limits import digest_file

from .binary import Module, Projection, Unsupported
from .native import compile_group, execute
from .tools import TARGETS, build, discover, run
from .vectors import Layouts, Method, integer

PAGE = 65536


def file_identity(path):
    return dict(path=str(path), sha256=digest_file(path), bytes=path.stat().st_size)


def checked_function(module, index, expected):
    actual = sha(module.body(index))
    if expected != actual:
        raise ValueError(f"WASM function {index} body hash differs: expected {expected}, got {actual}")


def make_host(module, modules, spec):
    if module.has_start:
        raise Unsupported("WASM start function requires runtime initialization")
    if len(module.memories) > 1:
        raise Unsupported("Only one wasm32 memory is supported")
    pages = module.memories[0][0] if module.memories else 1
    sources = [module]
    if module.memory_import:
        link = spec.get("memorySource", {})
        source = modules.get(link.get("sha256"))
        if (not source or source.memory_import or source.has_start or len(source.memories) != 1 or
                source.exports.get(link.get("export")) != (2, 0)):
            raise Unsupported(f"Unbound wasm32 memory import {'.'.join(module.memory_import)}")
        imported_min, imported_max = module.memories[0]
        pages, maximum = source.memories[0]
        if pages < imported_min or imported_max is not None and (maximum is None or maximum > imported_max):
            raise ValueError("WASM memory import limits differ from its declared source")
        sources.insert(0, source)
    if not 1 <= pages <= 32768:
        raise Unsupported("Initial memory must be 1..32768 wasm32 pages")
    scratch_bytes = integer(spec.get("scratchBytes", min(PAGE, pages * PAGE - 4096)),
                            256, 1024 * 1024, "Scratch size")
    scratch = integer(spec.get("scratchAddress", pages * PAGE - scratch_bytes),
                      16, pages * PAGE - scratch_bytes, "Scratch address")
    if scratch % 16 or scratch_bytes % 16:
        raise ValueError("Scratch address and size must be 16-byte aligned")
    stack = spec.get("stackGlobal")
    if stack is not None:
        integer(stack, 0, len(module.globals) - 1, "Stack global index")
    globals_ = {}
    for row in spec.get("globals", []):
        index = integer(row["index"], 0, len(module.globals) - 1, "Global index")
        binding = module.globals[index].binding
        width = {0x7f: 32, 0x7e: 64}.get(module.globals[index].kind)
        if not width or binding != (row["module"], row["name"]) or index in globals_ or index == stack:
            raise ValueError(f"Invalid or duplicate numeric import binding for global {index}")
        globals_[index] = integer(row["value"], -(1 << (width - 1)), (1 << width) - 1, "Global initializer")
    blocked = {}
    for row in spec.get("blockedFunctions", []):
        index = integer(row["functionIndex"], 0, len(module.function_types) - 1, "Blocked helper index")
        checked_function(module, index, row["sha256"])
        if index in blocked or not isinstance(row["reason"], str) or not row["reason"].strip():
            raise ValueError("A distinct blocked function requires a reason")
        blocked[index] = row["reason"]
    host = dict(scratchAddress=scratch, scratchBytes=scratch_bytes, stackGlobal=stack, globals=globals_,
                blockedFunctions=blocked)
    explicit = [(integer(row["address"], 1, pages * PAGE - 1, "Static byte address"), bytes.fromhex(row["hex"]))
                for row in spec.get("staticMemory", [])]
    active = [r for source in sources for r in source.data_ranges()] if spec.get("useActiveData", True) else []
    for address, data in [*active, *explicit]:
        end = address + len(data)
        if not len(data) or end > pages * PAGE:
            raise ValueError("Static region outside source memory or empty")
        if address < scratch + scratch_bytes and end > scratch:
            raise ValueError("Static memory and scratch space overlap")
    # Merge overlapping source ranges in application order, then apply any
    # explicit warm-state bytes. Gaps remain inaccessible.
    ordered = [*active, *explicit]
    spans = []
    for start, finish in sorted((address, address + len(data)) for address, data in ordered):
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(finish, spans[-1][1]))
        else:
            spans.append((start, finish))
    if sum(end - start for start, end in spans) > 32 * 1024**2:
        raise ValueError("Static memory exceeds the host byte budget")
    starts = [start for start, _ in spans]
    patches = [bytearray(end - start) for start, end in spans]
    for address, data in ordered:
        dest = bisect_right(starts, address) - 1
        offset = address - starts[dest]
        patches[dest][offset:offset + len(data)] = data
    return Projection(module, host, pages), list(zip(starts, patches))


def record(index, binding=None):
    row = dict(metadataMethodIndex=index, sampleCount=0, comparedCount=0, matchingCount=0,
               firstDifference=None, firstError=None)
    if binding:
        row.update(type=binding["type"], name=binding["name"], assembly=binding.get("assembly"),
                   sourceBody=binding.get("sourceBody"))
    return row


def reconcile(row, method, original, candidate):
    labels = [arg.label for arg in method.outputs]
    for index, ((wasm, wasm_error), managed) in enumerate(zip(original, candidate, strict=True)):
        error = wasm_error or managed["error"]
        if error:
            if row["firstError"] is None:
                row["firstError"] = dict(sampleIndex=index, input=method.samples[index][0],
                                         side="wasm" if wasm_error else "managed", reason=error)
            continue
        row["comparedCount"] += 1
        expected = dict(zip(labels, wasm, strict=True))
        actual = dict(zip(labels, managed["values"], strict=True))
        if expected == actual:
            row["matchingCount"] += 1
        elif row["firstDifference"] is None:
            row["firstDifference"] = dict(sampleIndex=index, input=method.samples[index][0],
                                          wasm=expected, managed=actual)
    row["status"] = ("incomplete" if row["firstError"] else
                     "different" if row["firstDifference"] else "matched")


def compare_methods(*, wasm, bindings, vectors, method_ids, output, assemblies=(), source=None,
                    references=(), assembly_name=None, source_evidence=()):
    """Compare selected method IDs and return the on-disk JSON report as a dict.

    bindings are the IL2CPP catalog rows, including each resolved sourceBody.
    Job setup errors raise. Individual unavailable methods and traps are
    recorded alongside supported methods. Only report status 'matched' passes.
    """
    started = monotonic()
    wasm = tuple(map(safe, wasm))
    vectors = safe(vectors)
    assemblies = tuple(map(safe, assemblies))
    references = tuple(map(safe, references))
    source = safe(source) if source else None
    if bool(source) == bool(assemblies):
        raise ValueError("Specify assemblies or a source directory")
    if (source and not source.is_dir()) or any(p.suffix.lower() != ".dll" or not p.is_file() for p in (*assemblies, *references)):
        raise ValueError("Expected a source directory and/or existing managed DLL inputs")
    if not source and assembly_name is not None:
        raise ValueError("Assembly name applies only to a source build")
    if not 1 <= len(wasm) <= 8 or not 1 <= len(method_ids) <= 512 or len(set(method_ids)) != len(method_ids):
        raise ValueError("Expected 1..8 WASM modules and 1..512 distinct method IDs")
    for index in method_ids:
        integer(index, 0, 0x7fffffff, "Metadata method index")
    spec = load(read(vectors, 8 * 1024**2))
    if spec["schemaVersion"] != 1:
        raise ValueError("Expected vector schemaVersion 1")
    modules = {}
    for path in wasm:
        module = Module(read(path, 256 * 1024**2))
        if module.digest in modules:
            raise ValueError("Duplicate WASM module identity")
        modules[module.digest] = module
    layouts = Layouts(spec.get("types", {}))
    rows = {}
    groups = {}
    for index in method_ids:
        binding = bindings.get(index)
        row = rows[index] = record(index, binding)
        try:
            if not binding or not (body := binding.get("sourceBody")) or "functionIndex" not in body:
                raise Unsupported("No resolved IL2CPP method-to-WASM binding")
            digest = body["segmentSha256"]
            if digest not in modules:
                raise Unsupported("Method is located in a different WASM module")
            module = modules[digest]
            func = integer(body["functionIndex"], 0, len(module.function_types) - 1, "Function index")
            checked_function(module, func, body["sha256"])
            method_spec = spec["methods"].get(str(index))
            if method_spec is None:
                raise Unsupported("No input vectors or ABI for this method")
            method = Method(method_spec, binding, layouts, spec.get("seed", 0))
            row.update(sampleCount=len(method.samples), seed=method.seed,
                       target=dict(assembly=method.assembly, type=method.owner, method=method.name),
                       outputFields={arg.label: arg.layout.managed() for arg in method.outputs})
            if module.signature(func) != method.signature():
                raise Unsupported(f"Declared ABI {method.signature()} differs from source signature {module.signature(func)}")
            groups.setdefault(digest, []).append((method, func))
        except Unsupported as error:
            row.update(status="unsupported", firstError=dict(reason=str(error)))
        except (TypeError, ValueError, KeyError) as error:
            row.update(status="invalid", firstError=dict(reason=str(error)))
    inputs = [*wasm, vectors, *assemblies, *references, *([source] if source else []),
              *(safe(row["path"]) for row in source_evidence)]
    out = new_output(output, inputs)
    tool_versions = {}
    build_files = []
    tools = None
    if groups:
        tools = discover(out)
        tool_versions = tools.versions
        for path in wasm:
            run([tools.validate, path], out)
        if source:
            build_files = sorted(safe(p) for p in source.rglob("*.cs"))
            if not build_files:
                raise ValueError("Source directory contains no C# source files")
            name = assembly_name or "GreaDiffCandidate"
            if not name or not all(ch.isalnum() or ch in "_-." for ch in name):
                raise ValueError("Assembly name must contain only letters, digits, '_', '-' or '.'")
            assemblies = (build(tools, out / "candidate", build_files, references, name=name),)
        runner = build(tools, out / "managed-probe", [TARGETS / "managed.cs"], name="GreaDiffProbe", executable=True)
    for digest, group in groups.items():
        try:
            projection, patches = make_host(modules[digest], modules, spec.get("hosts", {}).get(digest, {}))
        except (Unsupported, ValueError, KeyError, TypeError) as error:
            for method, _ in group:
                rows[method.index].update(status="unsupported" if isinstance(error, Unsupported) else "invalid",
                                          firstError=dict(reason=str(error)))
            continue
        supported = []
        for method, func in group:
            try:
                if func in projection.host["blockedFunctions"]:
                    raise Unsupported("Selected method is a host-bound runtime helper")
                projection.exports[method.index] = projection.function(func)
                supported.append(method)
            except Unsupported as error:
                rows[method.index].update(status="unsupported", firstError=dict(reason=str(error)))
        if not supported:
            continue
        folder = out / digest
        native, static, native_inputs = compile_group(tools, folder, projection, supported, patches)
        for method in supported:
            row = rows[method.index]
            request = folder / f"{method.index}.managed-input.json"
            managed_out = folder / f"{method.index}.managed-output.json"
            try:
                original = list(execute(native, static, native_inputs, method, projection.rejections))
                active = [i for i, (_, error) in enumerate(original) if error is None]
                managed = [None] * len(original)
                if active:
                    write_json(request, dict(assemblies=list(map(str, assemblies)), references=list(map(str, references)),
                                             method=method.managed(active)))
                    run([tools.dotnet, runner, request, managed_out], folder, timeout=45)
                    results = load(read(managed_out, 32 * 1024**2))
                    for index, result in zip(active, results, strict=True):
                        managed[index] = result
                reconcile(row, method, original, managed)
            except (ValueError, TypeError, KeyError) as error:
                row.update(status="incomplete", firstError=dict(reason=str(error)))
    report_path = out / "wasm-method-diff.json"
    methods = list(rows.values())
    report = dict(schemaVersion=1, status="matched" if all(r["status"] == "matched" for r in methods) else "findings",
                  report=str(report_path), toolchain=tool_versions,
                  inputs=dict(wasm=[file_identity(path) for path in wasm], metadata=list(source_evidence),
                              vectors=file_identity(vectors), assemblies=[file_identity(p) for p in assemblies],
                              references=[file_identity(p) for p in references],
                              sourceFiles=[file_identity(p) for p in build_files]),
                  methods=methods, methodCount=len(methods), matchedMethods=sum(r["status"] == "matched" for r in methods),
                  sampleCount=sum(r["sampleCount"] for r in methods),
                  comparedCount=sum(r["comparedCount"] for r in methods),
                  matchingCount=sum(r["matchingCount"] for r in methods), elapsedSeconds=round(monotonic() - started, 3))
    write_json(report_path, report)
    return report
