"""Static MonoScript pointer verification for a Unity layer move."""
from collections import Counter, defaultdict
from pathlib import PurePosixPath
import re

from grea.kernel.managed_metadata import inspect_managed
from grea.kernel.unity_script_identity import plugin_script_file_id

META_GUID = re.compile(rb"^guid:[ \t]*([0-9a-fA-F]{32})[ \t]*\r?$", re.M)
OBJECT_HEADER = re.compile(rb"^--- !u!(\d+)(?:[ \t]+&(-?\d+))?(?:[ \t\r\n]|$)")
FIELD = re.compile(rb"^[ \t]*m_Script:[ \t]*([^\r\n]*)")
POINTER = re.compile(rb"\{([^}]*)\}")
SERIALIZED_ASSETS = {".prefab", ".unity", ".asset"}
BASELINE_FIELDS = ("path", "objectId", "guid", "fileId")


def baseline_keys(document):
    if not isinstance(document, dict) or set(document) != {"unresolvedScripts"}:
        raise ValueError("Expected a JSON object with an unresolvedScripts list")
    rows = document["unresolvedScripts"]
    if not isinstance(rows, list):
        raise ValueError("unresolvedScripts must be a list")
    keys = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(BASELINE_FIELDS) or not all(
            isinstance(value, str) for value in row.values()
        ):
            raise ValueError("Every unresolvedScripts entry needs path, objectId, guid and fileId strings")
        path, object_id, guid, file_id = (row[field] for field in BASELINE_FIELDS)
        asset = PurePosixPath(path)
        if (asset.as_posix() != path or asset.parts[:1] not in (("Assets",), ("ProjectSettings",))
                or ".." in asset.parts or "\\" in path or asset.suffix.lower() not in SERIALIZED_ASSETS
                or not re.fullmatch(r"[a-f0-9]{32}", guid)
                or not all(re.fullmatch(r"-?[0-9]+", number) for number in (object_id, file_id))):
            raise ValueError(f"Invalid unresolvedScripts entry: {row}")
        key = (path, object_id, guid, file_id)
        if key in keys:
            raise ValueError(f"Duplicate unresolvedScripts entry: {row}")
        keys.add(key)
    return keys


def metas(layout):
    by_path, by_guid = {}, defaultdict(list)
    for root in layout.roots:
        for path in sorted(root.rglob("*.meta")):
            asset = path.with_suffix("")
            if not asset.exists():
                continue
            matches = META_GUID.findall(path.read_bytes())
            if len(matches) == 1:
                key = matches[0].decode().lower()
                relative = asset.relative_to(layout.root).as_posix()
                by_path[relative] = key
                by_guid[key].append(relative)
    return by_path, by_guid


def _pointers(root):
    for scope in (root / "Assets", root / "ProjectSettings"):
        for path in sorted(scope.rglob("*")):
            if path.suffix.lower() not in SERIALIZED_ASSETS or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            with path.open("rb") as stream:
                header = stream.read(64).lstrip(b"\xef\xbb\xbf \r\n")
                if not header.startswith((b"%YAML", b"--- !u!")):
                    yield relative, 0, None, ""
                    continue
                yield relative, 0, {}, ""
                stream.seek(0)
                behaviour = False
                object_id = ""
                lines = enumerate(stream, 1)
                for number, line in lines:
                    header = OBJECT_HEADER.match(line)
                    if header:
                        behaviour = header[1] == b"114"
                        object_id = (header[2] or b"").decode("ascii")
                    if not behaviour:
                        continue
                    match = FIELD.match(line)
                    if not match:
                        continue
                    pointer = match[1].strip()
                    if pointer.startswith(b"{") and b"}" not in pointer:
                        # Unity sometimes wraps flow mappings over two physical lines.
                        while b"}" not in pointer and len(pointer) < 1024:
                            _, more = next(lines, (None, b""))
                            if not more:
                                break
                            pointer += more.strip()
                    match = POINTER.fullmatch(pointer)
                    pairs = [field.strip().partition(b":") for field in match[1].split(b",")] if match else []
                    yield relative, number, {key.strip(): value.strip() for key, _, value in pairs}, object_id


def references(layout, by_guid, moved_guids=(), *, baseline=()):
    """Resolve each literal pointer and count references to migrated scripts."""
    used = Counter()
    counts = Counter()
    diagnostics = Counter()
    first = {}
    dlls = {}
    unused = set(baseline)
    known = []
    unresolved = []
    for path, line, pointer, object_id in _pointers(layout.root):
        if not line:
            counts["binaryAssets" if pointer is None else "yamlAssets"] += 1
            if pointer is not None:
                continue
            reason, guid, local_id = "unsupported_binary_asset", "", ""
        else:
            counts["scriptPointers"] += 1
            guid = pointer.get(b"guid", b"").decode("ascii", "replace").lower()
            local_id = pointer.get(b"fileID", b"").decode("ascii", "replace")
            used[guid] += 1
            owners = by_guid.get(guid, [])
            reason = ""
            if not guid or not local_id:
                if local_id == "0" and path.startswith("ProjectSettings/"):
                    counts["settingsWithoutScriptGuid"] += 1
                    continue
                reason = "null_script" if local_id == "0" else "invalid_script_pointer"
            elif len(owners) != 1:
                reason = "ambiguous_guid" if owners else "unresolved_guid"
            else:
                asset = owners[0]
                if asset.endswith(".cs") and local_id == "11500000":
                    counts["resolvedPointers"] += 1
                    counts["movedPointers"] += int(guid in moved_guids)
                elif asset.endswith(".dll"):
                    if asset not in dlls:
                        try:
                            types = inspect_managed((layout.root / asset).read_bytes())["types"]
                        except ValueError:
                            types = []
                        dlls[asset] = Counter(str(plugin_script_file_id(*name.rpartition(".")[::2])) for name in types)
                    if dlls[asset][local_id] == 1:
                        counts["resolvedPointers"] += 1
                    else:
                        reason = "unresolved_dll_script"
                else:
                    reason = "invalid_script_target"
        if reason:
            if reason == "unresolved_guid":
                row = dict(path=path, objectId=object_id, guid=guid, fileId=local_id, line=line)
                identity = (path, object_id, guid, local_id)
                if identity in unused:
                    unused.remove(identity)
                    known.append(row)
                    continue
                unresolved.append(row)
            key = (reason, guid, local_id) if line else (reason, path, "")
            diagnostics[key] += 1
            first.setdefault(key, (path, line))
    problems = [dict(reason=key[0], guid=key[1] if first[key][1] else None, fileId=key[2],
                     path=first[key][0], line=first[key][1], occurrences=count)
                for key, count in sorted(diagnostics.items())]
    return dict(status="blocked" if diagnostics else "ok", counts=dict(counts), problems=problems,
                unresolvedScripts=unresolved, knownBaselineProblems=known,
                unusedBaselineEntries=[dict(zip(BASELINE_FIELDS, key)) for key in sorted(unused)]), used


def verify_pairs(by_guid, moves):
    for row in moves:
        if by_guid.get(row["guid"]) != [row["to"]]:
            raise ValueError(f'Moved script GUID could not be resolved at {row["to"]}')
