"""Look through one bundle before anything is exported: which assets it holds, what they will be called, and what others need
to know about them. Nothing is decoded and nothing is written."""
import re

from grea.recovery.unity import unity_materials, unity_mesh
from grea.recovery.unity.unity_bundle_set import cab_name, load_members, new_environment
from grea.recovery.unity.unity_export_names import Names
from grea.recovery.unity.unity_inventory import ASSETS, SCENE_MARKS, pointer_key
from grea.recovery.unity.unity_node_document import TRANSFORMS, component_ids, script_head

RENDERERS = ("SkinnedMeshRenderer", "MeshRenderer", "ParticleSystemRenderer")
MESH_PARTICLES = 4  # m_RenderMode of a particle system that draws meshes; effects are mostly made of these
MAX_DEPTH = 200
# Kinds of sound that are stored as a file of their own; everything else is decoded to .wav.
SOUND_FILES = ((b"OggS", ".ogg"), (b"RIFF", ".wav"), (b"fLaC", ".flac"))
_SUFFIX = re.compile(r"\.[0-9A-Za-z]{1,8}")


def stored_name(reader):
    """The name an object carries, or an empty string when it has none or cannot be read."""
    try:
        return reader.peek_name() or ""
    except Exception:  # noqa: BLE001 - its export reports what is wrong with it
        return ""


def text_bytes(tree):
    """The content of a ``TextAsset`` as it was stored."""
    script = tree["m_Script"]
    return script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script)


def is_text(data):
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return not any(ord(letter) < 32 and letter not in "\t\n\r\f\x1b" for letter in text[:4096])


def font_bytes(tree):
    data = tree["m_FontData"]
    return bytes(data) if isinstance(data, (bytes, bytearray)) else bytes(value & 255 for value in data)


def sound_bytes(reader, tree, limit=None):
    """The stored bytes of an ``AudioClip``, from the file itself or from the resource file next to it."""
    from UnityPy.helpers.ResourceReader import get_resource_data

    if tree.get("m_AudioData"):
        return bytes(tree["m_AudioData"])[:limit]
    place = tree["m_Resource"]
    size = place["m_Size"] if limit is None else min(limit, place["m_Size"])
    return bytes(get_resource_data(place["m_Source"], reader.assets_file, place["m_Offset"], size))


def _suffix(kind, reader):
    """The extension of an asset whose content decides it."""
    if kind == "TextAsset":
        return ".txt" if is_text(text_bytes(reader.read_typetree())) else ".bytes"
    if kind == "Font":
        head = font_bytes(reader.read_typetree())[:4]
        return {b"": ".json", b"OTTO": ".otf", b"ttcf": ".ttc"}.get(head, ".ttf")
    if kind == "AudioClip":
        head = sound_bytes(reader, reader.read_typetree(), 12)
        return next((suffix for magic, suffix in SOUND_FILES if head.startswith(magic)), ".m4a" if head[4:8] == b"ftyp" else ".wav")
    if kind == "VideoClip":
        ending = "." + reader.read_typetree().get("m_OriginalPath", "").rpartition(".")[2].lower()
        return ending if _SUFFIX.fullmatch(ending) else ".mp4"
    return ASSETS[kind][1]


def _material_facts(file, material):
    def key(pointer):
        return pointer_key(file, dict(m_FileID=pointer.m_FileID, m_PathID=pointer.m_PathID))

    facts = dict(name=material.m_Name or "material", signs=unity_materials.alpha_signs(material),
                 cutoff=unity_materials.alpha_cutoff(material), shader=key(material.m_Shader))
    found = unity_materials.main_texture(material.m_SavedProperties)
    if found:
        facts.update(property=found[0], texture=key(found[1].m_Texture), tiling=unity_materials.tiling(found[1]),
                     tint=unity_materials.tint(material.m_SavedProperties, found[0]))
    return facts


def _facts(kind, file, reader):
    """What other bundles ask about an object without opening its bundle."""
    if kind == "Material":
        return _material_facts(file, reader.read())
    if kind == "Shader":
        shader = reader.read()
        return dict(name=(shader.m_ParsedForm.m_Name if shader.m_ParsedForm else "") or shader.m_Name or "",
                    tags=unity_materials.shader_tags(shader))
    tree = reader.read_typetree()  # MonoScript
    return dict(name=".".join(part for part in (tree.get("m_Namespace"), tree["m_ClassName"]) if part))


def _placed(file, transform, depth=0):
    """The matrix of a node below the top of its prefab, as four rows. The top itself only turns and scales: where it stands says nothing."""
    tree = file.objects[transform].read_typetree()
    father = tree["m_Father"]["m_PathID"]
    inside = father in file.objects and depth < MAX_DEPTH
    place = tree["m_LocalPosition"] if inside else dict(x=0.0, y=0.0, z=0.0)
    own = unity_mesh.matrix_of(place, tree["m_LocalRotation"], tree["m_LocalScale"])
    return unity_mesh.multiply(_placed(file, father, depth + 1), own) if inside else own


