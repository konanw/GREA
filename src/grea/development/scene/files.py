"""The objects of a scene or Prefab as they stand in the project files, with nested Prefabs and models put in place.

Unity stores a nested Prefab as its GUID and a list of changed fields. The tree built here follows those links, so that a
renderer deep in a Prefab carries the name, the material and the on or off state it has in this scene."""
from pathlib import Path
import re

from grea.kernel import unity_model_ids as ids
from grea.kernel.unity_prefab_refs import HEADER, guid_index

from . import models

GAME_OBJECT, TRANSFORM, RECT, FILTER, RENDERER, SKINNED = 1, 4, 224, 33, 23, 137
LIGHT, LODS, PARTICLES, PARTICLE_RENDERER, LINE, TRAIL, SPRITE, TERRAIN = 108, 205, 198, 199, 120, 96, 212, 218
MESH, MATERIAL, BEHAVIOUR, INSTANCE, CAMERA = 43, 21, 114, 1001, 20
RENDERERS = {RENDERER, SKINNED, PARTICLE_RENDERER, LINE, TRAIL, SPRITE}
KEPT = {GAME_OBJECT, TRANSFORM, RECT, FILTER, LIGHT, LODS, PARTICLES, TERRAIN, BEHAVIOUR, CAMERA} | RENDERERS
MASK = (1 << 63) - 1
DEEPEST = 40    # nested Prefabs; more means that two contain each other
YAML = "%YAML"

LINK = r"\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}))?"
FIELD = {name: re.compile(rf"^  {name}: ?(.*)$", re.M) for name in
         ("m_Name", "m_IsActive", "m_Enabled", "m_CastShadows", "m_Type", "m_Lightmapping", "m_Intensity", "m_RenderPostProcessing", "m_IsGlobal", "weight")}
TO = {name: re.compile(rf"^  {name}: {LINK}", re.M) for name in
      ("m_GameObject", "m_Father", "m_Mesh", "m_CorrespondingSourceObject", "m_PrefabInstance", "m_SourcePrefab", "m_Script", "sharedProfile")}
PARENT = re.compile(rf"^    m_TransformParent: {LINK}", re.M)
SHADOWS = re.compile(r"^  m_Shadows:\n(?:    .*\n)*?    m_Type: (\d+)", re.M)
MOST = re.compile(r"^\s+maxNumParticles: (\d+)", re.M)
LIST = re.compile(r"^  (m_Materials|m_Bones):(?: \[\])?\n((?:  - .*\n)*)", re.M)
ENTRY = re.compile(LINK)
GONE = re.compile(r"^    m_Removed(?:Components|GameObjects):\n((?:    - .*\n(?:      .*\n)*)+)", re.M)
CHANGE = re.compile(r"^    - target: \{fileID: (-?\d+)[^}]*\}\s*\n      propertyPath: ([^\n]*)\n      value: ?([^\n]*)\n      objectReference: " + LINK, re.M)
LEVEL_SPLIT = re.compile(r"^  - ", re.M)
LEVEL_PART = re.compile(r"^\s+-? ?renderer: \{fileID: (-?\d+)", re.M)
LEVELS_AT = re.compile(r"^  m_LODs:\n((?:  .*\n)*)", re.M)
OLD_ID = re.compile(r"^  - first:\n      43: (-?\d+)\n    second: (.*)$|^    (43\d{5}): (.*)$", re.M)   # models imported before Unity 2019 list their IDs
SLOT = re.compile(r"m_Materials\.Array\.data\[(\d+)\]")


class Unreadable(ValueError):
    """Why a scene or Prefab cannot be looked at."""


