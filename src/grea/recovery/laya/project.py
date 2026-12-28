"""Write LayaAir 3D content as a Unity project and let the Unity Editor build the native assets from it."""

import json
import os
import struct
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path, PurePosixPath

from grea.kernel.errors import DevelopmentError, fail
from grea.kernel.io import load, read, write_json
from grea.kernel.unity_version import PROJECT_VERSION_TEXT, URP_VERSION

from ..fairygui.pictures import PictureProblem, open_picture
from ..fairygui.project import _run, identity
from ..layout.standard import ROOTS, UNITY_TYPES
from . import clips, materials, meshes, scenes
from .files import Source, content, required  # noqa: F401

HERE = Path(__file__).parent / "unity"
CONTENT, CONVERSION = ROOTS["unity"]["content"], ROOTS["unity"]["conversion"]
SCRIPTS = ROOTS["unity"]["scripts"] + "/Presentation/Common/World"
NOTES = {
    "newer-format": "这是 LayaAir 3.x 的文件，这个命令只转换 2.x。", "baked-animation": "骨骼动画烘焙在贴图里，只保留了网格和骨骼。", "material-simplified": "物理材质只保留了颜色和主贴图。",
    "missing-file": "引用的文件不在来源里。", "damaged-file": "文件读不出来，没有转换。", "material-type": "游戏自己的材质类型没有给出对应的着色器，按参数名用了普通的贴图或受光材质。可以用 --materials 指定。",
    "picture": "贴图打不开，没有转换。", "animated-property": "动画改变的属性在目标上找不到，这条曲线没有转换。", "component": "游戏自己的组件没有转换。",
    "node-type": "这种节点只保留了位置。", "bone-missing": "蒙皮引用的骨骼不在这个文件里。", "particle-shape": "粒子发射形状没有对应，用了球形。",
    "particle-start": "粒子的初始值随时间变化，只保留了最大值。", "collider-shape": "碰撞体形状没有对应。", "children-of-turned-node": "相机或灯光下面还有子节点，它们的朝向需要检查。",
}


def rules_from(path):
    """The built-in material types and those of a mapping file: (rules, shader files)."""
    rules, shaders = dict(materials.BUILTIN), {row["shader"]: HERE / "Shaders" / row["shader"] for row in materials.BUILTIN.values()}
    if path:
        try:
            given = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            fail("LAYA_MATERIALS", str(path), f"Not a readable mapping file: {error}", "blocked")
        for kind, rule in given.items():
            if not isinstance(rule, dict) or not rule.get("name"):
                fail("LAYA_MATERIALS", kind, "Expected a shader name", "blocked")
            rules[kind] = rule
            for name in [rule.get("shader"), *rule.get("includes", [])]:
                if name:
                    shaders[name] = Path(path).parent / name
        missing = [name for name, file in shaders.items() if not file.is_file()]
        if missing:
            fail("LAYA_MATERIALS", ", ".join(missing), "The shader file does not exist", "blocked")
    return rules, shaders


def _texture_job(job):
    """Turn one picture into a PNG with its import settings. Returns the problem, or None."""
    source, target, meta, settings = job
    try:
        picture = open_picture(Path(source).read_bytes())
    except (PictureProblem, ValueError) as error:
        return str(error) or type(error).__name__
    opaque = picture.getextrema()[3][0] == 255
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    (picture.convert("RGB") if opaque else picture).save(target)
    _text(Path(target + ".meta"), texture_meta(meta, picture.size, settings, not opaque))
    return None


def _mesh_job(job):
    source, target, name = job
    try:
        data = meshes.packed(meshes.read(content(Path(source).read_bytes(), name), name))
    except (DevelopmentError, KeyError, IndexError, ValueError, struct.error) as error:
        return str(error) or type(error).__name__
    Path(target).write_bytes(data)
    return None


def _each(work, jobs):
    """The results in order; many jobs share the processors."""
    if len(jobs) < 64:
        return [work(job) for job in jobs]
    with ProcessPoolExecutor(max(1, min(8, (os.cpu_count() or 2) - 2))) as pool:
        return list(pool.map(work, jobs, chunksize=16))