def _bone(file, tree):
    """``[index, matrix]`` of the first bone of a skinned renderer that is in this file, or None."""
    for index, bone in enumerate(tree.get("m_Bones") or ()):
        if not bone["m_FileID"] and bone["m_PathID"] in file.objects:
            return [index, _placed(file, bone["m_PathID"])]
    return None


def _drawings(file, readers):
    """``[(mesh file, mesh id, renderer id, [material key, ...], bone)]`` of the renderers in one serialized file."""
    meshes, drawn, rows = {}, {}, []

    def add(kind, number, tree):
        if kind == "MeshFilter":
            meshes[tree["m_GameObject"]["m_PathID"]] = pointer_key(file, tree["m_Mesh"])
            return
        keys = [pointer_key(file, item) for item in tree["m_Materials"]]
        if kind == "SkinnedMeshRenderer":
            rows.append((pointer_key(file, tree["m_Mesh"]), number, keys, _bone(file, tree)))
        elif kind == "MeshRenderer":
            drawn[tree["m_GameObject"]["m_PathID"]] = number, keys
        elif tree["m_RenderMode"] == MESH_PARTICLES:  # its second material belongs to the trails
            rows.extend((pointer_key(file, tree[name]), number, keys[:1], None) for name in ("m_Mesh", "m_Mesh1", "m_Mesh2", "m_Mesh3") if tree.get(name))

    for reader in readers:
        if reader.type.name in ("MeshFilter", *RENDERERS):
            try:
                tree = reader.read_typetree()
            except Exception:  # noqa: BLE001 - a damaged renderer costs one mesh its colours; the export of its prefab reports the damage
                continue
            add(reader.type.name, reader.path_id, tree)
    rows += [(meshes[owner], number, keys, None) for owner, (number, keys) in drawn.items() if owner in meshes]
    # One particle system may draw the same mesh in several of its slots.
    return list({(mesh, number): (*mesh, number, keys, bone) for mesh, number, keys, bone in rows if mesh}.values())


def roots(readers):
    """``[GameObject id]`` of the objects of a serialized file that have no parent in it, in the order they are stored."""
    trees = {reader.path_id: reader.read_typetree() for reader in readers if reader.type.name in TRANSFORMS}
    return [tree["m_GameObject"]["m_PathID"] for tree in trees.values() if tree["m_Father"]["m_PathID"] not in trees]


def scene_name(file_name):
    return re.sub(r"^BuildPlayer-", "", file_name)


def survey(path, folder):
    """``dict(files, objects, facts, uses)`` of the bundle at ``path``, whose exports go to ``<kind>/<folder>/``."""
    names, result = Names(), dict(files=[], objects=[], facts=[], uses=[])
    for file in load_members(new_environment(), path):
        cab, readers = cab_name(file.name), list(file.objects.values())
        result["files"].append(cab)
        scene = any(reader.type.name in SCENE_MARKS for reader in readers)
        for reader in readers:
            kind, number = reader.type.name, reader.path_id
            try:
                if kind in ("Material", "Shader", "MonoScript"):
                    result["facts"].append((cab, number, _facts(kind, file, reader)))
            except Exception:  # noqa: BLE001 - the export of the object reports it
                pass
            if kind in ASSETS:
                name = stored_name(reader)
                base, dot, ending = name.rpartition(".")
                if kind == "TextAsset" and base and _SUFFIX.fullmatch(dot + ending):
                    row = names.path(f"{ASSETS[kind][0]}/{folder}", base, dot + ending, kind)  # it names its own type
                else:
                    try:
                        suffix = _suffix(kind, reader)
                    except Exception:  # noqa: BLE001
                        suffix = ASSETS[kind][1] or ".bytes"
                    row = names.path(f"{ASSETS[kind][0]}/{folder}", name, suffix, kind)
                result["objects"].append((cab, number, kind, name, row))
            elif kind == "MonoBehaviour":
                head = script_head(reader)
                if head and not head["m_GameObject"]["m_PathID"]:
                    name = stored_name(reader)
                    result["objects"].append((cab, number, kind, name, names.path(f"data/{folder}", name, ".json", kind)))
        result["uses"] += _drawings(file, readers)
        if scene:
            result["objects"].append((cab, 0, "Scene", scene_name(file.name), names.path(f"scenes/{folder}", scene_name(file.name), ".json", "scene")))
        try:
            tops = [] if scene else roots(readers)
        except Exception:  # noqa: BLE001 - the export finds the same damage and reports it
            tops = []
        for number in tops:
            if number not in file.objects:
                continue
            top = file.objects[number].read_typetree()
            path = names.path(f"prefabs/{folder}", top["m_Name"], ".json", "prefab")
            result["objects"].append((cab, number, "Prefab", top["m_Name"], path))
            # Others often refer to a component of the prefab instead of the prefab itself.
            for part in component_ids(top):
                if part in file.objects:
                    result["objects"].append((cab, part, file.objects[part].type.name, top["m_Name"], path))
    return result
