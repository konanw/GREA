"""Collect Android IL2CPP payloads and normalize exact v29 metadata layouts."""

from contextlib import ExitStack
import hashlib
import re
import shutil
import stat
import struct
import tempfile
from zipfile import BadZipFile, ZipFile

from grea.recovery.code.wasm.il2cpp_images import images
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
from grea.recovery.io import load, new_output, read, safe, sha, write_json

BINARY_LIMIT = 1024**3
METADATA_LIMIT = 256 * 1024**2
METADATA_MAGIC = 0xFAB11BAF
METADATA_MEMBER = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
TABLES = (
    "stringLiterals", "stringLiteralData", "strings", "events", "properties", "methods",
    "parameterDefaults", "fieldDefaults", "defaultData", "fieldMarshaledSizes", "parameters",
    "fields", "genericParameters", "genericParameterConstraints", "genericContainers",
    "nestedTypes", "interfaces", "vtableMethods", "interfaceOffsets", "typeDefinitions",
    "images", "assemblies", "fieldRefs", "referencedAssemblies", "attributeData",
    "attributeDataRanges", "unresolvedParameterTypes", "unresolvedParameterRanges",
    "windowsRuntimeTypeNames", "windowsRuntimeStrings", "exportedTypeDefinitions",
)
ABIS = ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")


def pinned_bytes(path, expected, limit):
    data = read(path, max_bytes=limit)
    if sha(data) != expected:
        raise ValueError(f"Input SHA-256 mismatch: {path}")
    return data


def _archives(source, kind, stack):
    yield None, source
    if kind != ".xapk":
        return
    names = set()
    total = 0
    for entry in source.infolist():
        if entry.is_dir() or not entry.filename.lower().endswith(".apk"):
            continue
        total += entry.file_size
        if entry.filename in names or len(names) >= 128 or total > 16 * 1024**3:
            raise ValueError("Duplicate or oversized XAPK split inventory")
        names.add(entry.filename)
        split = stack.enter_context(tempfile.TemporaryFile())
        with source.open(entry) as stream:
            shutil.copyfileobj(stream, split)
        yield entry.filename, stack.enter_context(ZipFile(split))


