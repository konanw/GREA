"""Resolve a LayaAir prefab into a renderable character for :mod:`scene`.

This ties the pieces together: the prefab graph (:mod:`prefab`) gives the node
forest and which mesh, materials, bones and clips hang off it; :mod:`model`
decodes the mesh; :mod:`skin` turns its per-vertex weights into global joints;
``.lmat`` materials give the bound textures; ``.lani`` clips (:mod:`animation`)
are sampled through :mod:`linalg` into glTF channels; and a baked clip's float KTX
(:mod:`baked`) is turned into per-frame bone transforms.

:func:`resolve` returns the ``character`` dict :func:`scene.build_glb` consumes,
plus a summary of what it bound. It never raises for missing or unreadable
references: it records them and binds what it can, so one broken reference does
not sink a whole character.
"""

import posixpath

from . import baked as baked_texture
from . import linalg, prefab
from .animation import LayaAnimationError, parse_clip
from .model import LayaModelError, parse_model

_MESH_FILTER = ("MeshFilter",)
_RENDERERS = ("MeshRenderer", "SkinnedMeshRenderer", "SimpleSkinnedMeshRenderer")
_ANIMATORS = ("Animator", "Animation")
_PROPERTY_PATH = {
    "localPosition": ("translation", 3),
    "position": ("translation", 3),
    "localScale": ("scale", 3),
    "scale": ("scale", 3),
    "localRotation": ("rotation", 4),
    "rotation": ("rotation", 4),
    "localRotationEuler": ("rotation", 3),
}


def _ref_path(ref):
    if isinstance(ref, str):
        return ref
    if isinstance(ref, dict):
        for key in ("_$uuid", "_$res", "path", "_$assetId"):
            if ref.get(key):
                return ref[key]
    return None


def _component_type(component):
    name = str(component.get("_$type") or component.get("type") or "")
    return name.rsplit(".", 1)[-1]


def resolve(prefab_relpath, ctx, *, load_bytes, texture_uri, default_fps=30):
    """Resolve the prefab at ``prefab_relpath`` into ``(character, summary)``.

    ``load_bytes(source)`` reads a referenced binary (mesh, clip, texture);
    ``texture_uri(source)`` maps a texture's source path to the image URI to embed,
    or None. Both are supplied by the caller so this stays free of file access.
    """
    ids = {}
    root = prefab.build(ctx.load_json(prefab_relpath), prefab_relpath, ids, ctx)

    order, index_of, nodes = [], {}, []
    for node in prefab.walk(root):
        index_of[id(node)] = len(order)
        order.append(node)
    for node in order:
        nodes.append({
            "name": node.name,
            "translation": node.translation,
            "rotation": node.rotation,
            "scale": node.scale,
            "children": [index_of[id(child)] for child in node.children],
        })

    # Bone _$ref ids -> node index, through the prefab's own id map.
    bone_index = {key: index_of[id(value)] for key, value in ids.items()
                  if id(value) in index_of}
    name_paths = _name_paths(root, index_of)
    materials, material_index = [], {}
    meshes, animations = [], []
    summary = {"nodes": len(order), "meshes": 0, "skinned": 0, "baked": 0,
               "clips": 0, "textures": 0, "missing": []}

    for node in order:
        mesh_ref = renderer = None
        for component, base, _scope in node.components:
            kind = _component_type(component)
            if any(tag in kind for tag in _MESH_FILTER):
                mesh_ref = (component.get("sharedMesh"), base)
            elif any(tag in kind for tag in _RENDERERS):
                renderer = (component, base, kind)
        if mesh_ref and renderer:
            _bind_mesh(mesh_ref, renderer, ctx, bone_index, meshes, materials,
                       material_index, summary, load_bytes, texture_uri)

    for node in order:
        for component, base, _scope in node.components:
            if any(tag in _component_type(component) for tag in _ANIMATORS):
                _bind_clips(component, base, ctx, name_paths, animations, summary,
                            load_bytes, default_fps)

    base_name = posixpath.splitext(prefab.strip_version(prefab_relpath).rsplit("/", 1)[-1])[0]
    character = {
        "name": base_name,
        "nodes": nodes,
        "roots": [index_of[id(root)]],
        "meshes": meshes,
        "materials": materials,
        "animations": animations,
    }
    return character, summary


def _name_paths(root, index_of):
    """Map a tuple of node names (from the root's children) to a node index."""
    paths = {}

    def walk(node, trail):
        for child in node.children:
            trail2 = trail + (child.name,)
            paths[trail2] = index_of[id(child)]
            walk(child, trail2)

    walk(root, ())
    return paths


def _materials_of(renderer_component, base, ctx, materials, material_index, summary, texture_uri):
    specs = []
    for ref in renderer_component.get("sharedMaterials") or []:
        path = _ref_path(ref)
        source = ctx.resolve(base, path) if path else None
        if not source:
            specs.append(None)
            continue
        info = ctx.material(source)
        if info["effect"]:  # additive glow planes are excluded from the character
            specs.append(None)
            continue
        uri = texture_uri(info["textureSource"]) if info["textureSource"] else None
        if uri:
            summary["textures"] += 1
        spec = (info["name"], uri, info["alpha"])
        if spec not in material_index:
            material_index[spec] = len(materials)
            materials.append(spec)
        specs.append(material_index[spec])
    return specs


