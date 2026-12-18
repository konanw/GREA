"""Reconnect references that a conversion left on the missing-asset placeholder.

A bundle converted without the bundles it depends on loses every reference to them: the exporter writes one fixed
placeholder GUID, and the field reads as empty without an error. The source bundle still names the target by archive
file and path ID, and the target's own bundle gives its type and name. When the project already holds exactly one
asset with that type and name, the field can point to it. An imported texture has no serialized name, so it is
matched by the path its bundle records: the project file must end with that path below its Resources folder.

A field is rewritten only when every source component on a GameObject of that name agrees on the target. Everything
else is reported. Fields nested below a top-level field or list are reported, not followed."""
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from grea.recovery.unity.unity_bundle_provider import bundle_reader
from grea.recovery.unity.unity_clip_paths import DOCUMENT, GUID, scalar
from grea.recovery.unity.unity_repair_files import map_bundles
from grea.recovery.unity.unity_source_formats import load as load_unity_source

PLACEHOLDER = "0000000deadbeef15deadf00d0000000"
REFERENCE = re.compile(r"\{fileID: -?\d+, guid: " + PLACEHOLDER + r", type: \d+\}")
USERS = (".prefab", ".asset", ".unity", ".mat", ".controller", ".overrideController", ".playable")
CLASSES = {"Sprite": "213", "Material": "21", "AnimationClip": "74", "Mesh": "43", "AnimatorController": "91",
           "MonoBehaviour": "114"}
TEXTURES = (".png", ".jpg", ".jpeg", ".tga", ".psd", ".exr", ".hdr", ".bmp")


def resource_path(path):
    """The path below the last Resources folder, lower case; None outside one."""
    parts = str(path).replace("\\", "/").lower().split("/")
    return "/".join(parts[len(parts) - parts[::-1].index("resources"):]) if "resources" in parts else None


def missing_fields(text):
    """[(match, GameObject name, field, list index or None)]; field is None for a nested reference."""
    heads = list(DOCUMENT.finditer(text))
    bodies = [(h, h.end(), heads[i + 1].start() if i + 1 < len(heads) else len(text)) for i, h in enumerate(heads)]
    names = {}
    for head, start, end in bodies:
        if head[1] == "1" and (name := re.search(r"^  m_Name: ?(.*)$", text[start:end], re.M)):
            names[head[2]] = scalar(name[1])
    rows = []
    for head, start, end in bodies:
        body = text[start:end]
        found = list(REFERENCE.finditer(body))
        if not found:
            continue
        owner = re.search(r"^  m_GameObject: \{fileID: (-?\d+)\}$", body, re.M)
        name = names.get(owner[1]) if owner else None
        for match in found:
            line = body.rfind("\n", 0, match.start()) + 1
            prefix, field, index = body[line:match.start()], None, None
            if single := re.fullmatch(r"  (\w+): ", prefix):
                field = single[1]
            elif prefix == "  - ":
                before = body[:line].split("\n")[:-1]
                index = 0
                while before and before[-1].startswith("  - "):
                    before.pop()
                    index += 1
                if before and (header := re.fullmatch(r"  (\w+):", before[-1])):
                    field = header[1]
            rows.append((start + match.start(), start + match.end(), name, field, index if field else None))
    return rows


def container(env):
    """[(path, archive file, path ID)] of the assets a bundle names. `env.container` would search the bundle folder for
    every external file and take minutes over a large one."""
    return [(name, obj.assets_file.name, entry["asset"]["m_PathID"])
            for obj in env.objects if obj.type.name == "AssetBundle"
            for name, entry in obj.read_typetree()["m_Container"] if entry["asset"]["m_FileID"] == 0]


def index_bundle(path):
    """(archive file names, container paths) of one bundle."""
    import UnityPy
    env = load_unity_source(Path(path).read_bytes())
    return sorted({o.assets_file.name for o in env.objects}), sorted({name for name, *_ in container(env)})


def external_references(path):
    """{(GameObject name, field): {list index or None: {(archive file, path ID)}}} for references out of the bundle."""
    import UnityPy
    objects = list(load_unity_source(Path(path).read_bytes()).objects)
    names = {(o.assets_file.name, o.path_id): o.read_typetree()["m_Name"] for o in objects if o.type.name == "GameObject"}
    result = defaultdict(lambda: defaultdict(set))
    for obj in objects:
        if obj.type.name in ("GameObject", "AssetBundle", "MonoScript") or not obj.serialized_type.node:
            continue
        tree, home = obj.read_typetree(), obj.assets_file
        owner = tree.get("m_GameObject")
        name = names.get((home.name, owner["m_PathID"])) if isinstance(owner, dict) else None
        for field, value in tree.items():
            entries = enumerate(value) if isinstance(value, list) else [(None, value)]
            for index, entry in entries:
                if isinstance(entry, dict) and entry.keys() == {"m_FileID", "m_PathID"} and entry["m_FileID"] > 0:
                    archive = home.externals[entry["m_FileID"] - 1].name
                    result[name, field][index].add((archive, entry["m_PathID"]))
    return {key: dict(values) for key, values in result.items()}


