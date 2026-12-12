"""Decode the scalar WASM subset and construct a guarded wasm2c input.

Function identity is the original module hash and body hash. Only the selected
direct-call closure is emitted. Memory instructions retain their original
opcode and immediate, with an address check in a typed wrapper.
"""

from dataclasses import dataclass

from grea.kernel.io import sha

HEADER = b"\0asm\1\0\0\0"
I32, I64, F32, F64 = 0x7f, 0x7e, 0x7d, 0x7c
SCALARS = (I32, I64, F32, F64)


class Unsupported(ValueError):
    """The bounded host cannot execute this method."""


def leb(value, *, signed=False):
    result = bytearray()
    while True:
        byte = value & 127
        value >>= 7
        if (value == 0 and (not signed or byte < 64)) or (signed and value == -1 and byte >= 64):
            return bytes(result + bytes([byte]))
        result.append(byte | 128)


def vector(items):
    items = list(items)
    return leb(len(items)) + b"".join(items)


def name(value):
    raw = value.encode()
    return leb(len(raw)) + raw


def section(kind, payload):
    return bytes([kind]) + leb(len(payload)) + payload


class Reader:
    def __init__(self, data):
        self.data = data
        self.at = 0

    def take(self, length):
        end = self.at + length
        if end > len(self.data):
            raise ValueError("Truncated WASM field")
        chunk = self.data[self.at:end]
        self.at = end
        return chunk

    def byte(self):
        return self.take(1)[0]

    def integer(self, bits=32, *, signed=False):
        result = 0
        for shift in range(0, bits, 7):
            byte = self.byte()
            result |= (byte & 127) << shift
            if byte < 128:
                if signed and byte & 64:
                    result -= 1 << (shift + 7)
                low, high = (-(1 << (bits - 1)), 1 << (bits - 1)) if signed else (0, 1 << bits)
                if low <= result < high:
                    return result
                break
        raise ValueError("WASM integer exceeds its LEB128 width")

    def string(self):
        return bytes(self.take(self.integer())).decode()

    def items(self, read):
        return [read() for _ in range(self.integer())]

    def done(self):
        return self.at == len(self.data)

    def finish(self):
        if not self.done():
            raise ValueError("Unexpected trailing WASM bytes")


def limits(reader, ceiling=65536):
    flags, minimum = reader.integer(), reader.integer()
    maximum = reader.integer() if flags & 1 else None
    if flags not in (0, 1) or minimum > ceiling or maximum is not None and not minimum <= maximum <= ceiling:
        raise Unsupported("Only unshared wasm32 memory/table limits are supported")
    return minimum, maximum


def const(reader):
    start = reader.at
    op = reader.byte()
    if op in (0x41, 0x42):
        reader.integer(32 if op == 0x41 else 64, signed=True)
    elif op in (0x43, 0x44):
        reader.take(4 if op == 0x43 else 8)
    elif op == 0x23:
        reader.integer()
    else:
        raise Unsupported(f"Unsupported WASM initializer opcode 0x{op:02x}")
    if reader.byte() != 0x0b:
        raise Unsupported("Only single-instruction WASM initializers are supported")
    return reader.data[start:reader.at]


@dataclass(frozen=True)
class Global:
    kind: int
    mutable: int
    binding: tuple[str, str] | None = None
    init: bytes = b""


