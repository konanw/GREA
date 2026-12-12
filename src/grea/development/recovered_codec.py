"""Extract a binary message description from recovered C# codec methods.

Recovered protocol classes serialize themselves with paired methods
``pack(<writer> dest, uint cutVer, <stack> stack)`` and
``unpack(<reader> src, uint cutVer, <stack> stack)``; union classes take an
extra leading ``int select``.  The writer and reader expose one method per
primitive (``writeUInt32`` / ``readUInt32`` ...).  This module walks the
recovered statement stream of both methods independently, follows local
aliases, loop and condition structure, and reports the ordered field list.
A type is ``proved`` only when both directions agree; a type with a single
usable direction is ``single`` and records which one.  Shapes the walker does
not understand never become guesses: they are reported as issues and the type
is excluded from generation.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from grea.kernel.io import write_json

SCHEMA = "grea-recovered-codec/1"
PRIMITIVES = {
    "UInt8": "u8", "Int8": "i8", "UInt16": "u16", "Int16": "i16", "UInt32": "u32", "Int32": "i32",
    "UInt64": "u64", "Int64": "i64", "Float": "f32", "Double": "f64", "String": "string",
}
SCALAR_TYPES = {
    "byte": "u8", "sbyte": "i8", "ushort": "u16", "short": "i16", "uint": "u32", "int": "i32",
    "ulong": "u64", "long": "i64", "float": "f32", "double": "f64", "string": "string", "bool": "u8",
}
GAP_MARKERS = ("GreaGap", "GREA unrecovered source method")
IDENT = r"@?[A-Za-z_][A-Za-z0-9_]*"
CMP_OPS = ("==", "!=", "<=", ">=", "<", ">")
NEGATE = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}


# ---------------------------------------------------------------- lexical layer

def _matching(text: str, start: int, open_ch: str = "(", close_ch: str = ")") -> int:
    """Index of the bracket closing ``text[start]``; string literals are skipped."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            i = _skip_literal(text, i)
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unbalanced brackets")


def _skip_literal(text: str, i: int) -> int:
    quote = text[i]
    verbatim = quote == '"' and i > 0 and text[i - 1] == "@"
    i += 1
    while i < len(text):
        if text[i] == "\\" and not verbatim:
            i += 2
            continue
        if text[i] == quote:
            if verbatim and i + 1 < len(text) and text[i + 1] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    return i


def tokens(body: str):
    """Split a method body into statements and block delimiters."""
    out, buf, depth, i = [], [], 0, 0
    while i < len(body):
        ch = body[i]
        if ch in "\"'":
            end = _skip_literal(body, i)
            buf.append(body[i:end])
            i = end
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if depth == 0 and ch in ";{}":
            text = "".join(buf).strip()
            buf = []
            if text:
                out.append(("stmt", text))
            if ch == "{":
                out.append(("open", ""))
            elif ch == "}":
                out.append(("close", ""))
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        out.append(("stmt", tail))
    return out


def split_args(text: str) -> list[str]:
    args, depth, start, i = [], 0, 0, 0
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            i = _skip_literal(text, i)
            continue
        if ch in "([{<" and not (ch == "<" and not _generic_open(text, i)):
            depth += 1
        elif ch in ")]}" or (ch == ">" and depth and text[i - 1] != "=" and _generic_close(text, i)):
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(text[start:i].strip())
            start = i + 1
        i += 1
    if text[start:].strip():
        args.append(text[start:].strip())
    return args


def _generic_open(text, i):
    return bool(re.match(r"[A-Za-z_][\w.]*$", text[:i].split()[-1] if text[:i].split() else "")) and ">" in text[i:]


def _generic_close(text, i):
    return "<" in text[:i]


def _top_level_operator(text: str) -> bool:
    depth, i = 0, 0
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            i = _skip_literal(text, i)
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0 and ch in "+-*/%<>=!&|^?" and i > 0:
            return True
        i += 1
    return False


CAST = re.compile(r"^\((?:[A-Za-z_][\w.]*(?:<[^()]*>)?(?:\[\])?|\w+)\)\s*")


