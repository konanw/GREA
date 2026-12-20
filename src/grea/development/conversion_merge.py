"""Add ordered converted asset batches to an isolated copy of an owned Unity project."""
from collections import Counter
from pathlib import Path
import re
import shutil

from grea.contracts.conversion_batches import MERGE, validate
from grea.kernel.conversion_inputs import identity, local_path, manifest, pinned_file, rows
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json
from grea.kernel.managed_metadata import inspect_managed
from grea.kernel.unity_script_identity import plugin_script_file_id

META_GUID = re.compile(rb"^guid: ([0-9a-f]{32})\r?$", re.M)
POINTER = re.compile(rb"\{fileID:[ \t]*(-?\d+),[ \t]*guid:[ \t]*([0-9a-f]{32}),[ \t]*type:[ \t]*(\d+)\}")
SHADER = re.compile(rb"^--- !u!48(?:\s|$)", re.M)
CODE = {".cs", ".asmdef", ".asmref"}
TEXT_ASSETS = {".meta", ".prefab", ".unity", ".asset", ".mat", ".controller", ".overridecontroller",
               ".anim", ".mixer", ".playable", ".signal", ".physicsmaterial2d", ".lighting",
               ".shadervariants", ".preset", ".spriteatlas", ".guiskin"}
PROJECT_ROOTS = ("Assets", "Packages", "ProjectSettings")
SOURCE_SCRIPT = b"11500000"


def _inventory(root):
    files, seen = {}, {}
    root = safe(root)
    if not root.is_dir():
        fail("CONVERSION_PROJECT_ROOT", root, "Expected an existing Unity project directory")
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            fail("CONVERSION_ASSET_FILE", path, "Expected a regular file or directory")
        normalized = relative.casefold()
        if normalized in seen:
            fail("CONVERSION_ASSET_CASE_COLLISION", path, f"Conflicts with {seen[normalized]}")
        seen[normalized] = relative
        if path.is_file():
            files[relative] = path
    return files


def _guid(path):
    # Inventories reject links before reading. Meta files are small relative to assets.
    with path.open("rb") as stream:
        raw = stream.read(16 * 1024**2 + 1)
    if len(raw) > 16 * 1024**2:
        fail("CONVERSION_META_LIMIT", path, "Meta file exceeds the read budget")
    matches = META_GUID.findall(raw)
    if len(matches) != 1:
        fail("CONVERSION_ASSET_GUID", path, "Expected one literal Unity .meta GUID")
    return matches[0]


def _guids(files):
    return {key: _guid(path) for key, path in files.items() if key.endswith(".meta")}


def _generated(relative):
    asset = relative.removesuffix(".meta")
    return (asset == "Game/Scripts" or asset == "Scripts" or
            asset.startswith(("Game/Scripts/", "Scripts/")) or Path(asset).suffix.lower() in CODE)


def _type(path):
    # Conversion emits one named declaration per slot, with its type in the filename.
    source = read(path)
    name = path.stem
    if not re.search(rb"\b(?:class|struct)\s+" + re.escape(name.encode()) + rb"\b", source):
        return None
    namespace = re.search(rb"^\s*namespace\s+([\w.]+)\s*[{;]", source, re.M)
    return (namespace[1].decode() if namespace else "", name)


def _ugui_scripts(project, catalog):
    package = "com.unity.ugui"
    manifest_path = project / "Packages/manifest.json"
    if not manifest_path.is_file():
        return catalog
    version = load(read(manifest_path)).get("dependencies", {}).get(package)
    embedded = project / "Packages" / package
    roots = [embedded] if embedded.is_dir() else sorted((project / "Library/PackageCache").glob(package + "@*"))
    declared = {}
    for root in roots:
        descriptor = root / "package.json"
        if not descriptor.is_file():
            continue
        metadata = load(read(descriptor))
        if metadata.get("name") != package or (root != embedded and metadata.get("version") != version):
            continue
        for relative, meta in _inventory(root).items():
            if not relative.endswith(".cs.meta"):
                continue
            source = meta.with_suffix("")
            script = _type(source) if source.is_file() else None
            if script:
                namespace, name = script
                full = f"{namespace}.{name}" if namespace else name
                declared.setdefault(full, set()).add(_guid(meta).decode())
    result = {key: value for key, value in catalog.items() if key not in declared}
    result.update({key: next(iter(guids)) for key, guids in declared.items() if len(guids) == 1})
    return result


def _plugin_types(files, metas):
    declared = {}
    for relative, path in files.items():
        if path.suffix.lower() != ".dll" or relative + ".meta" not in metas:
            continue
        try:
            metadata = inspect_managed(read(path, max_bytes=64 * 1024**2))
        except ValueError:
            continue  # Native plugins and DLLs without readable managed declarations are not candidates.
        for full in metadata["types"]:
            declared.setdefault(full, set()).add(metas[relative + ".meta"])
    return declared


