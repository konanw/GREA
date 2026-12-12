"""Read approved package locators for collection. The original WASM verifies them."""
import re

from grea.contracts.reviewed_bodies import PACKAGE_BODY, PACKAGE_EVIDENCE, PACKAGE_INITIALIZERS
from grea.kernel.io import inside, load, safe
from grea.recovery.code.gap_catalog import MIB, pin_bytes

from .generic_instantiations import DECLARATION, instance_pairs, owner_blocks
from .wasm_code_sources import _metadata_v29

HEX = r"[0-9a-f]{64}"
NUMBERED = re.compile(
    r";{1,2} function (\d+) in segment ([0-9a-f]{12,64})"
    r"(?:; shared generic instantiation body at RVA (0x[\da-fA-F]+)|[ \t]+params=.*)?"
)
NO_BODY = "; no WASM body bound for this method"
OLD_SHARED = re.compile(
    rf"; (?:[\w.-]+ )?segment ({HEX})\n"
    r"; MethodDef (\d+), [^\n]* slot (0x[\da-fA-F]+)\n"
    rf"; \(func \(;(\d+);\)[^\n]* body sha256 ({HEX})"
)
BINDING_KEYS = {"moduleSha256", "bodySha256", "functionIndex", "slot", "instance"}


def package_review(base, item):
    """Expand a package selection into the same byte pins as a flat review."""
    package = item["package"]
    folder = safe(base / package["path"])
    index = item["metadataMethodIndex"]
    if folder.name != str(index):
        raise ValueError(f"Review package directory does not match metadataMethodIndex: {index}")
    files = package["files"]
    initializers = files.keys() & set(PACKAGE_INITIALIZERS)
    if len(initializers) > 1:
        raise ValueError(f"Multiple reviewed initializer files: {index}")

    def pin(name):
        return dict(path=str(inside(folder, name)), sha256=files[name])

    row = {key: value for key, value in item.items() if key != "package"}
    row.update(body=pin(PACKAGE_BODY), evidence=[pin(name) for name in PACKAGE_EVIDENCE if name in files])
    if initializers:
        row["initializer"] = pin(initializers.pop())
    return row


def merge_locator(target, claim, index):
    for key, value in claim.items():
        if key in target and target[key] != value:
            raise ValueError(f"Conflicting review package {key}: {index}")
        target[key] = value


def module_digest(prefix, modules, index):
    matches = [digest for digest in modules if digest.startswith(prefix)]
    if len(matches) != 1:
        raise ValueError(f"Review package module is absent or ambiguous: {index}")
    return matches[0]


def wat_locator(text, index, modules, *, shared_file):
    lines = text.splitlines()
    header = lines[0].strip()
    if match := OLD_SHARED.fullmatch("\n".join(lines[:3])):
        module, method, slot, function, body = match.groups()
        if int(method) != index:
            raise ValueError(f"Shared WAT MethodDef differs from review package: {index}")
        return dict(moduleSha256=module_digest(module, modules, index), slot=int(slot, 16),
                    functionIndex=int(function), bodySha256=body)
    if match := NUMBERED.fullmatch(header):
        function, prefix, slot = match.groups()
        locator = dict(moduleSha256=module_digest(prefix, modules, index), functionIndex=int(function))
        if slot is not None:
            declaration = re.match(r"\s*\(func \(;(\d+);\)", lines[1]) if len(lines) > 1 else None
            if not declaration or int(declaration[1]) != int(function):
                raise ValueError(f"Shared WAT function header differs: {index}")
            locator["slot"] = int(slot, 16)
        return locator
    if not shared_file:
        if header == NO_BODY:
            return {}
        if match := re.fullmatch(r"[\da-fA-F]+ func\[(\d+)\](?: <[^>]+>)?:", header):
            return dict(functionIndex=int(match[1]))
    raise ValueError(f"Invalid WAT evidence for review package: {index}")


def markdown_locator(text, modules):
    """Recognize the identity in the introduction before instruction tables."""
    prose = re.split(r"^\s*\|", text, maxsplit=1, flags=re.M)[0]
    result = {}
    hashes = set(re.findall(rf"(?<![0-9a-f]){HEX}(?![0-9a-f])", prose))
    matches = modules & hashes
    if len(matches) == 1:
        result["moduleSha256"] = next(iter(matches))
    patterns = (
        ("bodySha256", rf"(?:方法体|函数体|body)\s*SHA-256\s*(?:为|is)?\s*\x60?({HEX})\b", str),
        ("slot", r"(?:槽|slot|RVA(?:\s+是)?|dump\.cs 的)\s*\x60?(0x[\da-fA-F]+)\b", lambda value: int(value, 16)),
        ("functionIndex", r"(?:function\s+|索引为\s*|函数\s+)\x60?(\d+)\b", int),
    )
    for key, pattern, convert in patterns:
        values = {convert(value) for value in re.findall(pattern, prose, flags=re.I)}
        if len(values) == 1:
            result[key] = values.pop()
    return result


