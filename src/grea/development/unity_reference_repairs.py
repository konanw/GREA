"""Stage explicit reference repairs and byte-preserving moves in an existing Unity project."""
from collections import defaultdict
from pathlib import PurePosixPath
import hashlib
import re

from grea.development.conversion_merge import META_GUID, POINTER, _type
from grea.kernel.io import inside, load, new_output, read, safe, sha, write_json
from grea.kernel.managed_metadata import inspect_managed
from grea.kernel.unity_script_identity import plugin_script_file_id

_META = ".meta"
_BUILTIN_GUIDS = {f"0000000000000000{letter}000000000000000" for letter in "def"}
_MAIN_OBJECTS = {
    ".anim": (74, 7400000, 2),
    ".controller": (91, 9100000, 2),
    ".mat": (21, 2100000, 2),
    ".overridecontroller": (221, 22100000, 2),
    ".shader": (48, 4800000, 3),
}
_PROPERTY = re.compile(rb"^[ \t]*(?:-[ \t]+)?([A-Za-z_][A-Za-z_0-9]*):[ \t]*$")


def _file(root, relative):
    parts = PurePosixPath(relative).parts
    if not parts or ".." in parts or "/".join(parts) != relative:
        raise ValueError(f"Expected a canonical project-relative path: {relative}")
    return inside(root, relative)


def _file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unity_guid_index(project, *, packages=False):
    """Index asset and folder metadata, excluding orphaned metadata."""
    roots = [project / "Assets"]
    if packages:
        roots.extend([project / "Packages", project / "Library/PackageCache"])
    result = defaultdict(list)
    for root in roots:
        for meta in root.rglob("*.meta"):
            asset = meta.with_suffix("")
            if asset.exists() and (match := META_GUID.search(meta.read_bytes())):
                result[match[1].decode()].append(asset.relative_to(project).as_posix())
    return result


def resources_key(path):
    parts = PurePosixPath(path).parts
    folders = [part.casefold() for part in parts[:-1]]
    if folders and parts[0] == "Assets" and "resources" in folders and "editor" not in folders:
        index = len(folders) - folders[::-1].index("resources")
        return PurePosixPath(*parts[index:]).with_suffix("").as_posix().casefold()
    return None


def missing_guids(raw, known, *, property_name=None):
    """Read serialized non-null external PPtrs. Count occurrences, including repeats."""
    pattern = POINTER if property_name is None else _property_pointer(property_name)
    if not raw.startswith(b"%YAML"):
        return []
    return [
        guid for local, value, _ in pattern.findall(raw)
        if int(local) != 0 and (guid := value.decode()) not in known and guid not in _BUILTIN_GUIDS
    ]


def _property_pointer(name):
    return re.compile(rb"^[ \t]*(?:-[ \t]+)?" + re.escape(name.encode()) + rb":[ \t]*" + POINTER.pattern, re.M)


def _verified_script(path, raw, namespace, name, local_id):
    if path.suffix.lower() == ".cs":
        return local_id == 11500000 and _type(path) == (namespace, name)
    if path.suffix.lower() == ".dll":
        full_name = f"{namespace}.{name}" if namespace else name
        return local_id == plugin_script_file_id(namespace, name) and full_name in inspect_managed(raw)["types"]
    return False


def _verified_package(project, relative):
    parts = PurePosixPath(relative).parts
    if parts[0] == "Packages" and len(parts) > 2:
        root = "/".join(parts[:2])
        package_name = parts[1]
        embedded = True
    elif parts[:2] == ("Library", "PackageCache") and len(parts) > 3:
        root = "/".join(parts[:3])
        package_name = parts[2].partition("@")[0]
        embedded = False
    else:
        raise ValueError(f"Expected a project package script: {relative}")
    descriptor_path = f"{root}/package.json"
    descriptor_raw = read(_file(project, descriptor_path))
    descriptor = load(descriptor_raw)
    lock_path = "Packages/packages-lock.json"
    lock_raw = read(_file(project, lock_path))
    dependency = load(lock_raw).get("dependencies", {}).get(package_name, {})
    if (descriptor.get("name") != package_name
            or (embedded and dependency.get("source") != "embedded")
            or (not embedded and (dependency.get("source") not in {"builtin", "registry"}
                                  or dependency.get("version") != descriptor.get("version")
                                  or _file(project, f"Packages/{package_name}").exists()))):
        raise ValueError(f"Package identity differs from the active lock: {relative}")
    return dict(name=package_name, version=descriptor["version"],
                descriptor=descriptor_path, descriptorSha256=sha(descriptor_raw),
                lock=lock_path, lockSha256=sha(lock_raw))