def _scripts(incoming, guids, batch, target, packages, plugins):
    # Provider placeholders retain their original GUIDs outside Assets; those
    # GUIDs can still be used by serialized assets in the conversion.
    provider = batch / "SourceRecovery/Code/Provider/Assets/Scripts"
    sources = [(relative, incoming[relative.removesuffix(".meta")], guid)
               for relative, guid in guids.items()
               if relative.endswith(".cs.meta") and relative.removesuffix(".meta") in incoming]
    if provider.exists():
        files = _inventory(provider)
        sources.extend((f"Game/Scripts/{relative}", files[relative.removesuffix(".meta")], _guid(path))
                       for relative, path in files.items()
                       if relative.endswith(".cs.meta") and relative.removesuffix(".meta") in files)
    bindings = {}
    for relative, path, guid in sources:
        target_meta = target.get(relative)
        if target_meta is None and relative.startswith("Scripts/"):
            target_meta = target.get(f"Game/{relative}")
        if target_meta is not None:
            binding = (SOURCE_SCRIPT, target_meta)
        else:
            script = _type(path)
            if script is None:
                continue
            namespace, name = script
            full = f"{namespace}.{name}" if namespace else name
            if full in packages:
                binding = (SOURCE_SCRIPT, packages[full].encode())
            elif len(owners := plugins.get(full, ())) == 1:
                binding = (str(plugin_script_file_id(namespace, name)).encode(), next(iter(owners)))
            else:
                continue
        if bindings.setdefault(guid, binding) != binding:
            fail("CONVERSION_SCRIPT_AMBIGUOUS", path, "Source MonoScript GUID has multiple targets")
    return bindings


def _is_shader(path):
    if path.suffix.lower() not in (".asset", ".shader"):
        return False
    with path.open("rb") as stream:
        header = stream.read(1024)
    return header.startswith(b"%YAML") and bool(SHADER.search(header))


def _selection(incoming, source_guids, target, target_guids, scripts=False):
    shaders = {name for name, path in incoming.items() if not name.endswith(".meta") and _is_shader(path)}
    selected, remaps, diagnostics = [], {}, []
    target_names = {name.casefold(): name for name in target}
    occupied = set(target_guids.values())
    for name, path in incoming.items():
        asset = name.removesuffix(".meta")
        if _generated(name) and not scripts:
            continue
        existing = target_names.get(name.casefold())
        if existing is not None:
            if name in source_guids and existing in target_guids and source_guids[name] != target_guids[existing]:
                before, after = source_guids[name], target_guids[existing]
                if remaps.setdefault(before, after) != after:
                    fail("CONVERSION_GUID_AMBIGUOUS", path, "Source GUID has multiple existing destinations")
            continue
        if asset in shaders:
            continue
        if name in source_guids and source_guids[name] in occupied:
            fail("CONVERSION_GUID_DUPLICATE", path, "New path would reuse a GUID already present in the target")
        if name in source_guids:
            occupied.add(source_guids[name])
        if not name.endswith(".meta") and name + ".meta" not in incoming and (name + ".meta").casefold() not in target_names:
            diagnostics.append(dict(code="CONVERSION_ASSET_META_MISSING", path=name))
        selected.append(name)
    if ambiguous := remaps.keys() & {source_guids[name] for name in selected if name in source_guids}:
        fail("CONVERSION_GUID_AMBIGUOUS", next(iter(sorted(ambiguous))).decode(),
             "Source GUID is shared by skipped and copied paths")
    return selected, shaders, remaps, diagnostics


def _copy_assets(incoming, selected, destination, known, bindings, remaps):
    script_refs, unresolved = Counter(), Counter()
    script_files = guid_files = guid_refs = 0

    for relative in selected:
        source, target = incoming[relative], destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix == ".meta" and source.with_suffix("").is_dir():
            target.with_suffix("").mkdir(parents=True, exist_ok=True)
        if source.suffix.lower() not in TEXT_ASSETS:
            shutil.copy2(source, target)
            continue
        data = read(source, max_bytes=128 * 1024**2)
        if source.suffix != ".meta" and not data.startswith(b"%YAML"):
            shutil.copy2(source, target)
            continue
        scripts = fixes = 0

        def replace(match):
            nonlocal scripts, fixes
            local, guid, kind = match.groups()
            if local == SOURCE_SCRIPT and kind == b"3" and guid not in known:
                if guid in bindings:
                    scripts += 1
                    script_refs[guid.decode()] += 1
                    local, guid = bindings[guid]
                    return b"{fileID: " + local + b", guid: " + guid + b", type: 3}"
                if guid not in remaps:
                    unresolved[guid.decode()] += 1
            if guid in remaps:
                fixes += 1
                return match[0].replace(guid, remaps[guid], 1)
            return match[0]

        updated = POINTER.sub(replace, data)
        if updated != data:
            target.write_bytes(updated)
            shutil.copymode(source, target)
        else:
            shutil.copy2(source, target)
        script_files += bool(scripts)
        guid_files += bool(fixes)
        guid_refs += fixes

    return dict(scriptBindings=len(script_refs), scriptFiles=script_files,
                scriptReferences=sum(script_refs.values()), unresolvedScripts=dict(unresolved),
                guidFiles=guid_files, guidReferences=guid_refs)