def texture_meta(guid, size, settings, alpha):
    """Import settings of a world texture, so that Unity imports it once and a new conversion keeps its identity."""
    limit = next((value for value in (2048, 4096, 8192) if max(size) <= value), 16384)
    wrap = [int(settings.get(key, 0) != 0) for key in ("wrapModeU", "wrapModeV")]
    return (f"fileFormatVersion: 2\nguid: {guid}\nTextureImporter:\n  serializedVersion: 13\n  mipmaps:\n    mipMapMode: 0\n    enableMipMap: 1\n    sRGBTexture: 1\n"
            f"  isReadable: 0\n  maxTextureSize: {limit}\n  textureSettings:\n    serializedVersion: 2\n    filterMode: {min(2, max(0, settings.get('filterMode', 1)))}\n"
            f"    aniso: {min(16, max(0, settings.get('anisoLevel', 1)))}\n    mipBias: 0\n    wrapU: {wrap[0]}\n    wrapV: {wrap[1]}\n    wrapW: {wrap[0]}\n  nPOTScale: 0\n"
            f"  alphaUsage: 1\n  alphaIsTransparency: {int(alpha)}\n  textureType: 0\n  textureShape: 1\n")


class Builder:
    def __init__(self, source, out, rules):
        self.source, self.out, self.rules = source, out, rules
        self.gaps, self.taken, self.paths = [], {}, {}
        self.plan = dict(textures=[], materials=[], meshes=[], clips=[], controllers=[], prefabs=[], scenes=[])
        self.trees, self.kinds, self.clips = {}, {}, {}
        self.known, self.pictures, self.models = set(), [], []

    def gap(self, code, asset, detail=""):
        if (code, asset, detail) not in self.known:
            self.known.add((code, asset, detail))
            self.gaps.append(dict(code=code, asset=asset, detail=detail))

    def target(self, name, kind, suffix, folder=""):
        """A free asset path for a source file."""
        parts = [part for part in PurePosixPath(name).parts if part not in (".", "..")]
        inner = "/".join(parts[1:] if parts[0].lower() == "assets" else parts)
        path = f"{CONTENT}/{UNITY_TYPES[kind]}/{folder}{str(PurePosixPath(inner).with_suffix(''))}"
        number, free = 2, path + suffix
        while self.taken.setdefault(free.lower(), name) != name:
            free, number = f"{path}_{number}{suffix}", number + 1
        return free

    def blob(self, kind, data):
        path = f"{CONVERSION}/Blobs/{kind}-{len(self.plan[kind])}.bytes"
        file = self.out / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return path

    # Each of these returns the asset path in the project, or "" when the source has no usable file.

    def _once(self, kind, name, make):
        if not name:
            return ""
        key = (kind, name)
        if key not in self.paths:
            self.paths[key] = ""
            file = self.source.find(name)
            if file is None:
                if not name.startswith("Resources/"):
                    self.gap("missing-file", name)
            else:
                self.paths[key] = make(name, file) or ""
        return self.paths[key]

    def texture(self, name, settings):
        def make(name, file):
            path = self.target(name, "texture", ".png", "World/")
            self.pictures.append((name, path, (str(file), str(self.out / path), identity("world/" + path), settings)))
            return path

        return self._once("texture", name, make)

    def material(self, name):
        def make(name, file):
            try:
                props = self.source.document(name)["props"]
            except (ValueError, KeyError) as error:
                self.gap("damaged-file", name, str(error))
                return ""
            self.kinds[name] = props.get("type")
            row, gaps = materials.convert(props, self.rules)
            for code, detail in gaps:
                self.gap(code, name, str(detail))
            path = self.target(name, "material", ".mat", "World/")
            pictures = [dict(name=key, path=self.texture(self.source.resolve(name, value["path"]), value.get("propertyParams", {}))) for key, value in row["textures"].items()]
            self.plan["materials"].append(dict(path=path, shader=row["shader"], queue=row["queue"], textures=[picture for picture in pictures if picture["path"]],
                                               vectors=[dict(name=key, value=value) for key, value in row["vectors"].items()], numbers=[dict(name=key, value=value) for key, value in row["numbers"].items()]))
            return path

        return self._once("material", name, make)

    def mesh(self, name):
        def make(name, file):
            path = self.target(name, "model", ".asset", "World/")
            blob = f"{CONVERSION}/Blobs/meshes-{len(self.models)}.bytes"
            self.models.append((name, path, blob, (str(file), str(self.out / blob), name)))
            return path

        return self._once("mesh", name, make)

    def clip(self, name):
        if name and name not in self.clips and self.source.find(name):
            try:
                self.clips[name] = dict(value=clips.read(self.source.read(name), name), names={})
            except DevelopmentError as error:
                self.gap("damaged-file", name, str(error))
                return ""
            self.paths["clip", name] = self.target(name, "animation", ".anim", "World/")
        elif name and name not in self.clips:
            self.gap("missing-file", name)
        return self.paths.get(("clip", name), "")

    def tree(self, name):
        try:
            tree = scenes.Tree(self.source.document(name), PurePosixPath(name).stem)
        except (ValueError, KeyError) as error:
            self.gap("damaged-file", name, str(error))
            return None
        for code, detail in tree.gaps:
            self.gap(code, name, detail)
        def found(reference):
            return self.source.resolve(name, reference)

        for row in tree.rows:
            for value in row.get("mesh", []) + row.get("skin", []):
                value["mesh"], value["materials"] = self.mesh(found(value["mesh"])), self._materials(row, [found(material) for material in value["materials"]])
            for particle in row.get("particle", []):
                shown = particle["renderer"][0]
                row["kinds"] = [found(shown["material"])]
                shown["material"], shown["mesh"] = self.material(found(shown["material"])), self.mesh(found(shown["mesh"]))
            for trail in row.get("trail", []):
                trail["materials"] = self._materials(row, [found(material) for material in trail["materials"]])
            for shape in row.get("colliders", []):
                shape["mesh"] = self.mesh(found(shape.get("mesh")))
        for index, row in enumerate(tree.rows):  # animations look for the materials of nodes below them
            for animator in row.get("animator", []):
                self._animator(tree, index, name, animator)
        for row in tree.rows:
            row.pop("kinds", None)
        return tree

    def _materials(self, row, names):
        row["kinds"] = names
        return [self.material(name) for name in names]

    def _animator(self, tree, index, name, animator):
        states = [state for layer in animator["layers"] for state in layer["states"]]
        for state in states:
            state["clip"] = self.source.resolve(name, state["clip"])
        used = [state["clip"] for state in states if state["clip"]]
        for state in states:
            state["clip"] = self.clip(state["clip"])
        for clip in used:
            if clip in self.clips:
                self._bind(tree, index, clip)
        stem = f"{PurePosixPath(name).with_suffix('')}/{tree.rows[index]['name']}.lh"
        path = self.target(stem + f"#{index}", "animation", ".controller", "World/Controllers/")
        self.plan["controllers"].append(dict(path=path, layers=animator.pop("layers")))
        animator["controller"] = path

    def _bind(self, tree, index, clip):
        """Animated material properties use the names of the original shader; find them on the material of this node."""
        for number, track in enumerate(self.clips[clip]["value"]["tracks"]):
            if len(track["properties"]) < 2 or track["properties"][0] not in ("material", "sharedMaterial"):
                continue
            place = tree.child(index, track["path"])
            kind = next((self.kinds.get(name) for name in (tree.rows[place].get("kinds") or [] if place is not None else []) if name in self.kinds), None)
            rule = self.rules.get(kind)
            if rule:
                wanted = track["properties"][1]
                known = {**rule.get("animated", {}), **{value: value for value in rule.get("properties", {}).values() if value}}
                found = known.get(wanted) or next((value for key, value in known.items() if key.lower() == wanted.lower()), None)
                self.clips[clip]["names"].setdefault(number, found or "_" + wanted.lstrip("_"))

    def write_files(self):
        """Pictures and meshes, which take the time. Returns nothing; what cannot be read becomes a gap and is not referred to."""
        (self.out / CONVERSION / "Blobs").mkdir(parents=True, exist_ok=True)
        lost = set()
        for (name, path, _), problem in zip(self.pictures, _each(_texture_job, [row[-1] for row in self.pictures])):
            if problem:
                self.gap("picture", name, problem)
                lost.add(path)
            else:
                self.plan["textures"].append(dict(path=path))
        for (name, path, blob, _), problem in zip(self.models, _each(_mesh_job, [row[-1] for row in self.models])):
            if problem:
                self.gap("damaged-file", name, problem)
                lost.add(path)
            else:
                self.plan["meshes"].append(dict(path=path, file=blob))
        if lost:
            self.paths = {key: "" if path in lost else path for key, path in self.paths.items()}
            for row in self.plan["materials"]:
                row["textures"] = [picture for picture in row["textures"] if picture["path"] not in lost]
            for tree in self.plan["prefabs"] + self.plan["scenes"]:
                tree["lightmaps"] = ["" if path in lost else path for path in tree.get("lightmaps", [])]
                for node in tree["nodes"]:
                    for part in node.get("mesh", []) + node.get("skin", []) + [row["renderer"][0] for row in node.get("particle", [])] + node.get("colliders", []):
                        part["mesh"] = "" if part["mesh"] in lost else part["mesh"]

    def write_clips(self):
        for name, clip in self.clips.items():
            data, skipped = curves(clip["value"], clip["names"])
            for detail in skipped:
                self.gap("animated-property", name, detail)
            value = clip["value"]
            self.plan["clips"].append(dict(path=self.paths["clip", name], file=self.blob("clips", data), length=value["duration"], loop=value["loop"], rate=max(1, value["rate"]),
                                           events=[dict(time=event["time"], name=event["name"], text=next((part for part in event["values"] if isinstance(part, str)), ""),
                                                        number=next((float(part) for part in event["values"] if isinstance(part, (int, float)) and not isinstance(part, bool)), 0)) for event in value["events"]]))