def named_objects(path, wanted):
    """{(archive file, path ID): (type, name)} for the wanted objects of one bundle; a texture's name is its path."""
    import UnityPy
    env = load_unity_source(Path(path).read_bytes())
    located = {(archive, key): resource_path(name) for name, archive, key in container(env)}
    result = {}
    for obj in env.objects:
        key = obj.assets_file.name, obj.path_id
        if key in wanted:
            name = located.get(key) if obj.type.name == "Texture2D" else None
            result[key] = obj.type.name, name or obj.read_typetree().get("m_Name", "")
    return result


def project_assets(project, wanted):
    """{(type, name): [(fileID, GUID, path)]} for native assets and imported textures of the wanted names."""
    result = defaultdict(list)
    codes = {code: kind for kind, code in CLASSES.items()}
    for folder, dirs, names in os.walk(project / "Assets"):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix.lower() in TEXTURES:
                key, file_id = ("Texture2D", resource_path(path)), "2800000"
            elif path.suffix not in (".asset", ".mat", ".anim", ".mesh", ".controller"):
                continue
            else:
                with path.open("rb") as stream:
                    head = stream.read(4096).decode("utf-8", "replace")
                first, label = DOCUMENT.search(head), re.search(r"^  m_Name: ?([^\r\n]*)\r?\n", head, re.M)
                kind = codes.get(first[1]) if first and label else None
                key, file_id = ((kind, scalar(label[1])), first[2]) if kind else (None, None)
            meta = Path(str(path) + ".meta")
            if key in wanted and meta.is_file() and (guid := GUID.search(meta.read_text(errors="replace"))):
                result[key].append((file_id, guid[1], path.relative_to(project).as_posix()))
    return result


def plan(rows, sources, targets, assets):
    """[(start, end, new text or None, record)]; sources = external_references of every bundle that holds the asset."""
    result = []
    for start, end, name, field, index in rows:
        record = dict(gameObject=name, field=field, index=index)
        found = {targets.get(t, t) for source in sources for t in source.get((name, field), {}).get(index, ())}
        reason = reference = None
        if field is None:
            reason = "nested-field"
        elif not sources:
            reason = "no-source-bundle"
        elif len(found) != 1:
            reason = "ambiguous-source" if found else "absent-in-source"
        else:
            target = found.pop()
            record["target"] = "/".join(map(str, target))
            choices = assets.get(target, [])
            if len(choices) == 1:
                file_id, guid, record["asset"] = choices[0]
                reference = f"{{fileID: {file_id}, guid: {guid}, type: {3 if target[0] == 'Texture2D' else 2}}}"
            elif isinstance(target[1], int):
                reason = "target-bundle-absent"
            else:
                reason = "several-project-assets" if choices else "no-project-asset"
        if reason:
            record["unresolved"] = reason
        result.append((start, end, reference, record))
    return result


def source_names(name, renames):
    """The file names an asset may have in the source; renames = [(project suffix, source suffix)] of the stem."""
    stem, suffix = os.path.splitext(name)
    return [name.lower(), *((stem[:-len(new)] + old + suffix).lower() for new, old in renames if stem.endswith(new))]


def placeholder_users(project):
    """{path: raw bytes} of every asset that holds a placeholder reference."""
    rows = ((p, p.read_bytes()) for p in sorted((project / "Assets").rglob("*")) if p.suffix in USERS and p.is_file())
    return {path: raw for path, raw in rows if PLACEHOLDER.encode() in raw}


def rebind(changes, bundles, jobs, renames=(), python=None):
    texts = {path: raw.decode("utf-8") for path, raw in placeholder_users(changes.project).items()}
    rows = {path: missing_fields(text) for path, text in texts.items()}
    archives, containers, failed, count = defaultdict(list), defaultdict(list), [], 0
    for path, found, error in map_bundles(index_bundle, bundles, jobs, python) if texts else ():
        count += 1
        if error:
            failed.append(dict(bundle=path.name, error=error))
            continue
        for name in found[0]:
            archives[name].append(path)
        for name in found[1]:
            containers[Path(name).name.lower()].append(path)
    cache, targets = {}, {}
    with bundle_reader(python) as call:
        def references(path):
            if path not in cache:
                cache[path] = call(external_references, path)
            return cache[path]

        sources = {p: [references(b) for name in source_names(p.name, renames) for b in containers.get(name, ())] for p in texts}
        wanted = {t for p in texts for s in sources[p] for _, _, name, field, index in rows[p]
                  for t in s.get((name, field), {}).get(index, ())}
        for archive in sorted({archive for archive, _ in wanted}):
            for path in archives.get(archive, ())[:1]:
                targets.update(call(named_objects, path, wanted))
    assets = project_assets(changes.project, set(targets.values()))
    records, counts = [], Counter()
    for path in sorted(texts):
        text, planned = texts[path], plan(rows[path], sources[path], targets, assets)
        new = text
        for start, end, reference, _ in reversed(planned):
            if reference:
                new = new[:start] + reference + new[end:]
        counts.update(record.get("unresolved", "rebound") for *_, record in planned)
        counts["files"] += 1
        record = dict(path=path.relative_to(changes.project).as_posix())
        if new != text:
            counts["filesRebound"] += 1
            record = changes.replace(path, text.encode(), new.encode())
        records.append(dict(record, references=[row for *_, row in planned]))
    return dict(bundles=count, counts=dict(sorted(counts.items())), unreadableBundles=failed, records=records)
