"""Self-made Unity bundles, put together in memory from type trees; nothing here comes from a real package.

``bundle`` empties the committed self-made fixture and fills it with the given objects, so a test reads its samples
through the same loader as a real package.
"""
import copy
import struct
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "unity-6000.6" / "fixture.bundle"
NUMBERS = {"float", "double"}
CLASSES = {
    "GameObject": 1, "Transform": 4, "Material": 21, "MeshRenderer": 23, "Texture2D": 28, "MeshFilter": 33, "Mesh": 43, "Shader": 48, "TextAsset": 49,
    "BoxCollider": 65, "AnimationClip": 74, "AudioClip": 83, "Cubemap": 89, "Avatar": 90, "AnimatorController": 91, "Animator": 95, "RenderSettings": 104,
    "Animation": 111, "MonoBehaviour": 114, "MonoScript": 115, "Texture3D": 117, "Font": 128, "SkinnedMeshRenderer": 137, "AssetBundle": 142,
    "TerrainData": 156, "ParticleSystemRenderer": 199, "Texture2DArray": 187, "Sprite": 213, "AnimatorOverrideController": 221, "VideoClip": 329}


def default(node):
    """The empty value of one type tree node."""
    children = node.m_Children
    if node.m_Type == "string":
        return ""
    if node.m_Type == "TypelessData":
        return b""
    if node.m_Type == "pair":
        return [default(part) for part in children]
    if children and children[0].m_Type == "Array":
        return []
    if children:
        return {child.m_Name: default(child) for child in children}
    return 0.0 if node.m_Type in NUMBERS else 0


def child(node, *names):
    """A node below ``node``; ``*`` steps into the element of an array."""
    for name in names:
        node = (node.m_Children[0].m_Children[1] if name == "*"
                else next(item for item in node.m_Children if item.m_Name == name))
    return node


def merged(node, value):
    """``value`` with every field it leaves out filled in, for dicts and lists of any depth."""
    if node.m_Type == "OffsetPtr" and "data" not in value:
        value = {"data": value}  # the plain samples leave this wrapper out
    if node.m_Type == "pair":
        return [merged(part, item) for part, item in zip(node.m_Children, value, strict=True)]
    if isinstance(value, dict):
        fields = {item.m_Name: item for item in node.m_Children}
        assert set(value) <= set(fields), set(value) - set(fields)
        return {name: merged(item, value[name]) if name in value else default(item) for name, item in fields.items()}
    if isinstance(value, list) and node.m_Children and node.m_Children[0].m_Type == "Array":
        return [merged(child(node, "*"), item) for item in value]
    return value


def bundle(name, objects, externals=(), resources=None):
    """UnityFS bytes holding ``objects``: ``[(class name, path id, partial type tree)]`` in the serialized file ``name``.

    ``externals`` names the serialized files that file ids 1, 2, ... refer to, ``resources`` holds the raw files that lie next to it.
    """
    from UnityPy.files.SerializedFile import FileIdentifier
    from UnityPy.streams import EndianBinaryReader
    from UnityPy.helpers.Tpk import get_typetree_node
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    from grea.recovery.unity.unity_source_formats import _members, load

    env = load(FIXTURE.read_bytes())
    file, = _members(env.file)
    pattern, kind = next(iter(file.objects.values())), next(item for item in file.types if item.class_id != 114)
    file.objects.clear()
    file.types.clear()
    for class_name, path_id, tree in objects:
        class_id = CLASSES[class_name]
        # The reader's own type trees leave out two fields that only writing needs.
        node = TypeTreeNode.from_list([dict(
            {key: getattr(item, key) for key in ("m_Level", "m_Type", "m_Name", "m_ByteSize", "m_Version", "m_Index", "m_MetaFlag")},
            m_TypeFlags=int(item.m_Type == "Array"), m_RefTypeHash=0)
            for item in get_typetree_node(class_id, file.version).traverse()])
        index = next((i for i, item in enumerate(file.types) if item.class_id == class_id), None)
        if index is None:
            made = copy.copy(kind)
            made.class_id, made.node, made.type_dependencies = class_id, node, ()
            made.script_id = bytes(16) if class_id == 114 else made.script_id
            index = len(file.types)
            file.types.append(made)
        reader = copy.copy(pattern)
        reader.path_id, reader.type_id, reader.class_id = path_id, index, class_id
        reader.serialized_type, reader.type = file.types[index], type(pattern.type)(class_id)
        reader.save_typetree(merged(node, tree))
        file.objects[path_id] = reader
    file.externals.clear()
    for external in externals:
        made = FileIdentifier.__new__(FileIdentifier)
        made.temp_empty, made.guid, made.type, made.path = "", bytes(16), 0, "archive:/%s/%s" % (external, external)
        file.externals.append(made)
    file.mark_changed()
    old = next(key for key, item in env.file.files.items() if item is file)
    files = {name if key == old else key: item for key, item in env.file.files.items() if key == old}
    for extra, data in (resources or {}).items():
        files[extra] = EndianBinaryReader(data)
        files[extra].flags = 0
    env.file.files = files
    file.name = name
    return env.file.save()


