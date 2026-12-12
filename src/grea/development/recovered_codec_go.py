"""Generate Go encoders and decoders from a recovered codec description.

The description comes from :mod:`grea.development.recovered_codec`.  Only the
closure of the requested root types is generated; a union can be limited to
named members so a server links the messages it serves instead of thousands
of unrelated ones.  Types whose description is not proved by at least one
recovered direction are refused, never approximated.
"""

from __future__ import annotations

import hashlib
import keyword
import re
import shutil
import subprocess
from pathlib import Path

from grea.kernel.io import encoded, load, read

USABLE = ("proved", "single")
GO_TYPES = {
    "u8": "uint8", "i8": "int8", "u16": "uint16", "i16": "int16", "u32": "uint32", "i32": "int32",
    "u64": "uint64", "i64": "int64", "f32": "float32", "f64": "float64", "string": "string",
}
METHOD = {
    "u8": "U8", "i8": "I8", "u16": "U16", "i16": "I16", "u32": "U32", "i32": "I32",
    "u64": "U64", "i64": "I64", "f32": "F32", "f64": "F64",
}
RESERVED_FIELDS = {"Encode", "Decode"}


class GenerationError(ValueError):
    pass


def generate(description, out, package, roots, members=(), prefix="codec"):
    """Write ``<prefix>_runtime.go`` and ``<prefix>_types.go`` into ``out``."""
    if isinstance(description, (str, Path)):
        raw = read(Path(description), 256 << 20)
        document = load(raw)
        digest = hashlib.sha256(raw).hexdigest()
    else:
        document = description
        digest = hashlib.sha256(encoded(document)).hexdigest()
    if document.get("contract") != "grea-recovered-codec/1":
        raise GenerationError("expected a grea-recovered-codec/1 description")
    if not re.fullmatch(r"[a-z][a-z0-9]*", package):
        raise GenerationError("package must be a lowercase Go identifier")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", prefix):
        raise GenerationError("prefix must be lowercase letters, digits or underscores")
    types = document["types"]
    limit = _members(members, types)
    closure = _closure(types, roots, limit)
    names = _go_names(closure)
    body = _render_types(types, closure, names, limit, digest, sorted(roots))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    files = {f"{prefix}_runtime.go": _runtime(package), f"{prefix}_types.go": f"package {package}\n\n" + body}
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    gofmt = shutil.which("gofmt")
    if gofmt:
        subprocess.run([gofmt, "-w", *(str(out / name) for name in files)], check=True, capture_output=True)
        files = {name: (out / name).read_text(encoding="utf-8") for name in files}
    return {
        "contract": "grea-recovered-codec-go/1",
        "description": {"sha256": digest, "summary": document.get("summary")},
        "package": package,
        "roots": sorted(roots),
        "members": {k: sorted(v) for k, v in sorted(limit.items())},
        "types": [{"type": t, "go": names[t], "status": types[t]["status"], "evidence": types[t].get("evidence", [])}
                  for t in sorted(closure)],
        "formatted": bool(gofmt),
        "files": {name: hashlib.sha256(text.encode("utf-8")).hexdigest() for name, text in sorted(files.items())},
    }


def _members(members, types):
    limit: dict = {}
    for item in members:
        union, _, field = item.rpartition(".")
        if not union or union not in types or types[union]["kind"] != "union":
            raise GenerationError(f"member {item} does not name a union member")
        if not any(c["field"] == field for c in types[union]["cases"]):
            raise GenerationError(f"union {union} has no member {field}")
        limit.setdefault(union, set()).add(field)
    return limit


def _closure(types, roots, limit):
    pending, seen = list(roots), set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        entry = types.get(name)
        if entry is None:
            raise GenerationError(f"type {name} is not in the description")
        if entry["status"] not in USABLE:
            raise GenerationError(f"type {name} is {entry['status']}: {entry.get('unusable') or entry.get('conflict')}")
        seen.add(name)
        if entry["kind"] == "struct":
            for f in entry["fields"]:
                if f["wire"] in ("struct", "union"):
                    pending.append(f["type"])
        else:
            for case in _cases(entry, name, limit):
                if case.get("status") == "unusable":
                    raise GenerationError(f"{name}.{case['field']} is unusable: {case.get('reason')}")
                if case["wire"] in ("struct", "union"):
                    pending.append(case["type"])
    return seen


