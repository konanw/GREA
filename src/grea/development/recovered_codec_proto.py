"""Generate protobuf schemas and checked Go mappings for recovered types."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

from grea.development.recovered_codec_go import (
    GO_TYPES, GenerationError, _bound, _cases, _closure, _field_name, _go_names, _guard, _members,
)
from grea.kernel.io import encoded, load, read

PROTO_TYPES = {
    "u8": "uint32", "i8": "int32", "u16": "uint32", "i16": "int32",
    "u32": "uint32", "i32": "int32", "u64": "uint64", "i64": "int64",
    "f32": "float", "f64": "double", "string": "string",
}
NARROW = {"u8": (0, 255), "i8": (-128, 127), "u16": (0, 65535), "i16": (-32768, 32767)}
NESTED = ("struct", "union")
GO_RESERVED = {"Reset", "String", "ProtoMessage", "Marshal", "Unmarshal", "ExtensionRangeArray", "ExtensionMap", "Descriptor"}


def generate(description, out, mapping_out, package, go_package, codec_import, roots, members=(),
             *, groups=None, import_prefix=""):
    """Render everything before writing schemas and one Go adapter package."""
    raw = read(Path(description), 256 << 20) if isinstance(description, (str, Path)) else encoded(description)
    document = load(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if document.get("contract") != "grea-recovered-codec/1":
        raise GenerationError("expected a grea-recovered-codec/1 description")
    if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", package, re.ASCII):
        raise GenerationError("invalid protobuf package")
    for path in (go_package, codec_import):
        if not re.fullmatch(r"[A-Za-z0-9_.~-]+(?:/[A-Za-z0-9_.~-]+)+", path):
            raise GenerationError(f"invalid Go import path: {path}")
    if import_prefix and not re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*", import_prefix):
        raise GenerationError("invalid proto import prefix")
    roots = sorted(set(roots))
    if not roots:
        raise GenerationError("at least one root type is required")
    types = document["types"]
    limit = _members(members, types)
    closure = _closure(types, roots, limit)
    names = _go_names(closure)
    if len(set(names.values())) != len(names):
        raise GenerationError("Go type names collide")
    groups = load(read(Path(groups))) if isinstance(groups, (str, Path)) else (groups or {})
    if not isinstance(groups, dict) or set(groups) - closure:
        raise GenerationError("groups must map selected qualified types to file names")
    files = defaultdict(list)
    for name in sorted(closure):
        file = groups.get(name, "messages")
        if not isinstance(file, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", file):
            raise GenerationError(f"{name}: invalid proto group")
        files[file].append(name)
    owners = {name: file for file, members in files.items() for name in members}

    fields = {}
    imports = defaultdict(set)
    for name in sorted(closure):
        entry = types[name]
        union = entry["kind"] == "union"
        selected = _cases(entry, name, limit) if union else entry["fields"]
        if union and (not selected or len({c["value"] for c in selected}) != len(selected)):
            raise GenerationError(f"{name}: oneof requires distinct select values")
        numbers = {c["field"]: i for i, c in enumerate(entry.get("cases", ()), 1)}
        fields[name] = _fields(name, selected, union, numbers)
        for field in fields[name]:
            if field["wire"] in NESTED and owners[name] != owners[field["type"]]:
                imports[owners[name]].add(owners[field["type"]])
    _check_imports(files, imports)
    proto = {
        file + ".proto": _schema(package, go_package, names, members, fields, types,
                                ["/".join(filter(None, (import_prefix, other + ".proto")))
                                 for other in sorted(imports[file])], digest)
        for file, members in sorted(files.items())
    }
    source = _mappings(go_package, codec_import, types, names, fields, digest)
    gofmt = shutil.which("gofmt")
    if not gofmt:
        raise GenerationError("gofmt is required to generate mappings")
    result = subprocess.run([gofmt], input=source, text=True, capture_output=True)
    if result.returncode:
        raise GenerationError(f"mapping Go formatting failed: {result.stderr.strip()}")

    outputs = ((Path(out), proto), (Path(mapping_out), {"mapping.go": result.stdout}))
    for directory, contents in outputs:
        directory.mkdir(parents=True, exist_ok=True)
        for file, body in contents.items():
            (directory / file).write_bytes(body.encode("utf-8"))
    return {
        "contract": "grea-recovered-codec-proto/1",
        "description": {"sha256": digest, "summary": document.get("summary")},
        "package": package, "goPackage": go_package, "codecImport": codec_import,
        "roots": roots, "members": {k: sorted(v) for k, v in sorted(limit.items())},
        "types": [{"type": name, "go": names[name], "file": owners[name] + ".proto",
                   "status": types[name]["status"]} for name in sorted(closure)],
        "files": {file: hashlib.sha256(body.encode("utf-8")).hexdigest()
                  for _, contents in outputs for file, body in contents.items()},
    }


def _check_imports(files, imports):
    done = set()

    def visit(file, trail):
        if file in trail:
            raise GenerationError("cyclic proto groups: " + " -> ".join((*trail, file)))
        if file not in done:
            for dep in sorted(imports[file]):
                visit(dep, (*trail, file))
            done.add(file)

    for file in sorted(files):
        visit(file, ())


def _snake(name):
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    name = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()
    return name if name and name[0].isalpha() else f"x_{name or 'field'}"


def _camel(name):
    # protoc-gen-go retains an underscore before digits or uppercase letters.
    return re.sub(r"(^|_)([a-z])", lambda match: match[2].upper(), name)


def _fields(owner, source, union, numbers):
    used, go_used, result = set(), set(GO_RESERVED), []
    for i, entry in enumerate(source, 1):
        original = entry["field"] if union else entry["name"]
        name = _snake(original)
        if union and name == "choice":
            name += "_value"
        if name in used:
            raise GenerationError(f"{owner}: fields collide on {name}")
        used.add(name)
        go = _camel(name)
        while go in go_used or "Get" + go in go_used:
            go += "_"
        go_used.update((go, "Get" + go))
        number = numbers[original] if union else i
        if number >= 19000:
            number += 1000  # protobuf reserves 19000–19999
        result.append(dict(entry, name=original, proto=name, go=go, number=number))
    return result


def _schema(package, go_package, names, members, fields, types, imports, digest):
    lines = ["// Code generated by GREA server codec-proto. DO NOT EDIT.", f"// Description sha256: {digest}",
             'syntax = "proto3";', "", f"package {package};", ""]
    lines += [f'import "{path}";' for path in imports] + ([""] if imports else [])
    lines += [f'option go_package = "{go_package}";', ""]
    for name in members:
        union = types[name]["kind"] == "union"
        lines += [f"// Recovered type {name}.", f"message {names[name]} {{"]
        if union:
            lines.append("  oneof choice {")
        for field in fields[name]:
            wire = field["wire"]
            original = field["name"]
            indent = "    " if union else "  "
            notes = []
            if wire in NARROW:
                lo, hi = NARROW[wire]
                notes.append(f"original {wire}, range {lo}..{hi}")
            if wire == "string":
                if "maxBytes" not in field:
                    raise GenerationError(f"{name}.{original}: no proved string bound")
                notes.append(f"UTF-8 limit {field['maxBytes'] - 1} bytes ({field['maxBytes']} with NUL)")
            if "array" in field:
                array = field["array"]
                notes.append(f"at most {_bound(field, name)} elements, count {array['count']}"
                             if "count" in array else f"fixed length {array['fixed']}")
            if union:
                notes.append(f"select {field['value']}")
            if "select" in field:
                notes.append(f"selector {field['select']}")
            for when in field.get("when", ()):
                notes.append(f"present when {when['field']} equals {when['equals']}")
            if notes:
                lines.append(f"{indent}// {'; '.join(notes)}.")
            scalar = names[field["type"]] if wire in NESTED else PROTO_TYPES[wire]
            repeated = "repeated " if "array" in field else ""
            lines.append(f"{indent}{repeated}{scalar} {field['proto']} = {field['number']};")
        if union:
            lines.append("  }")
        lines += ["}", ""]
    return "\n".join(lines)


def _go_scalar(field, names, protobuf):
    wire = field["wire"]
    if wire in NESTED:
        return ("*pb." if protobuf else "legacy.") + names[field["type"]]
    if not protobuf:
        return GO_TYPES[wire]
    return {"float": "float32", "double": "float64"}.get(PROTO_TYPES[wire], PROTO_TYPES[wire])


def _convert(field, src, dst, path, names, to_proto, *, ptr=False):
    wire = field["wire"]
    if wire in NESTED:
        fn = ("To" if to_proto else "From") + names[field["type"]]
        arg = f"&{src}" if to_proto and not ptr else src
        value = "*converted" if not to_proto and not ptr else "converted"
        return [f"converted, err := {fn}({arg})", "if err != nil {",
                f'return nil, fmt.Errorf("{path}: %w", err)', "}", f"{dst} = {value}"]
    lines = []
    if wire == "string":
        lines += [f"if !utf8.ValidString({src}) || len({src}) >= {field['maxBytes']} {{",
                  f'return nil, fmt.Errorf("{path}: invalid UTF-8 or exceeds {field["maxBytes"] - 1} bytes")', "}"]
    if wire in NARROW:
        if not to_proto:
            lo, hi = NARROW[wire]
            below = f"{src} < {lo} || " if lo < 0 else ""
            lines += [f"if {below}{src} > {hi} {{", f'return nil, fmt.Errorf("{path}: value %d outside {lo}..{hi}", {src})', "}"]
        src = f"{_go_scalar(field, names, to_proto)}({src})"
    if ptr and not to_proto:
        return lines + [f"converted := {src}", f"{dst} = &converted"]
    return lines + [f"{dst} = {src}"]


def _mappings(go_package, codec_import, types, names, fields, digest):
    lines = ["// Code generated by GREA server codec-proto. DO NOT EDIT.", f"// Description sha256: {digest}",
             "package mapping", "", "import (", '"fmt"', '"unicode/utf8"',
             f'pb "{go_package}"', f'legacy "{codec_import}"', ")", "",
             "var _ = fmt.Errorf", "var _ = utf8.ValidString", ""]
    for name in sorted(names):
        for to_proto in (True, False):
            typ = names[name]
            source, target = ("legacy", "pb") if to_proto else ("pb", "legacy")
            fn = ("To" if to_proto else "From") + typ
            lines += [f"func {fn}(m *{source}.{typ}) (*{target}.{typ}, error) {{",
                      f"out := new({target}.{typ})", "if m == nil { return out, nil }"]
            if types[name]["kind"] == "union":
                lines += _union(typ, fields[name], names, to_proto)
            else:
                lines += _structure(name, fields, names, to_proto)
            lines += ["return out, nil", "}", ""]
    return "\n".join(lines)


def _union(typ, fields, names, to_proto):
    if to_proto:
        lines = []
        for field in fields:
            original, go = _field_name(field["name"]), field["go"]
            nested = field["wire"] in NESTED
            source = f"m.{original}" if nested else f"*m.{original}"
            lines += [f"if m.{original} != nil {{", "if out.Choice != nil {",
                      f'return nil, fmt.Errorf("{typ}: multiple selected members")', "}",
                      f"choice := new(pb.{typ}_{go})"]
            lines += _convert(field, source, f"choice.{go}", f"{typ}.{original}", names, True, ptr=nested)
            lines += ["out.Choice = choice", "}"]
        return lines
    lines = ["switch choice := m.Choice.(type) {", "case nil:"]
    for field in fields:
        original, go = _field_name(field["name"]), field["go"]
        source = f"choice.{go}"
        condition = f"choice == nil || {source} == nil" if field["wire"] in NESTED else "choice == nil"
        lines += [f"case *pb.{typ}_{go}:", f"if {condition} {{",
                  f'return nil, fmt.Errorf("{typ}.{original}: missing oneof member")', "}"]
        lines += _convert(field, source, f"out.{original}", f"{typ}.{original}", names, False, ptr=True)
    return lines + ["default:", f'return nil, fmt.Errorf("{typ}: unsupported oneof member %T", choice)', "}"]


def _structure(name, fields, names, to_proto):
    def legacy_path(path):
        return ".".join(_field_name(part) for part in path.split("."))

    lines, checks = [], []
    by_name = {f["name"]: f for f in fields[name]}
    for field in fields[name]:
        original = _field_name(field["name"])
        go = field["go"]
        path = f"{names[name]}.{original}"
        src, dst = (f"m.{original}", f"out.{go}") if to_proto else (f"m.Get{go}()", f"out.{original}")
        legacy = "m" if to_proto else "out"
        guard = _guard(field, by_name, name).replace("m.", f"{legacy}.")
        lines += ["{"]  # each conversion owns its local variables
        if guard:
            lines.append(f"if {guard} {{")
        if "array" in field:
            array = field["array"]
            fixed = array.get("fixed")
            length = f"len({src})"
            bound = fixed if fixed is not None else _bound(field, name)
            lines += [f"if {length} > {bound} {{", f'return nil, fmt.Errorf("{path}: more than {bound} elements")', "}"]
            if "count" in array:
                count = f"{legacy}.{legacy_path(array['count'])}"
                relation = ">" if to_proto else "!="
                lines += [f"if uint64({count}) {relation} uint64({length}) {{",
                          f'return nil, fmt.Errorf("{path}: count does not match elements")', "}"]
                if to_proto:
                    length = f"int({count})"
            lines += [f"if {length} != 0 {{",
                      f"{dst} = make([]{_go_scalar(field, names, to_proto)}, {length})",
                      f"for i := range {dst} {{"]
            lines += _convert(field, f"{src}[i]", f"{dst}[i]", path, names, to_proto) + ["}", "}"]
        else:
            lines += _convert(field, src, dst, path, names, to_proto)
        if field["wire"] == "union":
            selector = f"{legacy}.{legacy_path(field['select'])}"
            union = f"{legacy}.{original}"
            validation = [f"switch int64({selector}) {{"]
            for case in fields[field["type"]]:
                validation += [f"case {case['value']}:", f"if {union}.{_field_name(case['name'])} == nil {{",
                               f'return nil, fmt.Errorf("{path}: selected member is missing or mismatched")', "}"]
            validation += ["default:", f'return nil, fmt.Errorf("{path}: unknown selector %d", {selector})', "}"]
            checks += ([f"if {guard} {{"] + validation + ["}"]) if guard else validation
        if guard:
            lines.append("}")
        lines.append("}")
    return lines + checks
