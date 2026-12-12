"""Command and IL2CPP evidence adapter for the numeric method comparator."""

import argparse
import json

from grea.contracts.command import Command, structured
from grea.development.wasm_diff.compare import compare_methods, file_identity
from grea.kernel.io import load, read, safe
from grea.recovery.code.wasm.unity_method_overlay import declaration_method_name, source_evidence


def method_bindings(metadata, method_ids, source_request=None):
    wanted = set(method_ids)
    bindings = {}
    with metadata.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            index = row["metadataMethodIndex"]
            if index in wanted:
                if index in bindings:
                    raise ValueError(f"Duplicate metadata method index {index}")
                bindings[index] = row
    evidence = [file_identity(metadata)]
    if source_request:
        spec = load(read(source_request, 32 * 1024**2))
        owners = {row["typeIndex"] for row in bindings.values()}
        meta, declarations, _, functions = source_evidence(source_request.parent, spec, owners)
        evidence.append(file_identity(source_request))
        evidence.extend(file_identity(safe(source_request.parent / spec[key]["path"])) for key in ("metadata", "dump"))
        identities = {}
        for (owner, type_index, declaration), (slot, ordinal) in declarations.items():
            index = meta["types"][type_index]["methodStart"] + ordinal
            if index not in bindings:
                continue
            source = meta["methods"][index]
            row = bindings[index]
            if (source["declaringType"] != row["typeIndex"] or
                    owner != row["type"] or source["name"] != row["name"] or
                    declaration_method_name(declaration) != source["name"]):
                raise ValueError(f"IL2CPP metadata, dump and catalog disagree for method {index}")
            body, _, module = functions.get(slot, (None, None, None))
            if body:
                binding = dict(segmentSha256=module, functionIndex=body["functionIndex"], sha256=body["sha256"])
                if index in identities and identities[index] != binding:
                    raise ValueError(f"Ambiguous original WASM body for method {index}")
                identities[index] = binding
        for index, binding in identities.items():
            old = bindings[index].get("sourceBody") or {}
            if any(key in old and old[key] != value for key, value in binding.items()):
                raise ValueError(f"Catalog source body disagrees with IL2CPP mapping for method {index}")
            bindings[index]["sourceBody"] = binding
    return bindings, evidence


def run(args):
    bindings, evidence = method_bindings(safe(args.metadata), args.method_id,
                                         safe(args.source_request) if args.source_request else None)
    report = compare_methods(wasm=args.wasm, bindings=bindings, vectors=args.vectors, method_ids=args.method_id,
                             output=args.output, assemblies=args.assembly or (), source=args.source,
                             references=args.reference, assembly_name=args.assembly_name, source_evidence=evidence)
    return report, 0 if report["status"] == "matched" else 1


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wasm", action="append", required=True, help="Original WASM module; repeat for split modules")
    parser.add_argument("--metadata", required=True, help="IL2CPP method catalog JSONL")
    parser.add_argument("--source-request", help="Optional pinned IL2CPP source request to resolve missing catalog mappings")
    parser.add_argument("--method-id", type=int, action="append", required=True, help="IL2CPP metadata method index; repeat")
    parser.add_argument("--vectors", required=True, help="Numeric layouts, host bindings, ABI and input vectors JSON")
    managed = parser.add_mutually_exclusive_group(required=True)
    managed.add_argument("--assembly", action="append", help="Compiled candidate DLL; repeat for multiple assemblies")
    managed.add_argument("--source", help="C# source directory to compile as one candidate assembly")
    parser.add_argument("--assembly-name", help="Assembly name for a source build")
    parser.add_argument("--reference", action="append", default=[], help="Managed compile/runtime dependency DLL; repeat")
    parser.add_argument("--output", required=True, help="Fresh evidence directory")
    return Command("code", "wasm-method-diff", (), parser, dict(command="code", action="wasm-method-diff"),
                   "Compare numeric IL2CPP WASM methods and managed candidates bit for bit on explicit samples.",
                   structured(run))