def _bind_mesh(mesh_ref, renderer, ctx, bone_index, meshes, materials,
               material_index, summary, load_bytes, texture_uri):
    ref, mesh_base = mesh_ref
    component, renderer_base, kind = renderer
    path = _ref_path(ref)
    source = ctx.resolve(mesh_base, path) if path else None
    if not source:
        summary["missing"].append({"what": "mesh", "ref": path})
        return
    try:
        mesh = parse_model(load_bytes(source))
    except (LayaModelError, OSError, ValueError) as error:
        summary["missing"].append({"what": "mesh", "ref": source, "error": str(error)})
        return

    specs = _materials_of(component, renderer_base, ctx, materials, material_index, summary, texture_uri)
    primitives = _primitives(mesh, specs)

    entry = {
        "name": mesh["name"],
        "positions": mesh["positions"],
        "normals": mesh["normals"],
        "uvs": mesh["uvs"],
        "indices": mesh["indices"],
        "primitives": primitives,
    }
    summary["meshes"] += 1

    is_baked = "Simple" in kind
    joints = _joint_nodes(component, bone_index)
    if mesh["attributes"].get("BLENDINDICES") and joints and mesh["bind"]:
        from .skin import global_joints

        joint_values, weights = global_joints(mesh, baked=is_baked)
        entry.update({"joints": joint_values, "weights": weights,
                      "skinJoints": joints, "inverseBind": mesh["bind"]})
        summary["skinned"] += 1
    meshes.append(entry)


def _primitives(mesh, specs):
    segments = [segment for block in mesh.get("submeshes", []) for segment in block]
    if not segments or not specs:
        return [(0, len(mesh["indices"]), specs[0] if specs else None)]
    primitives = []
    for position, (start, length, _bone_map) in enumerate(segments):
        material = specs[position] if position < len(specs) else specs[-1]
        primitives.append((start, length, material))
    return primitives


def _joint_nodes(renderer_component, bone_index):
    """Translate a renderer's ``_bones[]._$ref`` ids into glTF node indices."""
    joints = []
    for bone in renderer_component.get("_bones") or []:
        ref = bone.get("_$ref") if isinstance(bone, dict) else bone
        node = bone_index.get(ref)
        if node is None:
            return []
        joints.append(node)
    return joints


def _bind_clips(component, base, ctx, name_paths, animations, summary, load_bytes, default_fps):
    for state_name, clip_source, _uuid, _loop in prefab.clips(component, base, ctx):
        if not clip_source:
            summary["missing"].append({"what": "clip", "ref": state_name})
            continue
        try:
            clip = parse_clip(load_bytes(clip_source))
        except (LayaAnimationError, LayaModelError, OSError, ValueError) as error:
            summary["missing"].append({"what": "clip", "ref": clip_source, "error": str(error)})
            continue
        channels = _channels(clip, name_paths, default_fps)
        if channels:
            animations.append({"name": clip["name"] or state_name, "channels": channels})
            summary["clips"] += 1


def _channels(clip, name_paths, default_fps):
    fps = clip["fps"] or default_fps
    duration = clip["duration"]
    steps = max(int(round(duration * fps)), 1)
    sample_times = [min(i / fps, duration) for i in range(steps + 1)]
    channels = []
    for track in clip["tracks"]:
        node = name_paths.get(tuple(track["path"]))
        if node is None:
            continue
        mapping = _PROPERTY_PATH.get(track["property"].split(".")[-1]) or _PROPERTY_PATH.get(track["property"])
        if not mapping:
            continue
        path, _components = mapping
        sampled = linalg.hermite_sample(
            track["times"], track["values"], track["inTangents"], track["outTangents"], sample_times
        )
        if track["property"].endswith("Euler"):
            values = [linalg.euler_zxy_to_quat(v) for v in sampled]
            path = "rotation"
        elif path == "rotation":
            values = _aligned_quaternions(sampled)
        else:
            values = [tuple(v) for v in sampled]
        channels.append({"node": node, "path": path, "times": sample_times, "values": values})
    return channels


def baked_animation(ktx_bytes, inverse_bind, joints, frames, *, name="baked"):
    """Recover a baked (texture) animation into glTF channels.

    ``inverse_bind`` is the mesh's inverse-bind matrices (16-tuples), ``joints`` the
    glTF node index each bone drives, and ``frames`` a list of ``(time, basePixel)``
    locating each frame in the texture (``baked.frame_base_pixel``). A bone's stored
    skinning matrix times its inverse bind pose is its local transform, which is
    decomposed into translation/rotation/scale. Returns ``(clip, invalid)`` where
    ``invalid`` counts frames with non-finite (NaN) matrices held at identity.
    """
    pixels, _width, _height, _format = baked_texture.read_float_ktx(ktx_bytes)
    bone_count = len(inverse_bind)
    times = [time for time, _base in frames]
    per_bone = {node: {"translation": [], "rotation": [], "scale": []} for node in joints}
    invalid = 0
    for _time, base_pixel in frames:
        matrices, bad = baked_texture.frame_matrices(pixels, base_pixel, bone_count)
        invalid += bad
        for bone, node in enumerate(joints):
            if bone >= bone_count:
                break
            local = linalg.mat4_mul(matrices[bone], inverse_bind[bone])
            translation, rotation, scale, _shear = linalg.decompose(local)
            per_bone[node]["translation"].append(translation)
            per_bone[node]["rotation"].append(rotation)
            per_bone[node]["scale"].append(scale)
    channels = []
    for node, tracks in per_bone.items():
        for path, values in tracks.items():
            if values:
                channels.append({"node": node, "path": path, "times": times, "values": values})
    return {"name": name, "channels": channels}, invalid


def _aligned_quaternions(samples):
    values, previous = [], (0.0, 0.0, 0.0, 1.0)
    for sample in samples:
        quaternion = linalg.quat_align(previous, linalg.quat_normalize(tuple(sample)))
        values.append(quaternion)
        previous = quaternion
    return values