def _cases(entry, name, limit):
    allowed = limit.get(name)
    return [c for c in entry["cases"] if allowed is None or c["field"] in allowed]


def _go_names(closure):
    short = {}
    for name in closure:
        short.setdefault(_exported(name.rsplit(".", 1)[-1]), []).append(name)
    names = {}
    for base, owners in short.items():
        for owner in owners:
            names[owner] = base if len(owners) == 1 else _exported(owner.replace(".", "_"))
    return names


def _exported(name):
    text = re.sub(r"\W", "_", name)
    if not text or not text[0].isalpha():
        text = "X" + text
    text = text[0].upper() + text[1:]
    return text + "_" if keyword.iskeyword(text) else text


def _field_name(name):
    go = _exported(name)
    return go + "_" if go in RESERVED_FIELDS else go


def _go_type(f, names):
    base = names[f["type"]] if f["wire"] in ("struct", "union") else GO_TYPES[f["wire"]]
    return "[]" + base if "array" in f else base


def _bound(f, owner):
    array = f["array"]
    bound = array.get("max") if array.get("max") is not None else array.get("capacity")
    if bound is None:
        raise GenerationError(f"{owner}.{f['name']} has no proved element bound")
    return bound


def _select(path, fields_by_name, owner):
    parts = path.split(".")
    if parts[0] not in fields_by_name:
        raise GenerationError(f"{owner} selector {path} is not a field")
    return "m." + ".".join(_field_name(p) for p in parts)


def _render_types(types, closure, names, limit, digest, roots):
    lines = [
        "// Code generated by GREA server codec-go. DO NOT EDIT.",
        f"// Description sha256: {digest}",
        f"// Roots: {', '.join(roots)}",
        "",
        "import \"fmt\"",
        "",
        "var _ = fmt.Errorf",
        "",
    ]
    consts = []
    for name in sorted(closure, key=lambda n: names[n]):
        entry = types[name]
        if entry["kind"] == "struct":
            lines.extend(_render_struct(name, entry, names))
        else:
            cases = _cases(entry, name, limit)
            lines.extend(_render_union(name, cases, names))
            for case in cases:
                consts.append(f"\t{names[name]}Select{_field_name(case['field'])} int64 = {case['value']}")
    if consts:
        lines[7:7] = ["const ("] + consts + [")", ""]
    return "\n".join(lines).rstrip() + "\n"


def _render_struct(name, entry, names):
    go = names[name]
    fields = entry["fields"]
    by_name = {f["name"]: f for f in fields}
    out = [f"// {go} mirrors {name} ({entry['status']}, evidence: {', '.join(entry.get('evidence', [])) or 'none'}).",
           f"type {go} struct {{"]
    for f in fields:
        out.append(f"\t{_field_name(f['name'])} {_go_type(f, names)}")
    out += ["}", ""]
    enc, dec = [], []
    for f in fields:
        e, d = _field_code(go, f, by_name, names)
        guard = _guard(f, by_name, go)
        if guard:
            enc += [f"\tif {guard} {{"] + ["\t" + x for x in e] + ["\t}"]
            dec += [f"\tif {guard} {{"] + ["\t" + x for x in d] + ["\t}"]
        else:
            enc += e
            dec += d
    patches = entry.get("patches", [])
    out.append(f"func (m *{go}) Encode(w *Writer) error {{")
    if patches:
        out.append("\tstart := w.Len()")
    out += enc
    for p in patches:
        value = "uint{0}(w.Len() - start)".format(16 if p["wire"] in ("u16", "i16") else 32) if p["value"] == "length" else str(p["value"])
        out.append(f"\tw.patch{METHOD[p['wire']]}(start+{p['offset']}, {value})")
    out += ["\treturn nil", "}", ""]
    out.append(f"func (m *{go}) Decode(r *Reader) error {{")
    if patches:
        out.append("\tstart := r.Pos()")
    out += dec
    for p in patches:
        expect = "uint{0}(r.Pos() - start)".format(16 if p["wire"] in ("u16", "i16") else 32) if p["value"] == "length" else str(p["value"])
        out.append(f"\tif r.Err() == nil && r.at{METHOD[p['wire']]}(start+{p['offset']}) != {expect} {{")
        out.append(f"\t\treturn r.fail(\"{go}\", \"header word at offset {p['offset']} does not match\")")
        out.append("\t}")
    out += ["\treturn r.Err()", "}", ""]
    return out