def unquote(value):
    value = value.strip()
    if len(value) > 1 and value[0] == value[-1] == '"':
        try:
            return value[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        except UnicodeDecodeError:
            return value[1:-1]
    return value[1:-1].replace("''", "'") if len(value) > 1 and value[0] == value[-1] == "'" else value


def _field(name, body, instead=None):
    match = FIELD[name].search(body)
    return match[1].strip() if match else instead


def _link(name, body):
    """(ID, GUID) a field points to; the GUID is None for something in the same file."""
    match = TO[name].search(body)
    return (int(match[1]), match[2]) if match and match[1] != "0" else None


def _list(body, name):
    return next((ENTRY.findall(rows) for title, rows in LIST.findall(body) if title == name), [])


def _object(kind, body):
    """The few fields that matter of one object."""
    row = dict(kind=kind)
    if kind == GAME_OBJECT:
        return dict(row, name=unquote(_field("m_Name", body, "")), active=_field("m_IsActive", body, "1") != "0")
    owner = _link("m_GameObject", body)
    row["owner"] = owner and owner[0]
    if kind in (TRANSFORM, RECT):
        father = _link("m_Father", body)
        return dict(row, father=father and father[0])
    row["enabled"] = _field("m_Enabled", body, "1") != "0"
    if kind == FILTER or kind == SKINNED:
        row["mesh"] = _link("m_Mesh", body)
    if kind in RENDERERS:
        row.update(materials=[(int(ident), guid or None) for ident, guid in _list(body, "m_Materials")], casts=_field("m_CastShadows", body, "1") != "0")
    if kind == SKINNED:
        row["bones"] = len(_list(body, "m_Bones"))
    elif kind == LIGHT:
        shadows = SHADOWS.search(body)
        row.update(light=int(_field("m_Type", body, "0")), shadows=int(shadows[1]) if shadows else 0, baked=_field("m_Lightmapping", body) == "2",
                   intensity=float(_field("m_Intensity", body, "1")))
    elif kind == PARTICLES:
        most = MOST.search(body)
        row["most"] = int(most[1]) if most else 1000
    elif kind == LODS:
        levels = LEVELS_AT.search(body)
        row["levels"] = [[int(ident) for ident in LEVEL_PART.findall(part)] for part in LEVEL_SPLIT.split(levels[1])[1:]] if levels else []
    elif kind == BEHAVIOUR:
        script, profile = _link("m_Script", body), _link("sharedProfile", body)
        row.update(script=script and script[1], profile=profile and profile[1], post=_field("m_RenderPostProcessing", body), weight=_field("weight", body))
    return row


CHANGES = {"m_Name": ("name", unquote), "m_IsActive": ("active", lambda value: value != "0"), "m_Enabled": ("enabled", lambda value: value != "0"),
           "m_CastShadows": ("casts", lambda value: value != "0"), "m_Shadows.m_Type": ("shadows", int), "m_Lightmapping": ("baked", lambda value: value == "2"),
           "m_Intensity": ("intensity", float), "InitialModule.maxNumParticles": ("most", int), "m_RenderPostProcessing": ("post", str), "weight": ("weight", str)}


def _change(row, path, value, link):
    path = path.strip().strip("'")
    if slot := SLOT.fullmatch(path):
        if "materials" in row and int(slot[1]) < 256:
            row["materials"] = [*row["materials"], *[(0, None)] * (int(slot[1]) + 1 - len(row["materials"]))]
            row["materials"][int(slot[1])] = link or (0, None)
    elif path == "m_Materials.Array.size":
        if "materials" in row:
            row["materials"] = row["materials"][:int(value)]
    elif path == "m_Mesh":
        row["mesh"] = link
    elif path in CHANGES:
        name, read = CHANGES[path]
        if name in row:
            row[name] = read(value)


class Project:
    """Reads and remembers the Prefabs of one Unity project."""

    def __init__(self, root):
        self.root = Path(root)
        self.paths = guid_index(self.root)
        self.guids = {path: guid for guid, path in self.paths.items()}
        self.trees, self.counts, self.texts = {}, {}, {}
        self.problems = {}    # path: why it could not be read

    def path(self, guid):
        return self.paths.get(guid)

    def objects(self, path):
        """[(class, ID, stripped, body)] of a text asset."""
        text = (self.root / path).read_text(encoding="utf-8-sig", errors="replace")
        if not text.startswith(YAML):
            raise Unreadable("it is saved in binary form; choose Force Text in the Editor settings of the project")
        heads = list(HEADER.finditer(text))
        return [(int(head[1]), int(head[2]), bool(head[3]), text[head.end() + 1:heads[index + 1].start() if index + 1 < len(heads) else len(text)])
                for index, head in enumerate(heads)]

    # ---------- trees ----------

    def tree(self, path, depth=0):
        """{ID: object} of a scene, Prefab or model with everything nested in it."""
        if path not in self.trees:
            if depth > DEEPEST:
                raise Unreadable("Prefabs contain each other")
            self.trees[path] = self._model(path) if Path(path).suffix.lower() in models.MODELS | models.UNREAD else self._read(path, depth)
        return self.trees[path]

    def _read(self, path, depth):
        found, names, nested = {}, {}, []
        for kind, ident, stripped, body in self.objects(path):
            if stripped:
                source, instance = _link("m_CorrespondingSourceObject", body), _link("m_PrefabInstance", body)
                if source and instance:
                    names[ident] = (instance[0] ^ source[0]) & MASK
            elif kind == INSTANCE:
                nested.append((ident, body))
            elif kind in KEPT:
                found[ident] = _object(kind, body)
        for row in found.values():
            for key in ("owner", "father"):
                if row.get(key) in names:
                    row[key] = names[row[key]]
            if row["kind"] == LODS:
                row["levels"] = [[names.get(ident, ident) for ident in level] for level in row["levels"]]
        for instance, body in nested:
            self._place(path, found, names, instance, body, depth)
        return found

    def _place(self, path, found, names, instance, body, depth):
        """Copy the tree of a nested Prefab into ``found`` with the changes of this instance."""
        source = _link("m_SourcePrefab", body)
        name = source and self.path(source[1])
        if not name:
            self.problems.setdefault(path, "a Prefab it uses is not in the project")
            return
        try:
            inner = self.tree(name, depth + 1)
        except (Unreadable, models.Uncounted, OSError) as error:
            self.problems[name] = str(error)
            return
        new = lambda ident: (instance ^ ident) & MASK if ident is not None else None
        copies = {ident: dict(row) for ident, row in inner.items()}
        for target, field, value, ident, guid in CHANGE.findall(body):
            if (row := copies.get(int(target))) is not None:
                _change(row, field, value, (int(ident), guid or None) if ident != "0" else None)
        gone = {int(ident) for block in GONE.findall(body) for ident, _ in ENTRY.findall(block)}
        parent = PARENT.search(body)
        parent = names.get(int(parent[1]), int(parent[1])) if parent and parent[1] != "0" else None
        for ident, row in copies.items():
            if ident in gone:
                continue
            row["owner"] = new(row.get("owner"))
            if "father" in row:
                row["father"] = parent if row["father"] is None else new(row["father"])
            if row["kind"] == LODS:
                row["levels"] = [[new(part) for part in level] for level in row["levels"]]
            if row.get("mesh") and row["mesh"][1] is None:
                row["mesh"] = (row["mesh"][0], source[1])   # a mesh kept inside the nested Prefab
            if "materials" in row:
                row["materials"] = [(one, guid or source[1]) if one else (0, None) for one, guid in row["materials"]]
            found[new(ident)] = row

    def _model(self, path):
        """The tree Unity makes of a model file."""
        guid = self.guids.get(path)
        found, levels, stem = {}, {}, Path(path).stem
        root, top = ids.object_id(), ids.component_id("Transform")
        found[root], found[top] = dict(kind=GAME_OBJECT, name=stem, active=True), dict(kind=TRANSFORM, owner=root, father=None)
        for row in self.model(path):
            names = row["path"][1:] if row["alone"] else row["path"]
            owner = ids.object_id(names)
            for depth in range(1, len(names) + 1):
                part = names[:depth]
                if ids.object_id(part) not in found:
                    found[ids.object_id(part)] = dict(kind=GAME_OBJECT, name=part[-1], active=True)
                    found[ids.component_id("Transform", part)] = dict(kind=TRANSFORM, owner=ids.object_id(part), father=ids.component_id("Transform", part[:-1]))
            kind, mesh = "SkinnedMeshRenderer" if row["bones"] else "MeshRenderer", (ids.mesh_id(row["name"]), guid)
            found[ids.component_id(kind, names)] = dict(kind=SKINNED if row["bones"] else RENDERER, owner=owner, enabled=True, casts=True, mesh=mesh, bones=row["bones"],
                                                        materials=[(f"{path}:{name}", guid) for name in row["materials"]])
            if not row["bones"]:
                found[ids.component_id("MeshFilter", names)] = dict(kind=FILTER, owner=owner, enabled=True, mesh=mesh)
            if row["level"] is not None:
                levels.setdefault(row["level"], []).append(ids.component_id(kind, names))
        if len(levels) > 1:
            found[ids.component_id("LODGroup")] = dict(kind=LODS, owner=root, enabled=True, levels=[levels[level] for level in sorted(levels)])
        return found

    # ---------- meshes ----------

    def model(self, path):
        if path not in self.counts:
            self.counts[path] = models.read(self.root / path)
        return self.counts[path]

    def _old_name(self, path, ident):
        text = (self.root / f"{path}.meta").read_text(encoding="utf-8", errors="replace")
        return next((unquote(name or older) for number, name, old, older in OLD_ID.findall(text) if int(number or old) == ident), None)

    def mesh(self, link, home):
        """(triangles of each part, has simpler versions of itself) of the mesh a filter points to; for a model file the sum instead
        of the parts. ``home`` is the file that holds the filter."""
        ident, guid = link
        if ident in models.BUILT_IN and guid and guid.startswith("0000000000000000"):
            return [models.BUILT_IN[ident][1]], False
        path = self.path(guid) if guid else home
        if path is None:
            raise models.Uncounted("the mesh is not in the project")
        key = (path, ident)
        if key not in self.counts:
            suffix = Path(path).suffix.lower()
            if suffix in models.MODELS | models.UNREAD:
                rows, old = self.model(path), self._old_name(path, ident)
                fitting = [row for row in rows if ids.mesh_id(row["name"]) == ident or row["name"] == old] or (rows if len(rows) == 1 else [])
                if not fitting:
                    raise models.Uncounted("the model has several meshes, and this one cannot be told from its number")
                self.counts[key] = fitting[0]["triangles"], False
            else:
                body = next((body for kind, number, _, body in self.objects(path) if kind == MESH and number == ident), None)
                if body is None:
                    raise models.Uncounted("the file does not hold this mesh")
                self.counts[key] = models.mesh_asset(body)
        return self.counts[key]