TRANSFORM = {"localPosition": ("m_LocalPosition", "xyz", (-1, 1, 1)), "localRotation": ("m_LocalRotation", "xyzw", (-1, 1, 1, -1)), "localScale": ("m_LocalScale", "xyz", (1, 1, 1)),
             "localRotationEuler": ("localEulerAnglesRaw", "xyz", (1, -1, -1))}
TRANSFORM_KIND, OBJECT_KIND, RENDERER_KIND, MATERIAL_KIND = range(4)
RENDERERS = {"meshRenderer": 0, "skinnedMeshRenderer": 1, "particleRenderer": 2, "trailRenderer": 3, "": 0}


def curves(clip, names):
    """(bytes for the importer, properties that were left out): one curve per number, in Unity's space."""
    out, count, skipped = bytearray(), 0, []

    def text(value):
        raw = value.encode()
        return struct.pack("<H", len(raw)) + raw

    def curve(track, kind, what, name, part, sign):
        nonlocal count
        weights = track.get("weights")
        out.extend(text(track["path"]) + struct.pack("<BB", kind, what) + text(name) + struct.pack("<BI", bool(weights), len(track["keys"])))
        for index, (time, entering, leaving, value) in enumerate(track["keys"]):
            out.extend(struct.pack("<4f", time, value[part] * sign, entering[part] * sign, leaving[part] * sign))
            if weights:
                mode, before, after = weights[index]
                out.extend(struct.pack("<Bff", mode[part], before[part], after[part]))
        count += 1

    for number, track in enumerate(clip["tracks"]):
        owner, properties = track["owner"], track["properties"]
        if owner == "transform" and properties and properties[0] in TRANSFORM:
            name, parts, signs = TRANSFORM[properties[0]]
            for part, (letter, sign) in enumerate(zip(parts, signs)):
                curve(track, TRANSFORM_KIND, 0, f"{name}.{letter}", part, sign)
        elif properties == ["active"]:
            curve(track, OBJECT_KIND, 0, "m_IsActive", 0, 1)
        elif properties and properties[-1] in ("enable", "enabled") and owner in RENDERERS:
            curve(track, RENDERER_KIND, RENDERERS[owner], "m_Enabled", 0, 1)
        elif number in names and owner in RENDERERS:
            suffix = "." + properties[2] if len(properties) > 2 else ""
            curve(track, MATERIAL_KIND, RENDERERS[owner], names[number] + suffix, 0, 1)
        else:
            skipped.append(".".join([owner, *properties]))
    return struct.pack("<I", count) + bytes(out), sorted(set(skipped))


