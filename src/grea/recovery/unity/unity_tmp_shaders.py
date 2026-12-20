"""Replace recovered TextMesh Pro Shaders with the ones of the TextMesh Pro version the project uses.

TextMesh Pro 4 (com.unity.ugui 2.x, Unity 6) moved the SDF scale of a glyph from the y of the second UV set to the w of
the first. A Shader recovered from an older player still reads the old place, gets a scale near zero and draws text
that cannot be seen, without an error. The package ships Shaders of the same names and properties inside `TMP Essential
Resources.unitypackage`, so the file content is replaced and the `.meta`, and with it every Material, is kept."""
import json
import re
import tarfile
from pathlib import Path

NAME = re.compile(r'^\s*Shader\s+"([^"]+)"', re.M)
INCLUDE = re.compile(r'^\s*#include\s+"([^"/]+)"', re.M)
PACKAGE = "com.unity.ugui"
RESOURCES = "Package Resources/TMP Essential Resources.unitypackage"
MAXIMUM = 64 * 1024 * 1024


def find_package(project):
    """The resolved ugui 2.x package of the project, or None."""
    found = [*project.glob(f"Library/PackageCache/{PACKAGE}@*"), *project.glob(f"Packages/{PACKAGE}")]
    for path in sorted(found):
        manifest = path / "package.json"
        if manifest.is_file() and int(json.loads(manifest.read_text())["version"].split(".")[0]) >= 2 and (path / RESOURCES).is_file():
            return path
    return None


def read_resources(archive, names=()):
    """({file name: (content, meta)}) of the Shaders and includes in a unitypackage, and of the files in ``names``."""
    entries = {}
    with tarfile.open(archive) as tar:
        for member in tar:
            parts = member.name.removeprefix("./").split("/")
            if member.isfile() and len(parts) == 2 and member.size <= MAXIMUM:
                entries.setdefault(parts[0], {})[parts[1]] = tar.extractfile(member).read()
    result = {}
    for entry in entries.values():
        name = Path(entry.get("pathname", b"").decode("utf-8").split("\n")[0]).name
        if (name.endswith((".shader", ".cginc", ".hlsl")) or name in names) and "asset" in entry:
            result[name] = entry["asset"], entry.get("asset.meta")
    return result


def included(text, resources, seen):
    """Adds the package includes that a Shader needs, directly or through another include."""
    for name in INCLUDE.findall(text):
        if name in resources and name not in seen:
            seen.add(name)
            included(resources[name][0].decode("utf-8-sig"), resources, seen)
    return seen


def replace(changes, package):
    resources = read_resources(package / RESOURCES)
    shaders = {NAME.search(content.decode("utf-8-sig"))[1]: content for name, (content, _) in resources.items()
               if name.endswith(".shader")}
    records, left, writes, seen = [], [], {}, 0
    for path in sorted((changes.project / "Assets").rglob("*.shader")):
        raw = path.read_bytes()
        name = NAME.search(raw.decode("utf-8-sig", "replace"))
        if not name or not name[1].startswith("TextMeshPro/"):
            continue
        seen += 1
        new = shaders.get(name[1])
        if new is None:
            left.append(dict(path=path.relative_to(changes.project).as_posix(), shader=name[1], reason="not-in-package"))
            continue
        needed = sorted(included(new.decode("utf-8-sig"), resources, set()))
        if raw != new:
            records.append(dict(changes.replace(path, raw, new), shader=name[1], includes=needed))
        for file in needed:
            target = path.with_name(file)
            if not target.exists():
                writes[target] = resources[file][0]
                if resources[file][1]:
                    writes[Path(str(target) + ".meta")] = resources[file][1]
    added = [changes.replace(path, None, content) for path, content in writes.items()]
    return dict(package=package.name, shaders=seen, counts=dict(replaced=len(records), includesAdded=len(added), unresolved=len(left)),
                records=records, added=added, unresolved=left)