def _verified_target(project, relative, known, class_id, local_id, script):
    path = _file(project, relative)
    suffix = path.suffix.lower()
    package = None
    if not relative.startswith("Assets/"):
        if script is None or suffix != ".cs":
            raise ValueError(f"Only a verified package script can be referenced outside Assets: {relative}")
        package = _verified_package(project, relative)
    explicit = class_id is not None
    if not explicit or suffix == ".shader":
        expected = _MAIN_OBJECTS.get(suffix)
        if expected is None or explicit and (class_id, local_id) != expected[:2]:
            raise ValueError(f"Unsupported reference target identity: {relative}")
        class_id, local_id, kind = expected
    else:
        kind = 3 if suffix in {".prefab", ".unity", ".cs", ".dll"} else 2
    raw = read(path, max_bytes=128 * 1024**2)
    meta = read(path.parent / (path.name + _META))
    [guid] = [value.decode() for value in META_GUID.findall(meta)]
    if known.get(guid) != [relative]:
        raise ValueError(f"Reference target is missing or has an ambiguous GUID: {relative}")
    if script is not None:
        verified = class_id == 115 and _verified_script(path, raw, *script, local_id)
    elif suffix == ".shader":
        verified = b"\nShaderImporter:" in meta and re.search(rb'^\s*Shader\s+"', raw, re.M)
    else:
        object_header = rb"^--- !u!" + str(class_id).encode() + rb" &" + str(local_id).encode() + rb"\r?$"
        main_id = rb"^  mainObjectFileID: " + str(local_id).encode() + rb"\r?$"
        importer = {".prefab": b"PrefabImporter", ".unity": b"DefaultImporter"}.get(suffix, b"NativeFormatImporter")
        verified = (
            raw.startswith(b"%YAML") and len(re.findall(object_header, raw, re.M)) == 1
            and b"\n" + importer + b":" in meta
            and (explicit or re.search(main_id, meta, re.M))
        )
    if not verified:
        raise ValueError(f"Unverified target object: {relative}: {class_id}/{local_id}")
    result = dict(path=relative, guid=guid, classId=class_id, fileId=local_id, type=kind,
                  sha256=sha(raw), metaSha256=sha(meta))
    if package:
        result["package"] = package
    return result


def _repair_bindings(project, known, dependencies, relative, raw, bindings):
    pointers = list(POINTER.finditer(raw))
    property_matches = defaultdict(list)
    for ordinal, pointer in enumerate(pointers):
        line = raw.rfind(b"\n", 0, pointer.start()) + 1
        if prop := _PROPERTY.fullmatch(raw[line:pointer.start()]):
            property_matches[prop[1].decode()].append(ordinal)

    changes, replacements = [], {}
    for binding in bindings:
        before = binding["guid"], binding["fileId"], binding["type"]
        if before[0] in known or before[0] in _BUILTIN_GUIDS:
            raise ValueError(f"Refusing to rebind a resolved GUID: {relative}: {before[0]}")
        if not before[1]:
            raise ValueError(f"Refusing to rebind a null reference: {relative}")
        script = binding.get("targetScript")
        script_key = (script["namespace"], script["name"]) if script else None
        target_key = binding["target"], binding.get("targetClassId"), binding.get("targetFileId"), script_key
        if (target_key[1] is None) != (target_key[2] is None) or (script_key is not None and target_key[1] != 115):
            raise ValueError(f"Target class ID and file ID must be supplied together: {relative}")
        if target_key not in dependencies:
            dependencies[target_key] = _verified_target(project, target_key[0], known, *target_key[1:])
        target = dependencies[target_key]
        if target_key[2] is None and before[1] != target["fileId"]:
            raise ValueError(f"File ID mismatch: {relative}: {target['path']}")

        prop = binding.get("property")
        ordinal = binding.get("ordinal")
        if not prop and ordinal is None:
            raise ValueError(f"Expected a property or pointer ordinal: {relative}")
        matches = property_matches.get(prop, ()) if prop else range(len(pointers))
        if ordinal is not None:
            matches = (ordinal,) if ordinal in matches else ()
        selected = []
        for index in matches:
            local, guid, kind = pointers[index].groups()
            if (guid.decode(), int(local), int(kind)) != before:
                continue
            if index in replacements:
                raise ValueError(f"Overlapping reference bindings: {relative}: {index}")
            replacements[index] = target
            selected.append(index)
        if not selected:
            raise ValueError(f"Reference was not found: {relative}: {prop}: {before[0]}")
        changes.append(dict(binding, newGuid=target["guid"], newFileId=target["fileId"],
                            newType=target["type"], references=len(selected)))

    chunks, offset = [], 0
    for index, target in sorted(replacements.items()):
        pointer = pointers[index]
        for group, value in enumerate((target["fileId"], target["guid"], target["type"]), 1):
            chunks.extend((raw[offset:pointer.start(group)], str(value).encode()))
            offset = pointer.end(group)
    chunks.append(raw[offset:])
    return b"".join(chunks), changes


