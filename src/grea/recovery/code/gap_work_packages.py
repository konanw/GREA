"""Prepare byte-pinned WASM and generated C# context for candidate gap review."""
from collections import defaultdict
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from grea.common import GreaError
from grea.host.provider_tools import executable_or_install
from grea.kernel.io import load, write_json
from grea.recovery.code.gap_catalog import MIB, gap_reasons, pin_bytes, path_for
from grea.recovery.code.wasm.iterator_owners import is_iterator_name, managed_iterator_name
from grea.recovery.code.wasm.owner_declarations import method_rows
from grea.recovery.code.wasm.owner_lowering import capture_type_name
from grea.recovery.code.wasm.unity_method_overlay import function_table, owner_names
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29, _scan_wasm
from grea.recovery.code.wasm.wasm_inspection import analysis_module, run_decompiler, select_wat
from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver

HELPER_ROLES = {
    "allocatorBindings": "IL2CPP object or array allocator",
    "classInitializerBindings": "IL2CPP class initializer",
    "exceptionBindings": "IL2CPP exception helper",
    "runtimeCheckBindings": "IL2CPP runtime check",
    "delegateBindings": "IL2CPP delegate helper",
}
RVA = re.compile(r"^[ \t]*// RVA: (0x[\da-fA-F]+|-1)\b", re.M)



def emitted_identity(row):
    """Use the candidate owner's deterministic names for generated members."""
    owner = row["type"]
    parent, _, local = owner.rpartition(".")
    capture = capture_type_name(local, row["typeIndex"])
    if capture:
        arity = local[len(local.split("`")[0]):]
        owner = ".".join(filter(None, (parent, capture + arity)))
    elif is_iterator_name(local):
        owner = managed_iterator_name(owner, row["typeIndex"])
    name = row["name"]
    if name.startswith("<"):
        name = f"GreaSourceMethod{row['metadataMethodIndex']}"
    return dict(index=row["metadataMethodIndex"], owner=owner, name=name)

def originals(base, spec, selected):
    raw = pin_bytes(base, spec["metadata"], 128 * MIB)
    metadata = _metadata_v29(raw)
    dump = pin_bytes(base, spec["dump"], 128 * MIB).decode("utf-8-sig")
    wanted = {row["typeIndex"] for row in selected.values()}
    blocks = {}
    for match in re.finditer(r"^// Namespace: [\s\S]*?(?=^// Namespace: |\Z)", dump, re.M):
        block = match[0]
        type_id = re.search(r" // TypeDefIndex: (\d+)\s*$", block, re.M)
        if type_id and int(type_id[1]) in wanted:
            index = int(type_id[1])
            if index in blocks:
                raise ValueError(f"Duplicate original declaration for type {index}")
            blocks[index] = block
    owners = {}
    names = owner_names(metadata["types"], wanted & set(range(len(metadata["types"]))))
    for index in wanted:
        if not 0 <= index < len(metadata["types"]) or index not in blocks:
            raise ValueError(f"No original declaration for type {index}")
        owners[index] = (metadata["types"][index], list(RVA.finditer(blocks[index])),
                         method_rows(metadata, metadata["types"][index], blocks[index]))
    declarations = {}
    for index, row in selected.items():
        owner, rvas, signatures = owners[row["typeIndex"]]
        ordinal = index - owner["methodStart"]
        if (not 0 <= ordinal < len(signatures) or len(rvas) != len(signatures)
                or metadata["methods"][index]["name"] != row["name"]
                or ".".join(filter(None, names[row["typeIndex"]])) != row["type"]):
            raise ValueError(f"Method ledger disagrees with original declaration: {index}")
        rva = rvas[ordinal]
        end = rvas[ordinal + 1].start() if ordinal + 1 < len(rvas) else len(blocks[row["typeIndex"]])
        suffix = blocks[row["typeIndex"]][rva.end():end]
        comment = re.search(r"/\* GenericInstMethod\s*:(.*?)\*/", suffix, re.S)
        instance = (re.search(r"^\s*\|-RVA: (0x[\da-fA-F]+) Offset: (0x[\da-fA-F]+)"
                              r" VA: (0x[\da-fA-F]+)[ \t]*\n[ \t]*\|-([^\n]+)", comment[1], re.M)
                    if comment and rva[1] == "-1" else None)
        shared = int(instance[1], 16) if instance and len({int(instance[n], 16) for n in (1, 2, 3)}) == 1 else None
        declarations[index] = dict(signature=signatures[ordinal]["signature"],
                                   rva=int(rva[1], 16) if rva[1] != "-1" else None,
                                   sharedRva=shared, sharedInstance=instance[4].strip() if shared is not None else None)
    return raw, metadata, blocks, declarations