def extract(package, expected, abi, output):
    package = safe(package)
    kind = package.suffix.lower()
    if kind not in (".apk", ".aab", ".xapk") or abi not in ABIS:
        raise ValueError("Expected an APK, AAB or XAPK and a supported Android ABI")
    names = (f"lib/{abi}/libil2cpp.so", METADATA_MEMBER)
    matches = {name: [] for name in names}
    try:
        with package.open("rb") as stream, ExitStack() as stack:
            package_hash = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024**2), b""):
                package_hash.update(chunk)
            digest = package_hash.hexdigest()
            if digest != expected:
                raise ValueError("Android package SHA-256 mismatch")
            size = stream.tell()
            source = stack.enter_context(ZipFile(stream))
            for split, archive in _archives(source, kind, stack):
                for entry in archive.infolist():
                    name = entry.filename.partition("/")[2] if kind == ".aab" else entry.filename
                    if name in matches:
                        matches[name].append((split, archive, entry))
            payloads = []
            data = {}
            for name, limit in zip(names, (BINARY_LIMIT, METADATA_LIMIT)):
                if len(matches[name]) != 1:
                    raise ValueError(f"Expected exactly one {name}; found {len(matches[name])}")
                split, archive, entry = matches[name][0]
                if not 0 < entry.file_size <= limit or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError(f"Unsupported archive payload: {entry.filename}")
                payload = archive.read(entry)
                filename = name.rsplit("/", 1)[1]
                data[filename] = payload
                payloads.append(dict(member=entry.filename, split=split, path=filename,
                                     bytes=len(payload), sha256=sha(payload)))
    except (BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError(f"Invalid Android package: {exc}") from exc
    out = new_output(output, [package])
    for filename, payload in data.items():
        (out / filename).write_bytes(payload)
    result = dict(schemaVersion=1, status="extracted", abi=abi, format=kind[1:],
                  bytes=size, sha256=digest, payloads=payloads)
    write_json(out / "android.json", result)
    return result


def _unpack_at(fmt, raw, offset):
    if type(offset) is not int or not 0 <= offset <= len(raw) - struct.calcsize(fmt):
        raise ValueError("Metadata recipe offset outside input")
    return struct.unpack_from(fmt, raw, offset)


def _xxtea_directory(raw, offset, length, key):
    if length < 8 or length > 4096 or length % 4:
        raise ValueError("Unsupported encrypted directory length")
    words = list(_unpack_at(f"<{length // 4}I", raw, offset))
    y = words[0]
    for round_number in range(6 + 52 // len(words), 0, -1):
        total = round_number * 0x9E3779B9 & 0xFFFFFFFF
        selector = total >> 2 & 3
        for i in reversed(range(len(words))):
            z = words[i - 1]
            shifts = ((z >> 5) ^ (y << 2)) + ((y >> 3) ^ (z << 4))
            keyed = (total ^ y) + (key[(i & 3) ^ selector] ^ z)
            y = words[i] = (words[i] - (shifts ^ keyed)) & 0xFFFFFFFF
    if words[-1] != length - 4:
        raise ValueError("Decoded metadata directory length mismatch")
    return words[:-1]


def _normalize_envelope(raw, binary, recipe):
    required = {"schemaVersion", "magicHex", "trailerOffsetAt", "trailerSizeAt", "keyAt",
                "tables", "reversedLiteralRows", "xorByteAt", "preservedNameByteAt"}
    if (not isinstance(recipe, dict) or set(recipe) != required or recipe["schemaVersion"] != 1
            or not isinstance(recipe["magicHex"], str) or not re.fullmatch(r"(?:[0-9a-f]{2}){1,64}", recipe["magicHex"])
            or not isinstance(recipe["tables"], dict) or set(recipe["tables"]) != set(TABLES)
            or type(recipe["reversedLiteralRows"]) is not bool
            or not raw.startswith(bytes.fromhex(recipe["magicHex"]))):
        raise ValueError("Invalid v29 metadata envelope recipe or signature")
    end, = _unpack_at("<Q", raw, recipe["trailerOffsetAt"])
    length, = _unpack_at("<I", raw, recipe["trailerSizeAt"])
    key = _unpack_at("<4I", raw, recipe["keyAt"])
    if end < 256 or end + length != len(raw):
        raise ValueError("Encrypted directory is not the exact metadata trailer")
    words = _xxtea_directory(raw, end, length, key)
    result = bytearray(raw[:end])
    struct.pack_into("<II", result, 0, METADATA_MAGIC, 29)
    cursor = 256
    ranges = {}
    seen_slots = set()
    for index, name in enumerate(TABLES):
        slots = recipe["tables"][name]
        if (not isinstance(slots, list) or len(slots) != 3
                or any(type(x) is not int for x in slots)):
            raise ValueError(f"Invalid directory recipe for {name}")
        start_at, size_at, alignment = slots
        if (start_at == size_at or alignment not in (1, 2, 4, 8, 16)
                or any(x % 4 or not 0 <= x < len(words) * 4 or x in seen_slots for x in slots[:2])):
            raise ValueError(f"Invalid or reused directory slot for {name}")
        seen_slots.update(slots[:2])
        start, size = words[start_at // 4], words[size_at // 4]
        if start != ((cursor + alignment - 1) & -alignment) or start + size > end or any(raw[cursor:start]):
            raise ValueError(f"Invalid decoded directory range for {name}")
        struct.pack_into("<II", result, 8 + index * 8, start, size)
        ranges[name] = (start, size)
        cursor = start + size
    if cursor != end:
        raise ValueError("Metadata tables do not cover the decoded payload")
    if recipe["reversedLiteralRows"]:
        start, size = ranges["stringLiterals"]
        if size % 8:
            raise ValueError("Invalid literal row size")
        for pos in range(start, start + size, 8):
            offset, count = struct.unpack_from("<II", raw, pos)
            struct.pack_into("<II", result, pos, count, offset)
    xor, = _unpack_at("<B", binary, recipe["xorByteAt"])
    special, = _unpack_at("<I", binary, recipe["preservedNameByteAt"])
    for name in ("stringLiteralData", "strings"):
        start, size = ranges[name]
        translation = bytes(b if name == "strings" and b in (0, special) else b ^ xor for b in range(256))
        result[start:start + size] = raw[start:start + size].translate(translation)
    return bytes(result)


def metadata_tables(raw):
    if len(raw) < 8:
        raise ValueError("Truncated IL2CPP metadata header")
    magic, version = struct.unpack_from("<II", raw)
    if magic != METADATA_MAGIC or version != 29:
        label = f"standard version {version}" if magic == METADATA_MAGIC else "unrecognized envelope"
        raise ValueError(f"Unsupported IL2CPP metadata ({label}); expected v29 or an explicit v29 envelope recipe")
    parsed = _metadata_v29(raw)
    table = {name: struct.unpack_from("<II", raw, 8 + index * 8) for index, name in enumerate(TABLES)}
    end = 256
    for start, size in sorted(table.values()):
        if size:
            if start < end:
                raise ValueError("Overlapping v29 metadata tables")
            end = start + size
    start, size = table["stringLiterals"]
    if size % 8:
        raise ValueError("Invalid v29 literal table size")
    limit = table["stringLiteralData"][1]
    if any(offset + count > limit for count, offset in struct.iter_unpack("<II", raw[start:start + size])):
        raise ValueError("Literal outside the v29 data table")
    list(images(raw, parsed["typeCount"]))
    return table


def normalize(source, expected, output, *, recipe=None, expected_recipe=None, binary=None, expected_binary=None):
    source = safe(source)
    raw = pinned_bytes(source, expected, METADATA_LIMIT)
    inputs = [source]
    provenance = {}
    if any(x is not None for x in (recipe, expected_recipe, binary, expected_binary)):
        if not all((recipe, expected_recipe, binary, expected_binary)):
            raise ValueError("An envelope recipe and its binary require both SHA-256 pins")
        recipe, binary = safe(recipe), safe(binary)
        inputs.extend((recipe, binary))
        profile = load(pinned_bytes(recipe, expected_recipe, 64 * 1024))
        binary_data = pinned_bytes(binary, expected_binary, BINARY_LIMIT)
        raw = _normalize_envelope(raw, binary_data, profile)
        provenance = dict(recipeSha256=expected_recipe, binarySha256=expected_binary)
    tables = metadata_tables(raw)
    out = new_output(output, inputs)
    (out / "metadata-v29.dat").write_bytes(raw)
    result = dict(schemaVersion=1, status="normalized", sourceSha256=expected, **provenance,
                  version=29, bytes=len(raw), sha256=sha(raw),
                  tables={key: dict(offset=start, bytes=size) for key, (start, size) in tables.items()})
    write_json(out / "metadata.json", result)
    return result