def stage_request(project, request, output):
    """Validate a reviewed repair request and stage its delta without touching the project."""
    from grea.contracts.unity_reference_repairs import validate

    request = safe(request)
    raw = read(request, max_bytes=128 * 1024**2)
    spec = load(raw)
    validate(spec)
    manifest = stage(project, output, spec["references"], spec.get("moves", ()), protected=(request,))
    return dict(status="staged", manifest=str(safe(output) / "apply.json"), requestSha256=sha(raw),
                files=len(manifest["files"]), moves=len(manifest["move"]),
                references=sum(binding["references"] for entry in manifest["files"] for binding in entry["bindings"]))


def stage(project, output, references, moves=(), *, protected=()):
    """Create a hash-pinned delta from named properties and explicit native targets.

    Each consumer row supplies path, provenance and bindings. A binding names
    a property or pointer ordinal and gives its GUID, file ID, type and target.
    Moves supply a file pair and its
    expected GUID, plus provenance, and are recorded without making payload copies.
    """
    project = safe(project)
    known = unity_guid_index(project, packages=True)
    dependencies, files, replacements, payloads, planned = {}, [], [], {}, []
    for row in references:
        relative = row["path"]
        path = _file(project, relative)
        if not relative.startswith("Assets/") or path.suffix.lower() not in {".overridecontroller", ".mat", ".prefab"}:
            raise ValueError(f"Unsupported reference consumer: {relative}")
        if relative in payloads:
            raise ValueError(f"Duplicate reference consumer: {relative}")
        old = read(path, max_bytes=128 * 1024**2)
        meta = read(_file(project, relative + _META))
        [consumer_guid] = [value.decode() for value in META_GUID.findall(meta)]
        if known.get(consumer_guid) != [relative] or not old.startswith(b"%YAML"):
            raise ValueError(f"Unverified reference consumer: {relative}")
        old_sha = sha(old)
        if row.get("sha256", old_sha) != old_sha:
            raise ValueError(f"Reference consumer changed: {relative}")
        updated, changes = _repair_bindings(project, known, dependencies, relative, old, row["bindings"])
        if not changes:
            raise ValueError(f"No repairs for {relative}")
        payloads[relative] = updated
        files.append(dict(path=relative, sha256=sha(updated), bytes=len(updated), source=row["source"],
                          guid=consumer_guid, metaSha256=sha(meta), bindings=changes))
        replacements.append(dict(path=relative, sha256=old_sha))

    occupied_keys = {key for paths in known.values() for path in paths if (key := resources_key(path))}
    destinations, sources, adopted = set(), set(), set()
    for row in moves:
        origin, destination, guid = row["from"], row["path"], row["guid"]
        key = resources_key(destination)
        old_meta = _file(project, origin + _META)
        if (not key or key in occupied_keys or not origin.startswith("SourceRecovery/") or
                PurePosixPath(origin).suffix.lower() != ".bytes" or
                PurePosixPath(destination).suffix.lower() != ".bytes"):
            raise ValueError(f"Expected a vacated Resources TextAsset key: {destination}")
        metadata = read(old_meta)
        if guid in known or guid in adopted or META_GUID.findall(metadata) != [guid.encode()]:
            raise ValueError(f"Move GUID is invalid or already present: {origin}: {guid}")
        if b"\nTextScriptImporter:" not in metadata:
            raise ValueError(f"Unverified TextAsset importer: {origin}")
        for ending in ("", _META):
            src, dest = origin + ending, destination + ending
            if dest.casefold() in destinations or src.casefold() in sources or _file(project, dest).exists():
                raise ValueError(f"Conflicting asset move: {src} -> {dest}")
            destinations.add(dest.casefold())
            sources.add(src.casefold())
            planned.append(dict(**{"from": src}, path=dest, sha256=_file_sha(_file(project, src)),
                                source=row["source"], guid=guid))
        occupied_keys.add(key)
        adopted.add(guid)

    manifest = dict(schemaVersion=1, target=project.name, files=files, replace=replacements, remove=[],
                    move=planned, dependencies=list(dependencies.values()))
    output = new_output(output, [project, *protected])
    for relative, contents in payloads.items():
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    write_json(output / "apply.json", manifest)
    return manifest