def modules(base, spec):
    segments = spec["segments"]
    if not isinstance(segments, list) or not 1 <= len(segments) <= 8:
        raise ValueError("Expected 1..8 ordered source modules")
    image = DataImage()
    modules = {}
    total = 0
    for pin in segments:
        data = pin_bytes(base, pin, 128 * MIB)
        total += len(data)
        if total > 256 * MIB or pin["sha256"] in modules:
            raise ValueError("Source segment budget or identity exceeded")
        image.add(data)
        bodies, _, _ = _scan_wasm(data)
        if len(bodies) > 300000:
            raise ValueError("Source function count exceeds budget")
        by_index = {body["functionIndex"]: body for body in bodies}
        by_hash = defaultdict(list)
        for body in bodies:
            by_hash[body["sha256"]].append(body["functionIndex"])
        modules[pin["sha256"]] = (data, by_index, by_hash, function_table(data))
    enable_initial_memory(image, base, spec)
    return modules, image


def bind_body(source, declaration, modules):
    if source:
        segment = source["segmentSha256"]
        if segment not in modules:
            raise ValueError("Source body module is absent from the pinned source request")
        _, bodies, hashes, slots = modules[segment]
        candidates = hashes.get(source["sha256"], ())
        function = source.get("functionIndex")
        if function is None:
            at_rva = slots.get(declaration["rva"])
            function = at_rva if at_rva in candidates else candidates[0] if len(candidates) == 1 else None
        if function is None and len(candidates) > 1:
            return dict(kind="unbound", reason="Identical bytes at multiple functions without an exact slot")
        if function not in candidates:
            raise ValueError("Source body hash or function index differs from the pinned module")
        return identity("direct", segment, bodies[function])
    rva = declaration["sharedRva"]
    if rva is None:
        return dict(kind="unbound", reason="No independent source body or listed generic instance")
    hits = [(segment, bodies[slots[rva]]) for segment, (_, bodies, _, slots) in modules.items()
            if rva in slots and slots[rva] in bodies]
    if len(hits) != 1:
        return dict(kind="unbound", rva=rva, reason="Generic RVA does not identify a unique local function")
    segment, body = hits[0]
    return dict(identity("shared-generic", segment, body), rva=rva, instance=declaration["sharedInstance"])


def identity(kind, segment, body):
    return dict(kind=kind, moduleSha256=segment, functionIndex=body["functionIndex"],
                bodySha256=body["sha256"], typeSignature=body["typeSignature"])


def call_names(callees, modules, spec):
    names = defaultdict(list)
    for (segment, digest, index), labels in callees.items():
        if segment not in modules:
            continue
        candidates = modules[segment][2].get(digest, ())
        if index in candidates or index is None and len(candidates) == 1:
            key = (segment, candidates[0] if index is None else index)
            for label in labels:
                if label not in names[key] and len(names[key]) < 3:
                    names[key].append(label)
    for group, role in HELPER_ROLES.items():
        entries = spec.get(group, [])
        if group == "exceptionBindings" and isinstance(entries, dict):
            entries = entries.get("helpers", [])
        if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
            raise ValueError(f"Invalid source helper bindings: {group}")
        for entry in entries:
            helper = entry.get("sourceHelper") or entry.get("helper") or {}
            if "functionIndex" in helper:
                names[helper.get("segmentSha256"), helper["functionIndex"]].append(role)
    return names


def usage_note(resolver, value):
    if value < 4096:
        return ""
    try:
        usage = resolver.usage(value)
    except (ValueError, IndexError, KeyError, OverflowError):
        return ""
    if "text" in usage:
        return "possible string " + json.dumps(usage["text"], ensure_ascii=False)[:120]
    if usage["kind"] in ("type-info", "il2cpp-type"):
        return "possible " + usage["kind"] + " " + str(usage["type"].get("name"))
    if usage["kind"] in ("method-definition", "generic-method"):
        return f"possible method {usage.get('owner')}.{usage.get('name')}"
    return "possible " + usage["kind"]