class Module:
    def __init__(self, raw):
        self.digest = sha(raw)
        reader = Reader(memoryview(raw))
        if reader.take(8) != HEADER:
            raise ValueError("Expected WASM v1 bytes")
        sections = {}
        while not reader.done():
            kind = reader.byte()
            payload = reader.take(reader.integer())
            if kind:
                if kind in sections:
                    raise ValueError("Duplicate WASM section")
                sections[kind] = payload
        self.has_start = 8 in sections
        self.types = []
        self.imports = []
        self.globals = []
        self.memories = []
        self.memory_import = None

        def read_section(kind, read):
            stream = Reader(sections.get(kind, b"\x00"))
            result = stream.items(lambda: read(stream))
            stream.finish()
            return result

        def signature(stream):
            if stream.byte() != 0x60:
                raise Unsupported("Only function types are supported")
            return tuple(stream.items(stream.byte)), tuple(stream.items(stream.byte))

        def imported(stream):
            binding = (stream.string(), stream.string())
            kind = stream.byte()
            if kind == 0:
                self.imports.append((*binding, stream.integer()))
            elif kind == 1:
                stream.byte()
                limits(stream, 0xffffffff)
            elif kind == 2:
                self.memory_import = binding
                self.memories.append(limits(stream))
            elif kind == 3:
                self.globals.append(Global(stream.byte(), stream.byte(), binding))
            else:
                raise Unsupported("Unsupported WASM import declaration")

        self.types = read_section(1, signature)
        read_section(2, imported)
        self.function_types = [entry[2] for entry in self.imports] + read_section(3, Reader.integer)
        self.memories.extend(read_section(5, limits))
        self.globals.extend(read_section(6, lambda r: Global(r.byte(), r.byte(), init=bytes(const(r)))))
        self.exports = {n: (k, i) for n, k, i in read_section(7, lambda r: (r.string(), r.byte(), r.integer()))}
        self.bodies = read_section(10, lambda r: r.take(r.integer()))
        if len(self.function_types) != len(self.imports) + len(self.bodies):
            raise ValueError("WASM function and body counts differ")
        self.data = sections.get(11, b"\x00")

    def body(self, index):
        if not len(self.imports) <= index < len(self.function_types):
            raise Unsupported(f"Function {index} has no local WASM body")
        return self.bodies[index - len(self.imports)]

    def signature(self, index):
        if not 0 <= index < len(self.function_types):
            raise ValueError(f"WASM function index out of bounds: {index}")
        return self.types[self.function_types[index]]

    def data_ranges(self):
        reader = Reader(self.data)
        def read():
            mode = reader.integer()
            if mode == 1:
                reader.take(reader.integer())  # Passive data cannot be accessed in this host.
                return None
            if mode not in (0, 2) or mode == 2 and reader.integer() != 0:
                raise Unsupported("Only active data for memory zero is supported")
            expr = Reader(const(reader))
            if expr.byte() != 0x41:
                raise Unsupported("Active data requires a constant i32 address")
            address = expr.integer(signed=True) & 0xffffffff
            return address, reader.take(reader.integer())
        ranges = reader.items(read)
        reader.finish()
        return [row for row in ranges if row is not None and len(row[1])]


def op_u32(op, value):
    return bytes([op]) + leb(value)


def i32(value):
    if value >= 1 << 31:
        value -= 1 << 32
    return b"\x41" + leb(value, signed=True)


# Byte width and operand/result type in WebAssembly's contiguous load/store ranges.
MEMORY = dict(zip(range(0x28, 0x3f), (
    (4, I32), (8, I64), (4, F32), (8, F64), (1, I32), (1, I32), (2, I32),
    (2, I32), (1, I64), (1, I64), (2, I64), (2, I64), (4, I64), (4, I64),
    (4, I32), (8, I64), (4, F32), (8, F64), (1, I32), (2, I32), (1, I64),
    (2, I64), (4, I64),
)))


def instructions(reader):
    """Yield opcode, decoded operand (when needed), and exact instruction bytes."""
    while not reader.done():
        start = reader.at
        op = reader.byte()
        args = None
        if op in (2, 3, 4):
            reader.integer(33, signed=True)
        elif op in (0x0c, 0x0d, 0x10, 0x20, 0x21, 0x22, 0x23, 0x24, 0x3f):
            args = reader.integer()
        elif op == 0x0e:
            reader.items(reader.integer)
            reader.integer()
        elif op == 0x11:
            args = reader.integer(), reader.integer()
        elif op == 0x1c:
            reader.take(reader.integer())
        elif op in MEMORY:
            args = reader.integer(), reader.integer()
            if args[0] >= 64:
                raise Unsupported("Multi-memory loads and stores are outside the guarded ABI")
        elif op in (0x41, 0x42):
            reader.integer(32 if op == 0x41 else 64, signed=True)
        elif op in (0x43, 0x44):
            reader.take(4 if op == 0x43 else 8)
        elif op == 0xfc:
            if reader.integer() > 7:
                raise Unsupported("Bulk memory/table operations are outside the guarded ABI")
        elif op not in (0, 1, 5, 0x0b, 0x0f, 0x1a, 0x1b) and not 0x45 <= op <= 0xc4:
            raise Unsupported(f"Unsupported WASM opcode 0x{op:02x}")
        yield op, args, reader.data[start:reader.at]


IMPORTS = (
    ("guard", (I32, I32, I32, I32), ()),  # address, immediate offset, width, write
    ("reject", (I32,), ()),
    ("step", (), ()),
)