def _guard(f, by_name, owner):
    conds = []
    for when in f.get("when", []):
        if when["field"].split(".")[0] not in by_name:
            raise GenerationError(f"{owner}.{f['name']} condition names unknown field {when['field']}")
        conds.append(f"m.{'.'.join(_field_name(p) for p in when['field'].split('.'))} == {when['equals']}")
    return " && ".join(conds)


def _field_code(owner, f, by_name, names):
    go = _field_name(f["name"])
    path = f"{owner}.{f['name']}"
    if "array" in f:
        array = f["array"]
        elem = names[f["type"]] if f["wire"] in ("struct", "union") else GO_TYPES[f["wire"]]
        if f["wire"] == "union":
            raise GenerationError(f"{path} is an array of unions")
        if "count" in array:
            count = "int(m." + ".".join(_field_name(p) for p in array["count"].split(".")) + ")"
            bound = _bound(f, owner)
            enc = [f"\tif n := {count}; n < 0 || n > {bound} || n > len(m.{go}) {{",
                   f"\t\treturn &CodecError{{Path: \"{path}\", Reason: fmt.Sprintf(\"count %d outside 0..min({bound}, %d)\", n, len(m.{go}))}}",
                   "\t}",
                   f"\tfor i := 0; i < {count}; i++ {{"]
            dec = ["\tif r.Err() != nil {", "\t\treturn r.Err()", "\t}",
                   f"\tif n := {count}; n < 0 || n > {bound} {{",
                   f"\t\treturn r.fail(\"{path}\", fmt.Sprintf(\"count %d outside 0..{bound}\", n))",
                   "\t}",
                   f"\tm.{go} = make([]{elem}, {count})",
                   f"\tfor i := range m.{go} {{"]
        else:
            fixed = array["fixed"]
            # The recovered constructor allocates the fixed array; missing elements are its zero values.
            enc = [f"\tif len(m.{go}) > {fixed} {{",
                   f"\t\treturn &CodecError{{Path: \"{path}\", Reason: \"holds at most {fixed} elements\"}}",
                   "\t}",
                   f"\tfixed{go} := make([]{elem}, {fixed})",
                   f"\tcopy(fixed{go}, m.{go})",
                   f"\tfor i := range fixed{go} {{"]
            dec = [f"\tm.{go} = make([]{elem}, {fixed})", f"\tfor i := range m.{go} {{"]
            enc += ["\t" + x for x in _single_encode(f, f"fixed{go}[i]", path)] + ["\t}"]
            dec += ["\t" + x for x in _single_decode(f, f"m.{go}[i]", path)] + ["\t}"]
            return enc, dec
        enc += ["\t" + x for x in _single_encode(f, f"m.{go}[i]", path)] + ["\t}"]
        dec += ["\t" + x for x in _single_decode(f, f"m.{go}[i]", path)] + ["\t}"]
        return enc, dec
    if f["wire"] == "union":
        select = "int64(" + _select(f["select"], by_name, owner) + ")"
        return ([f"\tif err := m.{go}.Encode({select}, w); err != nil {{", "\t\treturn err", "\t}"],
                [f"\tif err := m.{go}.Decode({select}, r); err != nil {{", "\t\treturn err", "\t}"])
    return _single_encode(f, f"m.{go}", path), _single_decode(f, f"m.{go}", path)


def _single_encode(f, target, path):
    wire = f["wire"]
    if wire == "struct":
        return [f"\tif err := {target}.Encode(w); err != nil {{", "\t\treturn err", "\t}"]
    if wire == "string":
        return [f"\tif err := w.String({target}, {f['maxBytes']}); err != nil {{",
                f"\t\treturn &CodecError{{Path: \"{path}\", Reason: err.Error()}}", "\t}"]
    return [f"\tw.{METHOD[wire]}({target})"]