def listing(wat, bound, names, resolver):
    """Number WAT instructions while retaining WABT's exact text and immediates."""
    segment, function = bound["moduleSha256"], bound["functionIndex"]
    header = f";; function {function} in segment {segment[:12]}"
    if bound["kind"] == "shared-generic":
        header += f"; shared generic instantiation body at RVA 0x{bound['rva']:X}"
    lines = [header]
    number = 0
    wat_lines = wat.splitlines()
    for at, line in enumerate(wat_lines):
        if at == len(wat_lines) - 1 and line.endswith(")"):
            line = line[:-1]
        stripped = line.strip()
        if stripped.startswith(("(", ")")):
            lines.append(line)
            continue
        if not stripped:
            continue
        note = ""
        if match := re.match(r"call (\d+)\b", stripped):
            note = " | ".join(names.get((segment, int(match[1])), ()))
        elif match := re.match(r"i32\.const (-?\d+)\b", stripped):
            note = usage_note(resolver, int(match[1]) & 0xffffffff)
        note = (" ;; " + note.replace("\n", "\\n").replace("\r", "\\r")) if note else ""
        lines.append(f"{number:5d}  {line}{note}")
        number += 1
    lines.append(f"{number:5d}      end ;; function expression")
    return "\n".join(lines) + "\n"


def render_bodies(bound, modules, names, resolver):
    selections = defaultdict(dict)
    for body in bound.values():
        if body["kind"] != "unbound":
            selections[body["moduleSha256"]][body["functionIndex"]] = body["bodySha256"]
    views = {}
    if selections:
        try:
            tool = executable_or_install("wasm2wat", "wabt")
        except GreaError as error:
            raise ValueError(f"WABT static disassembly provider unavailable: {error}") from error
        with TemporaryDirectory(prefix="grea-gap-wat-") as temp:
            module = Path(temp) / "selected.wasm"
            for segment, selection in selections.items():
                reduced, _ = analysis_module(modules[segment][0], [
                    dict(functionIndex=index, sha256=digest) for index, digest in selection.items()])
                module.write_bytes(reduced)
                wat = run_decompiler(tool, module, ("--no-debug-names",))
                views.update({(segment, index): text for index, text in select_wat(wat, selection).items()})
    result = {}
    for index, body in bound.items():
        if body["kind"] == "unbound":
            result[index] = ";; No WASM body bound: " + body["reason"] + "\n"
        else:
            result[index] = listing(views[body["moduleSha256"], body["functionIndex"]], body, names, resolver)
    return result



def package_evidence(source_base, source_request, selected, callees):
    from grea.recovery.code.wasm.source_adapter import expand

    base = path_for(source_base, source_request).parent
    spec = expand(load(pin_bytes(source_base, source_request)), base)
    raw, metadata, blocks, declarations = originals(base, spec, selected)
    wasm, image = modules(base, spec)
    resolver = Resolver(image, metadata, spec["metadataRegistrationAddress"], raw, cache_types=True)
    bound = {i: bind_body(row.get("sourceBody"), declarations[i], wasm) for i, row in selected.items()}
    listings = render_bodies(bound, wasm, call_names(callees, wasm, spec), resolver)
    return blocks, declarations, bound, listings


def write_package(folder, row, declaration, bound, wat, owner, current, dump):
    index = row["metadataMethodIndex"]
    folder.mkdir()
    for name, text in (("owner.cs", owner), ("current.cs", current), ("dump.cs", dump), ("body.wat.txt", wat)):
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    reasons = "\n".join("- " + reason for reason in gap_reasons(row))
    (folder / "task.md").write_text(
        f"# Method {index}: {row['type']}.{row['name']}\n\n"
        f"Status: `{row['status']}`. Assembly: `{row['assembly']}`.\n\n"
        f"Original declaration: `{declaration['signature']}`.\n\n"
        f"Source body: `{bound['kind']}`. Exact identity is in `package.json`.\n\n"
        f"## Primary blockers\n\n{reasons}\n\n"
        "## Review deliverables\n\n"
        "Use the original declaration, numbered WASM instructions and generated owner. "
        "Metadata annotations are lookup candidates, and a shared body describes the listed instantiation.\n\n"
        "- Write only the statements between the braces in `body.cs.txt`.\n"
        "- For a reviewed constructor call, put `: base(...)` or `: this(...)` in `initializer.txt`. "
        "An empty file removes the explicit call.\n"
        "- In `evidence.md`, map statements, field offsets and calls to the instruction ranges and source identities. "
        "For reviewed field initializers, put the complete C# field declaration in backticks in the first table column.\n"
        "- Record unresolved behavior and its instruction ranges in `blocked.md` for the reviewer.\n",
        encoding="utf-8", newline="\n")
    write_json(folder / "package.json", dict(schemaVersion=1, metadataMethodIndex=index, typeIndex=row["typeIndex"],
                                          type=row["type"], name=row["name"], assembly=row["assembly"],
                                          target=row["target"], original=declaration, sourceBody=bound))