def strip(expr: str) -> str:
    """Remove ``unchecked(...)`` wrappers, casts and redundant parentheses."""
    e = expr.strip()
    while True:
        prior = e
        if e.startswith("unchecked(") and _matching(e, len("unchecked")) == len(e) - 1:
            e = e[len("unchecked("):-1].strip()
        elif e.startswith("(") and _matching(e, 0) == len(e) - 1:
            e = e[1:-1].strip()
        else:
            cast = CAST.match(e)
            if cast and e[cast.end():] and not _top_level_operator(e[cast.end():]):
                e = e[cast.end():].strip()
        if e == prior:
            return e


def split_compare(expr: str):
    """Return ``(left, op, right)`` for a top-level comparison, else ``None``."""
    e = strip(expr)
    negate = False
    while e.startswith("!(") and _matching(e, 1) == len(e) - 1:
        negate = not negate
        e = strip(e[2:-1])
    depth, i = 0, 0
    while i < len(e):
        ch = e[i]
        if ch in "\"'":
            i = _skip_literal(e, i)
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0:
            for op in CMP_OPS:
                if e.startswith(op, i) and not (op in ("<", ">") and e[i + 1:i + 2] in "<>"):
                    left, right = e[:i], e[i + len(op):]
                    return left, (NEGATE[op] if negate else op), right
        i += 1
    return None


# ---------------------------------------------------------------- symbols

@dataclass(frozen=True)
class Sym:
    kind: str  # field, elem, const, pos, length, param, newarray, other
    path: tuple = ()
    value: object = None


OTHER = Sym("other")
INT = re.compile(r"^-?(?:0x[0-9A-Fa-f]+|\d+)(?:UL|LU|U|L|ul|u|l)?$")


def literal(e: str):
    if INT.match(e):
        digits = re.sub(r"[ULul]+$", "", e)
        return int(digits, 16) if digits.lower().startswith(("0x", "-0x")) else int(digits)
    if e in ("true", "(0 != 0)", "0 != 0"):
        return {"true": 1}.get(e, 0)
    if e == "false":
        return 0
    return None


class Walker:
    """Resolve expressions of one recovered method against its local aliases."""

    def __init__(self, params: dict[str, str]):
        self.params = params  # role -> parameter name (buffer, select, cut)
        self.env: dict[str, Sym] = {}

    def resolve(self, expr: str) -> Sym:
        e = strip(expr)
        value = literal(e)
        if value is not None:
            return Sym("const", value=value)
        new_array = re.match(r"^new\s+[\w.]+\[(.+)\]$", e)
        if new_array:
            size = self.resolve(new_array.group(1))
            return Sym("newarray", value=size.value if size.kind == "const" else None)
        shift = _split_token(e, ">>")
        if shift:
            inner = _split_token(strip(shift[0]), "<<")
            if inner and literal(strip(inner[1])) == literal(strip(shift[1])):
                return self.resolve(inner[0])  # sign or zero extension of a narrow count
            return OTHER
        compare = split_compare(e)
        if compare:
            return OTHER
        mask = _split_token(e, "&") if "&&" not in e else None
        if mask and literal(strip(mask[1])) in (0xFF, 0xFFFF, 0xFFFFFFFF):
            return self.resolve(mask[0])  # zero extension of a narrow count
        minus = _split_binary(e, "-")
        if minus:
            left, right = self.resolve(minus[0]), self.resolve(minus[1])
            if left.kind == right.kind == "pos":
                return Sym("length")
            if left.kind == "const" and right.kind == "const":
                return Sym("const", value=left.value - right.value)
            return OTHER
        plus = _split_binary(e, "+")
        if plus:
            left, right = self.resolve(plus[0]), self.resolve(plus[1])
            if left.kind == "pos" and right.kind == "const":
                return Sym("pos", value=right.value)
            if left.kind == right.kind == "const":
                return Sym("const", value=left.value + right.value)
            return OTHER
        if re.fullmatch(r"this\.@?\w+", e):
            return Sym("field", (e.split(".", 1)[1].lstrip("@"),))
        index = re.fullmatch(r"(.+)\[([^\[\]]+)\]", e)
        if index:
            base = self.resolve(index.group(1))
            if base.kind == "field":
                return Sym("elem", base.path)
            return OTHER
        used = re.fullmatch(r"(" + IDENT + r")\.@?getUsedSize\(\)", e)
        if used and used.group(1).lstrip("@") == self.params.get("buffer"):
            return Sym("pos", value=0)
        member = re.fullmatch(r"(.+)\.@?(\w+)", e)
        if member and "(" not in member.group(2):
            base = self.resolve(member.group(1))
            if base.kind == "field":
                return Sym("field", base.path + (member.group(2),))
            return OTHER
        if re.fullmatch(IDENT, e):
            name = e.lstrip("@")
            for role, param in self.params.items():
                if name == param:
                    return Sym("param", value=role)
            return self.env.get(name, OTHER)
        return OTHER


