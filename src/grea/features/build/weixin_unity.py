"""What the program and the data file inside a mini-game package say about themselves, without the Unity project."""

import json
import re
import struct
from dataclasses import dataclass, field

from grea.development.wasm_diff.binary import HEADER, Reader
from grea.features.analyze import unity_files

LIMIT = 2 * 1024**3
WASM = b"\0asm"
EXPORTS = 7
CONTAINERS = (".wasm", ".data", ".br", ".bin", ".unityweb")
EXPOSURE = ("URPExposureSettings", "UnityEngine.Rendering.Universal", "Unity.RenderPipelines.Universal.Runtime")
MOST_REFERENCES = 4096


@dataclass
class Unity:
    """``program`` and ``data`` are None when the package has none that can be read."""

    program: bytes | None = None
    data: dict | None = None  # name -> bytes of the files inside the data file
    unread: list = field(default_factory=list)


def _opened(raw):
    """A program or a data file, plain or Brotli-compressed; None for anything else."""
    heads = (WASM, *unity_files.WEB_DATA)
    return raw if raw.startswith(heads) else unity_files.brotli_data(raw, LIMIT, heads)


def open_package(package, data_file=None):
    found = Unity()
    sources = [(row["path"], lambda path=row["path"]: package.raw(path)) for row in package.files if row["path"].lower().endswith(CONTAINERS)]
    if data_file:
        sources.append((str(data_file), data_file.read_bytes))
    for path, read in sources:
        raw = _opened(read())
        if raw is None:
            found.unread.append(path)
        elif raw.startswith(WASM):
            # A program can be split; the part with the entry is the main one, otherwise the largest.
            if found.program is None or (has_entry(raw), len(raw)) > (has_entry(found.program), len(found.program)):
                found.program = raw
        else:
            found.data = {**(found.data or {}), **dict(unity_files.web_data(raw))}
    return found


def exports(raw):
    """Names a WebAssembly module exports."""
    if raw[:8] != HEADER:
        raise ValueError("not a WebAssembly module of version 1")
    reader = Reader(raw)
    reader.take(8)
    while not reader.done():
        kind, size = reader.byte(), reader.integer()
        if kind != EXPORTS:
            reader.at += size
            continue
        body = Reader(reader.take(size))

        def one():
            name = body.string()
            body.byte()
            body.integer()
            return name

        return set(body.items(one))
    return set()


def has_entry(raw):
    try:
        return bool(exports(raw) & {"main", "_main", "__main_argc_argv"})
    except (ValueError, UnicodeDecodeError):
        return False


def assemblies(data):
    """Names of the assemblies in the build, without the file extension; None when the build does not list them."""
    raw = (data or {}).get("ScriptingAssemblies.json")
    if raw is None:
        return None
    names = json.loads(raw.decode("utf-8-sig")).get("names", [])
    return {name.removesuffix(".dll") for name in names}


def metadata(data):
    return next((raw for name, raw in (data or {}).items() if name.endswith("global-metadata.dat")), None)


def identifiers(data):
    """Names of assemblies, namespaces, types and members in the program; None when they cannot be read. Names that only
    occur inside texts and attributes, such as an assembly this one is open to, are not among them."""
    raw = metadata(data)
    if raw is None:
        return None
    try:
        return {name.removesuffix(".dll") for name in unity_files.il2cpp_metadata(raw)["names"]}
    except (ValueError, struct.error):
        return None


def is_development(data):
    """None when the build does not say."""
    raw = (data or {}).get("boot.config")
    return None if raw is None else bool(re.search(rb"(?m)^player-connection-(debug=1|mode=)", raw))


def _strings(raw, at, count):
    """``count`` length-prefixed, 4-aligned strings and the offset behind them; ValueError when they are none."""
    result = []
    for _ in range(count):
        if at + 4 > len(raw):
            raise ValueError("cut off")
        length = struct.unpack_from("<i", raw, at)[0]
        if not 0 <= length <= 512 or at + 4 + length > len(raw):
            raise ValueError("not a string")
        text = raw[at + 4:at + 4 + length].decode("utf-8")
        if not text.isprintable():
            raise ValueError("not a string")
        result.append(text)
        at = (at + 4 + length + 3) // 4 * 4
    return result, at


def _registry(raw, at):
    """{(class, namespace, assembly): data} of the managed references whose type list starts at ``at``.

    Unity 6.7 writes the number of types and their names, then the number of references with (id, type, size) each,
    then their data in the same order. The layout was read from its builds; anything that does not fit raises ValueError.
    """
    count = struct.unpack_from("<i", raw, at)[0]
    if not 0 < count <= MOST_REFERENCES:
        raise ValueError("no type list")
    names, at = _strings(raw, at + 4, count * 3)
    types = [tuple(names[index:index + 3]) for index in range(0, len(names), 3)]
    if at + 4 > len(raw):
        raise ValueError("cut off")
    rows = struct.unpack_from("<i", raw, at)[0]
    at += 4
    if not 0 < rows <= MOST_REFERENCES or at + rows * 16 > len(raw):
        raise ValueError("no reference list")
    table = [struct.unpack_from("<qii", raw, at + index * 16) for index in range(rows)]
    at += rows * 16
    result = {}
    for _, kind, size in table:
        if not 0 <= kind < count or not 0 <= size <= len(raw) - at:
            raise ValueError("a reference does not fit")
        result[types[kind]] = raw[at:at + size]
        at += size
    return result


def _reference(raw, wanted):
    """Data of the managed reference of type ``wanted``: (whether its name occurs, the data or None)."""
    encoded = b"".join(struct.pack("<i", len(text)) + text.encode() + bytes(-len(text) % 4) for text in wanted)
    seen = False
    start = raw.find(encoded)
    while start >= 0:
        seen = True
        # The list may begin with other types: walk back to a count from which everything fits.
        for at in range(start - 4, max(-1, start - 64 * 1024), -4):
            if 0 < struct.unpack_from("<i", raw, at)[0] <= MOST_REFERENCES:
                try:
                    found = _registry(raw, at)
                except (ValueError, struct.error):
                    continue
                if wanted in found:
                    return True, found[wanted]
        start = raw.find(encoded, start + 1)
    return seen, None


def exposure(data):
    """Whether URP's exposure is on. None: the build has no such setting; ValueError: it has one that cannot be read."""
    raw = (data or {}).get("data.unity3d")
    if raw is None:
        files = [(name, content) for name, content in (data or {}).items() if name.endswith((".assets", "globalgamemanagers"))]
    else:
        bundle = unity_files.bundle(lambda offset, size: raw[offset:offset + size])
        files = [(node.path, bundle.node_bytes(node)) for node in bundle.nodes
                 if node.path == "globalgamemanagers" or node.path.endswith(".assets")]
    if not files:
        raise ValueError("数据文件里没有引擎的设置文件")
    seen = False
    for _, content in files:
        named, found = _reference(content, EXPOSURE)
        seen = seen or named
        if found is not None:
            if len(found) != 8 or struct.unpack("<ii", found)[0] != 1 or found[5:] != b"\0\0\0" or found[4] > 1:
                raise ValueError("曝光设置的格式和验证过的 Unity 6.7 不同")
            return found[4] == 1
    if seen:
        raise ValueError("找得到曝光设置的名字，但读不出它的值")
    return None