def _join_references(incoming, assets):
    """An assembly that two batches declare needs the references of both."""
    for name, path in incoming.items():
        if path.suffix != ".asmdef" or not (assets / name).is_file():
            continue
        kept, other = load(read(assets / name)), load(read(path))
        joined = sorted(set(kept.get("references", ())) | set(other.get("references", ())))
        if joined != kept.get("references", []):
            write_json(assets / name, dict(kept, references=joined))


def merge(manifest_path, expected, output, package_scripts, repair=None):
    """`repair(candidate, bundle directories, baseline)` returns (receipt, summary) and runs once every batch is in place."""
    path, spec = manifest(manifest_path, expected)
    validate(spec, MERGE)
    project = local_path(path.parent, spec["project"])
    projects = {root: _inventory(project / root) for root in PROJECT_ROOTS}
    target = projects["Assets"]
    target_guids = _guids(target)
    packages = _ugui_scripts(project, package_scripts(project))
    plugins = _plugin_types(target, target_guids)
    batches, seen = [], set()
    for row in rows(spec, "batches"):
        batch = local_path(path.parent, row["project"])
        if batch == project or batch.is_relative_to(project) or project.is_relative_to(batch) or batch in seen:
            fail("CONVERSION_PROJECT_OVERLAP", batch, "Batch projects must be distinct from the baseline")
        if "receipt" in row:
            pinned_file(path.parent, row["receipt"])
        seen.add(batch)
        batches.append(batch)

    directories = [local_path(path.parent, folder) for folder in spec.get("bundles", ())]
    out = new_output(output, [path, project, *batches, *directories])
    candidate = out / ".UnityProject.incomplete"
    for root, files in projects.items():
        (candidate / root).mkdir(parents=True)
        for relative, source in files.items():
            destination = candidate / root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            if relative.endswith(".meta") and source.with_suffix("").is_dir():
                destination.with_suffix("").mkdir(parents=True, exist_ok=True)

    records = []
    for index, batch in enumerate(batches, 1):
        incoming = _inventory(batch / "Assets")
        source_guids = _guids(incoming)
        selected, shaders, remaps, diagnostics = _selection(incoming, source_guids, target, target_guids, spec.get("generatedScripts", False))
        bindings = _scripts(incoming, source_guids, batch, target_guids, packages, plugins)
        new_guids = {key: source_guids[key] for key in selected if key in source_guids}
        known = set(target_guids.values()) | set(new_guids.values()) | {guid.encode() for guid in packages.values()}
        result = _copy_assets(incoming, selected, candidate / "Assets", known, bindings, remaps)
        if spec.get("generatedScripts"):
            _join_references(incoming, candidate / "Assets")
        target.update({name: candidate / "Assets" / name for name in selected})
        target_guids.update(new_guids)
        batch_report = out / f"batch-{index:02d}.json"
        record = dict(project=str(batch), copied=len(selected), skippedShaders=len(shaders),
                      guidConflicts=len(remaps), **result)
        write_json(batch_report, dict(record, schemaVersion=1, copiedPaths=selected, shaderPaths=sorted(shaders),
                                     guidRemaps={k.decode(): v.decode() for k, v in remaps.items()},
                                     diagnostics=diagnostics))
        records.append(dict(record, report=identity(batch_report)))
    repairs = dict(repairs=dict(status="not_run", reason="The request lists no bundles"))
    if directories and repair:
        receipt, summary = repair(candidate, directories, project)
        write_json(out / "repairs.json", receipt)
        repairs = dict(repairs=dict(summary, report=identity(out / "repairs.json")))
    status = "partial" if any(row["unresolvedScripts"] for row in records) else "merged"
    candidate = candidate.rename(out / "UnityProject")
    report = out / "manifest.json"
    totals = {field: sum(row[field] for row in records) for field in
              ("copied", "skippedShaders", "scriptBindings", "scriptFiles", "scriptReferences",
               "guidConflicts", "guidFiles", "guidReferences")}
    write_json(report, dict(schemaVersion=1, kind="unity-conversion-merge", status=status, inputSha256=expected,
                            baseline=str(project), project=str(candidate), batches=records, totals=totals, **repairs, native="not_run"))
    return dict(status=status, project=str(candidate), report=str(report), manifestSha256=identity(report)["sha256"],
                batches=len(records), counts=totals, **repairs, native="not_run")