def _split_token(e: str, op: str):
    depth, i = 0, 0
    while i < len(e) - 1:
        ch = e[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0 and e.startswith(op, i):
            return e[:i], e[i + len(op):]
        i += 1
    return None


def _split_binary(e: str, op: str):
    depth, i = 0, len(e) - 1
    while i > 0:
        ch = e[i]
        if ch in ")]":
            depth += 1
        elif ch in "([":
            depth -= 1
        elif depth == 0 and ch == op and e[i - 1] not in "+-*/<>=!(" and e[i + 1:i + 2] != "=":
            return e[:i], e[i + 1:]
        i -= 1
    return None


# ---------------------------------------------------------------- method walk

@dataclass
class Op:
    target: Sym
    wire: str
    label: str | None
    conds: tuple = ()
    loop: dict | None = None
    max_bytes: int | None = None
    cut: object = None
    select: Sym | None = None
    patch: dict | None = None


@dataclass
class MethodTrace:
    ops: list = field(default_factory=list)
    selected: dict = field(default_factory=dict)  # select value -> first field referenced on that path
    labels: list = field(default_factory=list)  # ordered label names
    maxima: dict = field(default_factory=dict)  # field path -> max from validation
    issues: list = field(default_factory=list)
    allocations: dict = field(default_factory=dict)  # field -> array capacity


CALL = re.compile(r"(?P<recv>(?:this\.)?@?[A-Za-z_][\w]*(?:\.@?[A-Za-z_]\w*)*)\.@?(?P<name>pack|unpack|write\w+|read\w+)\(")
SWITCH = re.compile(r"^switch\s*\((?P<expr>.*)\)$", re.S)
CASE = re.compile(r"^(?:case\s+(?P<value>-?\d+)|default)\s*:\s*goto\s+(?P<label>\w+)$")
LABEL = re.compile(r"^(?P<label>\w+)\s*:\s*$")
IF = re.compile(r"^if\s*\(", re.S)
EXIT = re.compile(r"^(?:return\b|goto\s|throw\s)")


def pinned(constraints) -> int | None:
    """The one select value a path constraint admits, if it names one."""
    values = {value for op, value in constraints if op == "=="}
    if len(values) != 1:
        return None
    value = values.pop()
    checks = {"!=": lambda v: value != v, "<": lambda v: value < v, "<=": lambda v: value <= v,
              ">": lambda v: value > v, ">=": lambda v: value >= v, "==": lambda v: value == v}
    return value if all(checks[op](v) for op, v in constraints) else None


class Flow:
    """Select constraints of the current path and of every pending jump target."""

    def __init__(self):
        self.now: tuple | None = ()  # None: unreachable fall-through
        self.jumps: dict = {}

    def jump(self, label, extra=()):
        if self.now is not None:
            self.jumps.setdefault(label, []).append(self.now + tuple(extra))

    def arrive(self, label):
        incoming = list(self.jumps.pop(label, []))
        if self.now is not None:
            incoming.append(self.now)
        if not incoming:
            self.now = ()
        elif all(c == incoming[0] for c in incoming):
            self.now = incoming[0]
        else:
            common = set(incoming[0]).intersection(*map(set, incoming[1:]))
            self.now = tuple(c for c in incoming[0] if c in common)


def walk(body: str, params: dict[str, str], direction: str) -> MethodTrace:
    trace = MethodTrace()
    w = Walker(params)
    flow = Flow()
    frames: list[dict] = []
    guards: list[dict] = []
    pending_header = None
    pending_loop = None
    last_if = None
    for kind, text in tokens(body):
        if kind == "open":
            header = pending_header or {"type": "block"}
            header["before"] = flow.now
            if header.get("select") and flow.now is not None:
                flow.now = flow.now + (header["select"],)
            frames.append(header)
            pending_header = None
            continue
        if kind == "close":
            if not frames:
                continue
            popped = frames.pop()
            last_if = popped if popped["type"] == "if" else None
            if popped["type"] == "block":
                continue  # a bare block falls through with its own path state
            exits = flow.now is None
            before = popped["before"]
            if popped["type"] == "switch" or before is None:
                flow.now = None if popped["type"] == "switch" and exits else before
            elif popped.get("select") and exits and popped["type"] == "if":
                flow.now = before + (_negate(popped["select"]),)
            else:
                flow.now = before
            continue
        stmt = text
        label = LABEL.match(stmt)
        if label:
            name = label.group("label")
            trace.labels.append(name)
            flow.arrive(name)
            guards = [g for g in guards if g["label"] != name]
            if re.fullmatch(r"\w*Loop\w*_start", name):
                pending_loop = name
            continue
        if stmt == "else":
            pending_header = {"type": "else", "conds": _negate_all(last_if["conds"]) if last_if else (),
                              "select": _negate(last_if["select"]) if last_if and last_if.get("select") else None}
            if last_if is not None:
                flow.now = last_if["before"]
            continue
        if stmt.startswith(("if", "switch")) and any(marker in stmt for marker in GAP_MARKERS):
            trace.issues.append(f"{direction}: branch condition is not fully recovered")
            flow.now = ()
            continue
        switch = SWITCH.match(stmt)
        if switch:
            expr = strip(switch.group("expr"))
            minus = _split_binary(expr, "-")
            selector = w.resolve(minus[0] if minus else expr)
            offset = w.resolve(minus[1]) if minus else Sym("const", value=0)
            pending_header = {"type": "switch"}
            if selector.kind == "param" and selector.value == "select" and offset.kind == "const":
                pending_header["base"] = offset.value
                pending_header["values"] = []
            continue
        case = CASE.match(stmt)
        if case:
            switch_frame = frames[-1] if frames and frames[-1]["type"] == "switch" else None
            if switch_frame is not None and "base" in switch_frame:
                if case.group("value") is not None:
                    value = switch_frame["base"] + int(case.group("value"))
                    switch_frame["values"].append(value)
                    flow.jump(case.group("label"), (("==", value),))
                else:
                    flow.jump(case.group("label"), tuple(("!=", v) for v in switch_frame["values"]))
                    flow.now = None
            else:
                flow.jump(case.group("label"))
                if case.group("value") is None:
                    flow.now = None
            continue
        if IF.match(stmt):
            close = _matching(stmt, stmt.index("("))
            cond_text, rest = stmt[stmt.index("(") + 1:close], stmt[close + 1:].strip()
            cond = _condition(w, cond_text)
            select = _select_condition(w, cond_text)
            _record_maximum(w, cond_text, trace)
            if rest.startswith("goto "):
                target = rest[5:].strip()
                if select:
                    flow.jump(target, (select,))
                    if flow.now is not None:
                        flow.now = flow.now + (_negate(select),)
                else:
                    flow.jump(target)
                if target not in trace.labels and cond and cond[0][1] in ("==", "!="):
                    guards.append({"label": target, "conds": _negate_all(cond)})
                continue
            if EXIT.match(rest):
                if select and flow.now is not None:
                    flow.now = flow.now + (_negate(select),)
                continue
            if rest:
                trace.issues.append(f"{direction}: unsupported conditional statement")
                continue
            header = {"type": "if", "conds": cond or (), "select": select}
            if pending_loop:
                header["loop"] = _loop(w, cond_text)
                pending_loop = None
            pending_header = header
            continue
        reference = re.search(r"this\.@?(\w+)", stmt)
        if reference and flow.now is not None:
            value = pinned(flow.now)
            if value is not None and value not in trace.selected:
                trace.selected[value] = reference.group(1)
        called = _scan_calls(stmt, w, trace, frames, guards, flow, direction)
        if stmt.startswith("goto "):
            flow.jump(stmt[5:].strip())
            flow.now = None
            continue
        if EXIT.match(stmt):
            flow.now = None
            continue
        assigned = re.match(r"^(?:var\s+|[\w.<>\[\]]+\s+)?(?P<name>this\.@?\w+|@?[A-Za-z_]\w*)\s*=\s*(?P<expr>.+)$", stmt, re.S)
        if assigned and "==" not in stmt[:len(assigned.group("name")) + 4]:
            name, expr = assigned.group("name"), assigned.group("expr")
            value = OTHER if called else w.resolve(expr)
            if name.startswith("this."):
                if value.kind == "newarray" and value.value is not None:
                    trace.allocations[name.split(".", 1)[1].lstrip("@")] = value.value
            else:
                w.env[name.lstrip("@")] = value
    return trace


def _negate(select):
    op, value = select
    return (NEGATE[op], value)


def _select_condition(w: Walker, text: str):
    compare = split_compare(text)
    if not compare:
        return None
    left, op, right = compare
    a, b = w.resolve(left), w.resolve(right)
    if a.kind == "const" and b.kind == "param":
        a, b, op = b, a, {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(op, op)
    if a.kind == "param" and a.value == "select" and b.kind == "const":
        return (op, b.value)
    return None


def _negate_all(conds):
    if not conds:
        return ()
    if len(conds) == 1:
        path, op, value = conds[0]
        return ((path, NEGATE[op], value),)
    return ()


def _condition(w: Walker, text: str):
    compare = split_compare(text)
    if not compare:
        return None
    left, op, right = compare
    a, b = w.resolve(left), w.resolve(right)
    if a.kind == "const" and b.kind == "field":
        a, b, op = b, a, {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(op, op)
    if a.kind == "field" and b.kind == "const":
        return ((a.path, op, b.value),)
    return None


def _record_maximum(w: Walker, text: str, trace: MethodTrace):
    compare = split_compare(text)
    if not compare or literal(strip(compare[2])) is None:
        return  # only a comparison with a literal bound is a validation
    cond = _condition(w, text)
    if cond and cond[0][1] == ">":
        path, _, value = cond[0]
        trace.maxima[path] = value


def _loop(w: Walker, text: str):
    compare = split_compare(text)
    if not compare:
        return {"count": None}
    left, op, right = compare
    count = w.resolve(right if op in ("<", "<=") else left)
    if count.kind == "field":
        return {"count": count.path}
    if count.kind == "const":
        return {"fixed": count.value}
    return {"count": None}


def _active_conds(frames, guards):
    conds = []
    for frame in frames:
        conds.extend(frame.get("conds") or ())
    for guard in guards:
        conds.extend(guard["conds"])
    return tuple(c for c in conds if c[1] == "==")


def _active_loop(frames):
    for frame in reversed(frames):
        if "loop" in frame:
            return frame["loop"]
    return None


def _scan_calls(stmt, w: Walker, trace: MethodTrace, frames, guards, flow, direction) -> bool:
    found = False
    label = pinned(flow.now) if flow.now is not None else None
    buffer = w.params.get("buffer")
    for match in CALL.finditer(stmt):
        recv, name = match.group("recv"), match.group("name")
        open_at = match.end() - 1
        try:
            args = split_args(stmt[open_at + 1:_matching(stmt, open_at)])
        except ValueError:
            trace.issues.append(f"{direction}: unbalanced call")
            continue
        conds, loop = _active_conds(frames, guards), _active_loop(frames)
        if name.startswith(("write", "read")):
            if recv.lstrip("@") != buffer:
                continue
            prim = name[5:] if name.startswith("write") else name[4:]
            if prim not in PRIMITIVES:
                continue
            found = True
            wire = PRIMITIVES[prim]
            if direction == "pack":
                if not args:
                    continue
                target = w.resolve(args[0])
                rest = args[1:]
                if wire != "string" and rest:
                    offset = w.resolve(rest[0])
                    if offset.kind == "pos":
                        trace.ops.append(Op(target=Sym("patch"), wire=wire, label=label, patch={
                            "offset": offset.value,
                            "value": "length" if target.kind == "length" else target.value if target.kind == "const" else None}))
                    else:
                        trace.issues.append(f"pack: positional write without a proved offset")
                    continue
            else:
                if not args or not args[0].startswith("out "):
                    continue
                target = w.resolve(args[0][4:])
                rest = args[1:]
                if wire != "string" and rest:
                    continue  # positional validation reads of an envelope
            max_bytes = None
            if wire == "string":
                size = w.resolve(rest[0]) if rest else OTHER
                max_bytes = size.value if size.kind == "const" else None
            trace.ops.append(Op(target=target, wire=wire, label=label, conds=conds, loop=loop, max_bytes=max_bytes))
        else:
            if not any(strip(a).lstrip("@") == buffer for a in args):
                continue
            found = True
            target = w.resolve(recv)
            index = [strip(a).lstrip("@") for a in args].index(buffer)
            select = w.resolve(args[0]) if index == 1 else None
            cut_arg = w.resolve(args[index + 1]) if len(args) > index + 1 else OTHER
            cut = cut_arg.value if cut_arg.kind == "const" else "inherit" if cut_arg.kind == "param" and cut_arg.value == "cut" else None
            trace.ops.append(Op(target=target, wire="union" if select is not None else "struct", label=label,
                                conds=conds, loop=loop, cut=cut, select=select))
    return found


# ---------------------------------------------------------------- class layer

CLASS = re.compile(r"^(?:public|internal)\s+(?:sealed\s+|partial\s+)*class\s+(?P<name>\w+)\b", re.M)
NAMESPACE = re.compile(r"^namespace\s+(?P<name>[\w.]+)\s*\{", re.M)
FIELD = re.compile(r"^    public\s+(?P<type>[\w.]+(?:\[\])?)\s+(?P<name>\w+);", re.M)
METHOD = re.compile(r"^    public\s+[\w.]+\s+(?P<name>pack|unpack|create|_sub_\w+)\((?P<params>[^)]*)\)\s*\{", re.M)


@dataclass
class ClassSource:
    name: str
    path: str
    fields: dict
    methods: dict  # name -> list of (params, body)
    ctor: str | None


def read_class(path: Path, text: str) -> ClassSource | None:
    match = CLASS.search(text)
    if not match:
        return None
    namespace = NAMESPACE.search(text)
    qualified = (namespace.group("name") + "." if namespace else "") + match.group("name")
    fields = {m.group("name"): m.group("type") for m in FIELD.finditer(text)}
    methods: dict = {}
    for m in METHOD.finditer(text):
        open_at = m.end() - 1
        end = _matching(text, open_at, "{", "}")
        methods.setdefault(m.group("name"), []).append((m.group("params"), text[open_at + 1:end]))
    ctor = None
    ctor_match = re.search(r"^    public\s+" + re.escape(match.group("name")) + r"\(\)\s*\{", text, re.M)
    if ctor_match:
        open_at = ctor_match.end() - 1
        ctor = text[open_at + 1:_matching(text, open_at, "{", "}")]
    return ClassSource(qualified, str(path), fields, methods, ctor)


def _codec_params(params: str):
    parts = [p.strip().split() for p in params.split(",") if p.strip()]
    names = {}
    if len(parts) == 4 and parts[0][0] == "int":
        names["select"] = parts[0][-1]
        parts = parts[1:]
    if len(parts) != 3 or parts[1][0] != "uint":
        return None
    names["buffer"] = parts[0][-1]
    names["cut"] = parts[1][-1]
    names["stack"] = parts[2][-1]
    return names


def _qualify(type_name: str, namespace: str, known: set) -> str:
    base = type_name[:-2] if type_name.endswith("[]") else type_name
    if base in known or base in SCALAR_TYPES:
        return base
    candidate = f"{namespace}.{base}" if namespace else base
    return candidate if candidate in known else base


def _describe_struct(cls: ClassSource, trace: MethodTrace, direction: str, known: set):
    namespace = cls.name.rsplit(".", 1)[0] if "." in cls.name else ""
    fields, issues, patches, seen = [], list(trace.issues), [], set()
    for op in trace.ops:
        if op.patch is not None:
            if op.patch["value"] is None:
                issues.append(f"{direction}: patch value is not proved")
            patches.append({"wire": op.wire, **op.patch})
            continue
        target = op.target
        if target.kind not in ("field", "elem") or len(target.path) != 1:
            issues.append(f"{direction}: {op.wire} operation on an unresolved target")
            continue
        name = target.path[0]
        if name in seen:
            issues.append(f"{direction}: field {name} is serialized twice")
            continue
        seen.add(name)
        declared = cls.fields.get(name)
        entry = {"name": name, "csType": declared, "wire": op.wire}
        if op.wire in ("struct", "union"):
            entry["type"] = _qualify(declared or "", namespace, known) if declared else None
            entry["cutVer"] = op.cut
            if op.cut is None:
                issues.append(f"{direction}: {name} passes an unproved cutVer")
        if op.wire == "union":
            if op.select is None or op.select.kind != "field":
                issues.append(f"{direction}: {name} selector is not a field")
                entry["select"] = None
            else:
                entry["select"] = ".".join(op.select.path)
        if op.wire == "string":
            entry["maxBytes"] = op.max_bytes
            if op.max_bytes is None:
                issues.append(f"{direction}: {name} string bound is not proved")
        if target.kind == "elem":
            loop = op.loop or {}
            array = {}
            if loop.get("count"):
                count = loop["count"]
                array["count"] = ".".join(count)
                array["max"] = trace.maxima.get(count)
            elif loop.get("fixed") is not None:
                array["fixed"] = loop["fixed"]
            else:
                issues.append(f"{direction}: {name} element loop bound is not proved")
            array["capacity"] = trace.allocations.get(name)
            entry["array"] = array
        elif declared and declared.endswith("[]"):
            issues.append(f"{direction}: array field {name} is serialized as a whole")
        if op.conds:
            entry["when"] = [{"field": ".".join(path), "equals": value} for path, _, value in op.conds]
        fields.append(entry)
    return {"fields": fields, "patches": patches}, issues


def _describe_union(traces: dict):
    """Cases whose path pins one select value; create proves the member by its first reference."""
    evidence: dict = {}
    issues = []
    for direction, trace_list in traces.items():
        cases = {}
        for trace in trace_list:
            issues.extend(trace.issues)
            if direction == "create":
                for value, name in trace.selected.items():
                    cases.setdefault(value, (name, None, None))
                continue
            for op in trace.ops:
                if op.label is not None and op.target.kind == "field" and len(op.target.path) == 1:
                    cases.setdefault(op.label, (op.target.path[0], op.wire, op.cut))
        evidence[direction] = cases
    return evidence, issues


def extract(sources, out=None):
    """Describe every recovered codec class below ``sources`` (one or more directories)."""
    roots = [Path(s) for s in ([sources] if isinstance(sources, (str, Path)) else sources)]
    classes: dict[str, ClassSource] = {}
    digest = hashlib.sha256()
    file_count = 0
    for root in roots:
        if not root.is_dir():
            raise ValueError(f"source directory does not exist: {root}")
        for path in sorted(root.rglob("*.cs")):
            text = path.read_text(encoding="utf-8", errors="replace")
            if ".@pack(" not in text and ".@unpack(" not in text and " pack(" not in text and " unpack(" not in text:
                continue
            file_count += 1
            digest.update(str(path.relative_to(root)).encode() + b"\0" + hashlib.sha256(text.encode()).digest())
            cls = read_class(path.relative_to(root), text)
            if cls and ("pack" in cls.methods or "unpack" in cls.methods):
                classes[cls.name] = cls
    known = set(classes)
    types, summary = {}, {"proved": 0, "single": 0, "conflict": 0, "unusable": 0}
    for name in sorted(classes):
        cls = classes[name]
        types[name] = _describe(cls, known)
        summary[types[name]["status"]] += 1
    document = {
        "schemaVersion": 1,
        "contract": SCHEMA,
        "sources": {"files": file_count, "sha256": digest.hexdigest()},
        "wire": {
            "byteOrder": "big-endian",
            "string": "u32 byte length including one trailing NUL, then UTF-8 bytes and NUL; empty or null writes length 1",
            "float": "IEEE-754 bits in the integer of the same width",
        },
        "summary": {"types": len(types), **summary},
        "types": types,
    }
    if out:
        write_json(Path(out), document)
    return document


def _describe(cls: ClassSource, known: set) -> dict:
    union = any(_codec_params(p) and "select" in _codec_params(p) for name in ("pack", "unpack") for p, _ in cls.methods.get(name, []))
    entry: dict = {"kind": "union" if union else "struct", "source": cls.path}
    unusable = {}
    traces: dict = {}
    for direction in ("pack", "unpack"):
        for params, body in cls.methods.get(direction, []):
            names = _codec_params(params)
            if not names or ("select" in names) != union:
                continue
            if any(marker in body for marker in GAP_MARKERS):
                unusable[direction] = "method body is not fully recovered"
                continue
            traces[direction] = walk(body, names, direction)
    if cls.ctor:
        allocations = walk(cls.ctor, {}, "ctor").allocations
        for trace in traces.values():
            for key, value in allocations.items():
                trace.allocations.setdefault(key, value)
    if union:
        return _finish_union(cls, entry, traces, unusable, known)
    shapes, issues = {}, []
    for direction, trace in traces.items():
        shape, problems = _describe_struct(cls, trace, direction, known)
        if problems:
            issues.extend(problems)
            unusable[direction] = "; ".join(problems)
        else:
            shapes[direction] = shape
    entry["evidence"] = sorted(shapes)
    if unusable:
        entry["unusable"] = unusable
    if len(shapes) == 2 and _comparable(shapes["pack"]) != _comparable(shapes["unpack"]):
        entry["status"] = "conflict"
        entry["fields"] = shapes["pack"]["fields"]
        entry["conflict"] = _first_difference(shapes["pack"]["fields"], shapes["unpack"]["fields"])
        return entry
    if not shapes:
        entry["status"] = "unusable"
        entry["fields"] = []
        return entry
    shape = shapes.get("pack") or shapes["unpack"]
    entry["status"] = "proved" if len(shapes) == 2 else "single"
    entry["fields"] = shape["fields"]
    if shape["patches"]:
        entry["patches"] = shape["patches"]
    unserialized = sorted(set(cls.fields) - {f["name"] for f in shape["fields"]})
    if unserialized:
        entry["unserialized"] = unserialized
    return entry


def _comparable(shape):
    rows = []
    for f in shape["fields"]:
        row = dict(f)
        if "array" in row:
            row["array"] = {k: v for k, v in row["array"].items() if k != "capacity"}
        rows.append(row)
    return rows


def _first_difference(a, b):
    for index, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return {"index": index, "pack": x, "unpack": y}
    return {"index": min(len(a), len(b)), "pack": a[len(b):len(b) + 1], "unpack": b[len(a):len(a) + 1]}


def _finish_union(cls, entry, traces, unusable, known):
    namespace = cls.name.rsplit(".", 1)[0] if "." in cls.name else ""
    by_direction: dict = {d: [t] for d, t in traces.items()}
    creates = []
    for params, body in cls.methods.get("create", []):
        if params.strip().startswith("int "):
            names = {"select": params.split()[-1]}
            creates.append((body, names))
    sub_bodies = {}
    for sub, items in cls.methods.items():
        if sub.startswith("_sub_create"):
            for params, body in items:
                sub_bodies[sub] = (body, {"select": params.split()[-1]})
    create_traces = []
    for body, names in creates:
        create_traces.append(walk(body, names, "create"))
        for called in re.findall(r"this\.@?(_sub_create_\w+)\(", body):
            if called in sub_bodies:
                # Gaps inside a case (member construction) do not touch the dispatch;
                # a gap in a branch condition makes the walk report an issue instead.
                sub_body, sub_names = sub_bodies[called]
                create_traces.append(walk(sub_body, sub_names, "create"))
    if create_traces:
        by_direction["create"] = create_traces
    evidence, issues = _describe_union(by_direction)
    cases: dict = {}
    for direction, found in evidence.items():
        for value, (name, wire, cut) in found.items():
            row = cases.setdefault(value, {"value": value, "field": name, "evidence": []})
            if row["field"] != name:
                row.setdefault("conflict", []).append({direction: name})
            row["evidence"].append(direction)
            if wire:
                if row.get("wire") not in (None, wire):
                    row.setdefault("conflict", []).append({direction: wire})
                row["wire"] = wire
                row["cutVer"] = cut
    for row in cases.values():
        declared = cls.fields.get(row["field"])
        row["csType"] = declared
        if "wire" not in row:
            qualified = _qualify(declared or "", namespace, known)
            row["wire"] = "struct" if qualified in known else SCALAR_TYPES.get(declared or "", None)
            row["cutVer"] = 1 if row["wire"] == "struct" else None
        if row["wire"] in ("struct", "union"):
            row["type"] = _qualify(declared or "", namespace, known)
        row["evidence"] = sorted(set(row["evidence"]))
    entry["cases"] = [cases[v] for v in sorted(cases)]
    entry["evidence"] = sorted(evidence)
    if unusable:
        entry["unusable"] = unusable
    for row in entry["cases"]:
        if not row.get("wire") or (row["wire"] in ("struct", "union") and row.get("type") not in known):
            row["status"] = "unusable"
            row["reason"] = "member type has no recovered codec class"
    conflicts = [c for c in entry["cases"] if "conflict" in c]
    if issues:
        entry["issues"] = sorted(set(issues))
    entry["status"] = ("conflict" if conflicts else "unusable" if not entry["cases"]
                       else "proved" if {"pack", "unpack"} <= set(evidence) else "single")
    return entry