def exact_locator(value, keys, index):
    def valid(key, entry):
        if key in {"functionIndex", "slot"}:
            return type(entry) is int and entry >= 0
        return isinstance(entry, str) and (entry.strip() if key == "instance" else re.fullmatch(HEX, entry))

    if not isinstance(value, dict) or value.keys() != keys or not all(valid(k, v) for k, v in value.items()):
        raise ValueError(f"Invalid machine-readable binding for review package: {index}")
    return value


def package_locator(row, files, modules):
    index = row["metadataMethodIndex"]
    result = {}
    if "source-binding.json" in files:
        merge_locator(result, exact_locator(load(files["source-binding.json"]), BINDING_KEYS, index), index)
    if "package.json" in files:
        spec = load(files["package.json"])
        if (not isinstance(spec, dict) or spec.get("schemaVersion") != 1
                or any(spec.get(key) != row[key] for key in ("metadataMethodIndex", "typeIndex", "name", "type", "assembly"))):
            raise ValueError(f"Package identity differs from the method ledger: {index}")
        body = spec.get("sourceBody")
        kind = body.get("kind") if isinstance(body, dict) else None
        if kind != "unbound":
            if kind not in {"direct", "shared-generic"}:
                raise ValueError(f"Invalid package.json source body: {index}")
            keys = BINDING_KEYS if kind == "shared-generic" else BINDING_KEYS - {"slot", "instance"}
            body = dict(body, slot=body.get("rva"))
            merge_locator(result, exact_locator({key: body.get(key) for key in keys}, keys, index), index)
    for name in ("body.wat.txt", "shared-body.wat.txt"):
        if name not in files:
            continue
        shared_file = name == "shared-body.wat.txt"
        locator = wat_locator(files[name].decode("utf-8-sig"), index, modules, shared_file=shared_file)
        if shared_file and "slot" not in locator:
            raise ValueError(f"Missing slot in shared WAT evidence: {index}")
        merge_locator(result, locator, index)
    if not row.get("sourceBody") or ("slot" in result and "bodySha256" not in result):
        prose = markdown_locator(files["evidence.md"].decode("utf-8-sig"), modules)
        if "bodySha256" in prose:
            if "moduleSha256" not in prose:
                raise ValueError(f"Missing full module digest in shared Markdown evidence: {index}")
            merge_locator(result, prose, index)
    return result


def package_bindings(base, source, rows, packages):
    if not packages:
        return {}
    modules = {pin["sha256"] for pin in source["segments"]}
    locators = {index: package_locator(rows[index], files, modules) for index, files in packages.items()}
    pending = {index for index, locator in locators.items() if "slot" in locator or
               locator.keys() >= {"moduleSha256", "functionIndex"} and rows[index].get("sourceBody")}
    if not pending:
        return locators
    metadata = _metadata_v29(pin_bytes(base, source["metadata"], 128 * MIB))
    dump = pin_bytes(base, source["dump"], 128 * MIB).decode("utf-8-sig")
    blocks = owner_blocks(dump, {rows[index]["typeIndex"] for index in pending})
    for index in sorted(pending):
        locator = locators[index]
        owner = rows[index]["typeIndex"]
        if not 0 <= owner < len(metadata["types"]) or owner not in blocks:
            raise ValueError(f"Missing original review package owner: {index}")
        declaration = metadata["types"][owner]
        ordinal = index - declaration["methodStart"]
        block = blocks[owner]
        methods = list(DECLARATION.finditer(block))
        if len(methods) != declaration["methodCount"] or not 0 <= ordinal < len(methods):
            raise ValueError(f"Review package declaration order differs: {index}")
        if methods[ordinal][1] != "-1":
            if "slot" in locator:
                raise ValueError(f"Shared evidence supplied for an independently addressed method: {index}")
            continue
        pairs = instance_pairs(block, methods, ordinal)
        if "slot" in locator:
            pairs = [pair for pair in pairs if pair[0] == locator["slot"]]
            if "instance" in locator:
                pairs = [pair for pair in pairs if pair[1] == locator["instance"]]
        if len(pairs) != 1:
            raise ValueError(f"Review package does not identify a unique generic slot and instance: {index}")
        slot, instance = pairs[0]
        merge_locator(locator, dict(slot=slot, instance=instance), index)
    return locators