def _single_decode(f, target, path):
    wire = f["wire"]
    if wire == "struct":
        return [f"\tif err := {target}.Decode(r); err != nil {{", "\t\treturn err", "\t}"]
    if wire == "string":
        return [f"\t{target} = r.String({f['maxBytes']}, \"{path}\")"]
    return [f"\t{target} = r.{METHOD[wire]}()"]


def _render_union(name, cases, names):
    go = names[name]
    for case in cases:
        if case["wire"] == "string":
            raise GenerationError(f"{name}.{case['field']} is a string member without a proved bound")
    out = [f"// {go} mirrors the union {name}; only generated members are accepted.", f"type {go} struct {{"]
    for case in cases:
        member = names[case["type"]] if case["wire"] in ("struct", "union") else GO_TYPES[case["wire"]]
        out.append(f"\t{_field_name(case['field'])} *{member}")
    out += ["}", "", f"func (m *{go}) Encode(selector int64, w *Writer) error {{", "\tswitch selector {"]
    for case in cases:
        field = _field_name(case["field"])
        out += [f"\tcase {case['value']}:", f"\t\tif m.{field} == nil {{",
                f"\t\t\treturn &CodecError{{Path: \"{go}.{field}\", Reason: \"selected member is nil\"}}", "\t\t}"]
        if case["wire"] == "struct":
            out.append(f"\t\treturn m.{field}.Encode(w)")
        else:
            out += [f"\t\tw.{METHOD[case['wire']]}(*m.{field})", "\t\treturn nil"]
    out += ["\t}", f"\treturn &UnknownSelectError{{Union: \"{go}\", Selector: selector}}", "}", "",
            f"func (m *{go}) Decode(selector int64, r *Reader) error {{", "\tswitch selector {"]
    for case in cases:
        field = _field_name(case["field"])
        member = names[case["type"]] if case["wire"] in ("struct", "union") else GO_TYPES[case["wire"]]
        out += [f"\tcase {case['value']}:", f"\t\tm.{field} = new({member})"]
        if case["wire"] == "struct":
            out.append(f"\t\treturn m.{field}.Decode(r)")
        else:
            out += [f"\t\t*m.{field} = r.{METHOD[case['wire']]}()", "\t\treturn r.Err()"]
    out += ["\t}", f"\treturn &UnknownSelectError{{Union: \"{go}\", Selector: selector}}", "}", ""]
    return out


def _runtime(package):
    return RUNTIME.replace("__PACKAGE__", package)