def write(source, out, wanted=None, mapping=None):
    """Write the project; the native assets are built by ``build``. Returns the counts and the gap summary."""
    rules, shaders = rules_from(mapping)
    builder = Builder(source, out, rules)
    names, others = source.trees()
    names = required(source, [name for name in names if not wanted or PurePosixPath(name).stem in wanted])
    for name, kind in others:
        if not wanted or PurePosixPath(name).stem in wanted:
            builder.gap("newer-format" if kind == "newer" else "damaged-file", name)
    mapped, stems = [], Counter(PurePosixPath(name).stem for name in names)
    for name in names:
        tree = builder.tree(name)
        if tree is None:
            continue
        stem = PurePosixPath(name).stem
        if name.lower().endswith(".lh"):
            path = builder.target(f"{stem}.lh" if stems[stem] == 1 else name, "prefab", ".prefab", "World/")
            builder.plan["prefabs"].append(dict(path=path, name=stem, nodes=tree.rows))
        else:
            path = f"{ROOTS['unity']['scenes']}/World/{stem if stems[stem] == 1 else PurePosixPath(name).with_suffix('')}.unity"
            props = tree.props
            maps = [builder.texture(source.resolve(name, row["color"]["path"]), row.get("propertyParams", {})) for row in props.get("lightmaps") or []]
            builder.plan["scenes"].append(dict(path=path, name=stem, nodes=tree.rows, lightmaps=maps, ambient=props.get("ambientColor", [.2, .2, .2]), fog=bool(props.get("enableFog")),
                                               fogColor=props.get("fogColor", [.5, .5, .5]), fogStart=props.get("fogStart", 0), fogRange=props.get("fogRange", 300)))
        mapped.append(dict(source=name, path=path))
    builder.write_files()
    builder.write_clips()
    counts = {**{kind: len(rows) for kind, rows in builder.plan.items()}, "nodes": sum(len(row["nodes"]) for row in builder.plan["prefabs"] + builder.plan["scenes"])}
    plan = builder.plan
    for kind in ("prefabs", "scenes"):  # one file each: a large game would make a plan that is too long to read at once
        rows = []
        for index, row in enumerate(plan[kind]):
            write_json(out / CONVERSION / f"Blobs/{kind}-{index}.json", row)
            rows.append(dict(path=row["path"], file=f"{CONVERSION}/Blobs/{kind}-{index}.json"))
        plan[kind] = rows
    for name, file in sorted(shaders.items()):
        _text(out / CONTENT / UNITY_TYPES["shader"] / "World" / Path(name).name, file.read_text(encoding="utf-8"))
    for script in sorted((HERE / "World").glob("*.cs")):
        _text(out / SCRIPTS / script.name, script.read_text(encoding="utf-8"))
        _text(out / SCRIPTS / (script.name + ".meta"), f"fileFormatVersion: 2\nguid: {identity('world/' + script.name)}\n")
    _text(out / CONVERSION / "WorldImporter.cs", (HERE / "Editor/WorldImporter.cs").read_text(encoding="utf-8"))
    write_json(out / CONVERSION / "world-plan.json", plan)
    if not (out / "ProjectSettings/ProjectVersion.txt").is_file():
        _text(out / "ProjectSettings/ProjectVersion.txt", PROJECT_VERSION_TEXT)
    modules = {f"com.unity.modules.{name}": "1.0.0" for name in ("animation", "imageconversion", "jsonserialize", "particlesystem", "physics")}
    manifest = out / "Packages/manifest.json"
    known = json.loads(manifest.read_text(encoding="utf-8"))["dependencies"] if manifest.is_file() else {}
    write_json(manifest, dict(dependencies={**known, "com.unity.render-pipelines.universal": URP_VERSION, **modules}))
    files = [dict(source=name, kind=kind, path=path) for (kind, name), path in sorted(builder.paths.items()) if path]
    write_json(out / "Analysis/Mappings/world-map.json", dict(files=mapped + files))
    gaps = [dict(code=code, count=count, note=NOTES.get(code, ""), examples=[row for row in builder.gaps if row["code"] == code][:5]) for code, count in Counter(row["code"] for row in builder.gaps).most_common()]
    write_json(out / "Analysis/world-gaps.json", dict(schemaVersion=1, summary=gaps, gaps=builder.gaps))
    return dict(counts={**counts, "gaps": len(builder.gaps)}, gaps=gaps)


def _text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def build(project, editor, seconds=3600):
    """Build the native assets, then open every Prefab and scene again in a second run and look for lost references."""
    results = {}
    for name, method, report in (("import", "Grea.WorldImporter.ImportBatch", "world-import.json"), ("verification", "Grea.WorldImporter.VerifyBatch", "world-verification.json")):
        path = project / "Analysis/Readback" / report
        code, log = _run(editor, project, method, seconds)
        if not path.is_file():
            fail("UNITY_IMPORT_FAILED", str(log), f"The Editor ended with code {code} and left no result; see the log")
        results[name] = load(read(path, max_bytes=64 * 1024**2))
        if results[name]["status"] == "failed":
            fail("UNITY_IMPORT_FAILED", str(path), "; ".join(problem["message"] for problem in results[name]["problems"][:3]) or f"See {log}")
    return results