def pointer(path_id, file_id=0):
    return {"m_FileID": file_id, "m_PathID": path_id}


def packed(values, bits):
    """Whole numbers in Unity's ``PackedBitVector``: ``bits`` per value, the lowest bit first."""
    number = sum(value << (bits * i) for i, value in enumerate(values))
    return {"m_NumItems": len(values), "m_BitSize": bits, "m_Data": list(number.to_bytes((len(values) * bits + 7) // 8, "little"))}


def texture(name, *, size=(4, 4), number=4, data=None):
    """A texture whose bottom row is red and whose other rows are blue; Unity stores the bottom row first."""
    width, height = size
    if data is None:
        data = b"\xff\0\0\x80" * width + b"\0\0\xff\x80" * width * (height - 1)
    return {"m_Name": name, "m_Width": width, "m_Height": height, "m_TextureFormat": number, "m_MipCount": 1, "m_ImageCount": 1,
            "m_TextureDimension": 2, "m_CompleteImageSize": len(data), "image data": data}


def material(name, textures=(), *, queue=-1, floats=(), colours=(), tags=(), shader=None):
    """``textures``: ``[(property, pointer[, (scale x, scale y, offset x, offset y)])]``."""
    entries = []
    for property_name, target, *tiled in textures:
        scale_x, scale_y, offset_x, offset_y = tiled[0] if tiled else (1, 1, 0, 0)
        entries.append((property_name, {"m_Texture": target, "m_Scale": {"x": scale_x, "y": scale_y},
                                        "m_Offset": {"x": offset_x, "y": offset_y}}))
    return {"m_Name": name, "m_CustomRenderQueue": queue, "stringTagMap": list(tags), "m_Shader": shader or pointer(0),
            "m_SavedProperties": {"m_TexEnvs": entries, "m_Floats": list(floats),
                                  "m_Colors": [(key, dict(zip("rgba", value))) for key, value in colours]}}


def skinned_mesh(name, hashes, *, vertices=((0, 0, 0), (1, 0, 0), (0, 1, 0)), bone=0, poses=None, weights=(1, 0, 0, 0), parts=1):
    """One triangle, drawn by each of ``parts`` sub-meshes, whose vertices all hang on ``bone``: position, UV, four
    weights and four bone indices."""
    channels = [{"stream": 0, "offset": 0, "format": 0, "dimension": 0} for _ in range(14)]
    channels[0] = {"stream": 0, "offset": 0, "format": 0, "dimension": 3}
    channels[4] = {"stream": 0, "offset": 12, "format": 0, "dimension": 2}
    channels[12] = {"stream": 0, "offset": 20, "format": 0, "dimension": 4}
    channels[13] = {"stream": 0, "offset": 36, "format": 10, "dimension": 4}
    data = b"".join(struct.pack("<3f2f4f4I", *point, 0.25, 0.25, *weights, bone, 0, 0, 0) for point in vertices)
    identity = {"e%d%d" % (r, c): float(r == c) for r in range(4) for c in range(4)}
    return {
        "m_Name": name, "m_BindPose": [identity] * (len(hashes) if poses is None else poses),
        "m_BoneNameHashes": list(hashes), "m_IndexBuffer": list(struct.pack("<3H", 0, 1, 2)),
        "m_SubMeshes": [{"indexCount": 3, "vertexCount": len(vertices)}] * parts,
        "m_VertexData": {"m_VertexCount": len(vertices), "m_Channels": channels, "m_DataSize": data},
    }


def prefab(first, tree):
    """The objects of a prefab. ``tree`` is ``(name, options, [child, ...])``; ids count up from ``first``, two per node.

    ``options``: ``position``, ``rotation``, ``active`` and ``components``, a list of ``(class name, path id, type tree)``. Returns the objects
    and ``{path below the top: path id of the Transform}``.
    """
    objects, nodes, counter = [], {}, iter(range(first, first + 10000, 2))

    def add(node, father, path):
        name, options, children = node
        item = next(counter)
        nodes[path] = item + 1
        x, y, z = options.get("position", (0, 0, 0))
        below = [add(child, item + 1, (path + "/" if path else "") + child[0]) for child in children]
        parts = [item + 1, *(path_id for _, path_id, _ in options.get("components", ()))]
        objects.append(("GameObject", item, {"m_Name": name, "m_IsActive": options.get("active", True), "m_Component": [{"component": pointer(part)} for part in parts]}))
        objects.append(("Transform", item + 1, {
            "m_GameObject": pointer(item), "m_Father": pointer(father), "m_Children": [pointer(child) for child in below],
            "m_LocalPosition": {"x": x, "y": y, "z": z}, "m_LocalRotation": dict(zip("xyzw", options.get("rotation", (0, 0, 0, 1)))),
            "m_LocalScale": {"x": 1, "y": 1, "z": 1}}))
        for kind, path_id, component in options.get("components", ()):
            objects.append((kind, path_id, dict(component, m_GameObject=pointer(item))))
        return item + 1

    add(tree, 0, "")
    return objects, nodes