class Projection:
    """Construct one deterministic, remapped module from exact source bytes."""

    def __init__(self, module, host, pages):
        self.module = module
        self.host = host
        self.pages = pages
        self.functions = {}
        self.globals = {}
        self.wrappers = {}
        self.rejections = []
        self.exports = {}
        self.types = list(module.types)
        self.code = []

    def reserve(self, signature):
        params, results = signature
        if any(k not in SCALARS for k in (*params, *results)) or len(results) > 1:
            raise Unsupported("Non-scalar or multi-result WASM signature")
        index = len(IMPORTS) + len(self.code)
        self.code.append((signature, b"\x00\x00\x0b"))
        return index

    def rejection(self, reason):
        if reason not in self.rejections:
            self.rejections.append(reason)
        # The host records the reason before trapping. Unreachable also makes
        # the replacement type-correct for every source signature.
        return i32(self.rejections.index(reason) + 1) + b"\x10\x01\x00"

    def wrapper(self, op, args, exact):
        key = (op, args)
        if key not in self.wrappers:
            width, kind = MEMORY[op]
            write = op >= 0x36
            signature = ((I32, kind), ()) if write else ((I32,), (kind,))
            index = self.reserve(signature)
            body = b"\0\x20\0" + i32(args[1]) + i32(width) + i32(int(write)) + b"\x10\0\x20\0"
            if write:
                body += b"\x20\x01"
            self.code[index - len(IMPORTS)] = (signature, body + exact + b"\x0b")
            self.wrappers[key] = index
        return self.wrappers[key]

    def global_index(self, index, write=False):
        item = self.module.globals[index]
        stack = self.host.get("stackGlobal")
        if write and index != stack:
            raise Unsupported(f"Write to WASM global {index} outside the declared stack")
        if index not in self.globals:
            if index == stack:
                if (item.kind, item.mutable) != (I32, 1):
                    raise Unsupported("The declared stack global must be mutable i32")
                init = i32(self.host["scratchAddress"] + self.host["scratchBytes"]) + b"\x0b"
            elif item.binding:
                if index not in self.host["globals"]:
                    raise Unsupported(f"Unbound WASM global import {'.'.join(item.binding)}")
                value = self.host["globals"][index]
                if item.kind not in (I32, I64):
                    raise Unsupported("Only i32/i64 imported globals can be initialized")
                bits = 32 if item.kind == I32 else 64
                if value >= 1 << (bits - 1):
                    value -= 1 << bits
                init = bytes([0x41 if bits == 32 else 0x42]) + leb(value, signed=True) + b"\x0b"
            else:
                init = item.init
                if init[:1] == b"\x23":
                    raise Unsupported("Global initializer reads a different global")
            self.globals[index] = (len(self.globals), bytes([item.kind, item.mutable]) + init)
        return self.globals[index][0]

    def function(self, index, depth=0):
        if index in self.functions:
            return self.functions[index]
        if depth > 96 or len(self.functions) >= 2048:
            raise Unsupported("Direct-call closure exceeds the execution budget")
        signature = self.module.signature(index)
        mapped = self.functions[index] = self.reserve(signature)
        if index < len(self.module.imports):
            module, name_, _ = self.module.imports[index]
            body = b"\0" + self.rejection(f"Unsupported runtime import {module}.{name_}") + b"\x0b"
        elif index in self.host["blockedFunctions"]:
            body = b"\0" + self.rejection(self.host["blockedFunctions"][index]) + b"\x0b"
        else:
            try:
                body = self.rewrite(self.module.body(index), depth)
            except Unsupported as error:
                body = b"\0" + self.rejection(f"WASM function {index}: {error}") + b"\x0b"
        self.code[mapped - len(IMPORTS)] = signature, body
        return mapped

    def rewrite(self, body, depth):
        reader = Reader(body)
        def local():
            reader.integer()
            if reader.byte() not in SCALARS:
                raise Unsupported("Reference or vector local")
        reader.items(local)
        step = op_u32(0x10, 2)
        output = bytearray(body[:reader.at]) + step
        for op, operand, exact in instructions(reader):
            if op == 0x10:
                output.extend(op_u32(op, self.function(operand, depth + 1)))
            elif op == 0x11:
                output.extend(self.rejection("Indirect/virtual WASM call"))
            elif op in (0x23, 0x24):
                output.extend(op_u32(op, self.global_index(operand, op == 0x24)))
            elif op in MEMORY:
                output.extend(op_u32(0x10, self.wrapper(op, operand, exact)))
            else:
                output.extend(exact)
                if op == 3:  # A branch to a loop label re-enters here.
                    output.extend(step)
        return bytes(output)

    def emit(self):
        def type_index(signature):
            if signature not in self.types:
                self.types.append(signature)
            return leb(self.types.index(signature))

        imports = vector(name("host") + name(n) + b"\0" + type_index((p, r)) for n, p, r in IMPORTS)
        functions = vector(type_index(sig) for sig, _ in self.code)
        types = vector(b"\x60" + vector(bytes([k]) for k in p) + vector(bytes([k]) for k in r) for p, r in self.types)
        exports = vector([name("memory") + b"\x02\0", *(
            name(f"m{key}") + op_u32(0, index) for key, index in self.exports.items()
        )])
        memory = b"\x01\x01" + leb(self.pages) * 2  # Growth and shared memory are outside the contract.
        globals_ = vector(init for _, init in self.globals.values())
        code = vector(leb(len(body)) + body for _, body in self.code)
        return HEADER + b"".join(section(k, v) for k, v in (
            (1, types), (2, imports), (3, functions), (5, memory), (6, globals_), (7, exports), (10, code)
        ))