RUNTIME = '''// Code generated by GREA server codec-go. DO NOT EDIT.

// Package __PACKAGE__ holds the binary codec recovered from the client's
// pack/unpack methods: big-endian integers, IEEE-754 floats stored as the
// integer of the same width, and strings as a u32 byte length that counts one
// trailing NUL, followed by the UTF-8 bytes and that NUL.
package __PACKAGE__

import (
	"encoding/binary"
	"fmt"
	"math"
)

// CodecError reports a value the recovered codec would reject.
type CodecError struct {
	Path   string
	Reason string
}

func (e *CodecError) Error() string { return e.Path + ": " + e.Reason }

// UnknownSelectError reports a union selector that has no generated member.
type UnknownSelectError struct {
	Union    string
	Selector int64
}

func (e *UnknownSelectError) Error() string {
	return fmt.Sprintf("%s: selector %d has no generated member", e.Union, e.Selector)
}

// Writer appends encoded values.
type Writer struct{ buf []byte }

func NewWriter(capacity int) *Writer { return &Writer{buf: make([]byte, 0, capacity)} }
func (w *Writer) Bytes() []byte     { return w.buf }
func (w *Writer) Len() int          { return len(w.buf) }
func (w *Writer) U8(v uint8)        { w.buf = append(w.buf, v) }
func (w *Writer) I8(v int8)         { w.buf = append(w.buf, byte(v)) }
func (w *Writer) U16(v uint16)      { w.buf = binary.BigEndian.AppendUint16(w.buf, v) }
func (w *Writer) I16(v int16)       { w.U16(uint16(v)) }
func (w *Writer) U32(v uint32)      { w.buf = binary.BigEndian.AppendUint32(w.buf, v) }
func (w *Writer) I32(v int32)       { w.U32(uint32(v)) }
func (w *Writer) U64(v uint64)      { w.buf = binary.BigEndian.AppendUint64(w.buf, v) }
func (w *Writer) I64(v int64)       { w.U64(uint64(v)) }
func (w *Writer) F32(v float32)     { w.U32(math.Float32bits(v)) }
func (w *Writer) F64(v float64)     { w.U64(math.Float64bits(v)) }

// String writes s; an empty string is a length of one and a single NUL.
func (w *Writer) String(s string, maxBytes int) error {
	size := len(s)
	if size == 0 || s[size-1] != 0 {
		size++
	}
	if size > maxBytes {
		return fmt.Errorf("string of %d bytes exceeds %d", size, maxBytes)
	}
	w.U32(uint32(size))
	w.buf = append(w.buf, s...)
	if len(s) == 0 || s[len(s)-1] != 0 {
		w.buf = append(w.buf, 0)
	}
	return nil
}

func (w *Writer) patchU16(at int, v uint16) { binary.BigEndian.PutUint16(w.buf[at:], v) }
func (w *Writer) patchU32(at int, v uint32) { binary.BigEndian.PutUint32(w.buf[at:], v) }

// Reader consumes encoded values; the first failure sticks.
type Reader struct {
	buf []byte
	off int
	err error
}

func NewReader(data []byte) *Reader { return &Reader{buf: data} }
func (r *Reader) Pos() int          { return r.off }
func (r *Reader) Remaining() int    { return len(r.buf) - r.off }
func (r *Reader) Err() error        { return r.err }

func (r *Reader) fail(path, reason string) error {
	if r.err == nil {
		r.err = &CodecError{Path: path, Reason: reason}
	}
	return r.err
}

func (r *Reader) take(n int) []byte {
	if r.err != nil {
		return nil
	}
	if n < 0 || n > len(r.buf)-r.off {
		r.fail("reader", fmt.Sprintf("need %d bytes at offset %d, have %d", n, r.off, len(r.buf)-r.off))
		return nil
	}
	b := r.buf[r.off : r.off+n]
	r.off += n
	return b
}

func (r *Reader) U8() uint8 {
	if b := r.take(1); b != nil {
		return b[0]
	}
	return 0
}
func (r *Reader) I8() int8 { return int8(r.U8()) }
func (r *Reader) U16() uint16 {
	if b := r.take(2); b != nil {
		return binary.BigEndian.Uint16(b)
	}
	return 0
}
func (r *Reader) I16() int16 { return int16(r.U16()) }
func (r *Reader) U32() uint32 {
	if b := r.take(4); b != nil {
		return binary.BigEndian.Uint32(b)
	}
	return 0
}
func (r *Reader) I32() int32 { return int32(r.U32()) }
func (r *Reader) U64() uint64 {
	if b := r.take(8); b != nil {
		return binary.BigEndian.Uint64(b)
	}
	return 0
}
func (r *Reader) I64() int64   { return int64(r.U64()) }
func (r *Reader) F32() float32 { return math.Float32frombits(r.U32()) }
func (r *Reader) F64() float64 { return math.Float64frombits(r.U64()) }

// String reads a length that counts the trailing byte, which is dropped.
func (r *Reader) String(maxBytes int, path string) string {
	size := int(r.I32())
	if r.err != nil {
		return ""
	}
	if size <= 0 || size > maxBytes {
		r.fail(path, fmt.Sprintf("string length %d outside 1..%d", size, maxBytes))
		return ""
	}
	b := r.take(size)
	if b == nil {
		return ""
	}
	return string(b[:size-1])
}

func (r *Reader) atU16(pos int) uint16 {
	if pos < 0 || pos+2 > len(r.buf) {
		return 0
	}
	return binary.BigEndian.Uint16(r.buf[pos:])
}

func (r *Reader) atU32(pos int) uint32 {
	if pos < 0 || pos+4 > len(r.buf) {
		return 0
	}
	return binary.BigEndian.Uint32(r.buf[pos:])
}

// Encoder is implemented by every generated struct.
type Encoder interface{ Encode(*Writer) error }

// Marshal encodes one generated struct.
func Marshal(m Encoder) ([]byte, error) {
	w := NewWriter(256)
	if err := m.Encode(w); err != nil {
		return nil, err
	}
	return w.Bytes(), nil
}
'''
