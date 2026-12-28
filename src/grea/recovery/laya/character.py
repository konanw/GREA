"""Resolve a LayaAir prefab into a renderable character for :mod:`scene`.

This ties the pieces together: the prefab graph (:mod:`prefab`) gives the node
forest and which mesh, materials, bones and clips hang off it; :mod:`model`
decodes the mesh; :mod:`skin` turns its per-vertex weights into global joints;
``.lmat`` materials give the bound textures; ``.lani`` clips (:mod:`animation`)
are sampled through :mod:`linalg` into glTF channels.

Two kinds of skinning are handled. An ordinary ``SkinnedMeshRenderer`` names its
joints through ``_bones`` (ids of nodes already in the prefab). A
``SimpleSkinnedMeshRenderer`` bakes its animation into a floating-point texture:
its ``_bones`` are null, so a joint node is synthesised per mesh bone name and
parented under the renderer node, and its clips are plain ``.lani`` whose
``simpleAnimatorOffset.x/y`` tracks locate each frame inside the texture
(:mod:`baked`). A bone's stored skinning matrix times the *inverse* of its
inverse-bind matrix is the joint's transform, which :func:`linalg.decompose`
splits into translation/rotation/scale; the first frame is used as the rest pose.

:func:`resolve` returns the ``character`` dict :func:`scene.build_glb` consumes,
plus a summary of what it bound. It never raises for a missing or unreadable
reference: it records it and binds what it can, and every referenced clip lands in
exactly one bucket (bound / without-channels / missing / failed) so nothing is
silently dropped.
"""

import posixpath

from grea.recovery.scene3d import linalg

from . import baked as baked_texture
from . import prefab
from .animation import LayaAnimationError, parse_clip
from .model import LayaModelError, parse_model
from .skin import global_joints

_MESH_FILTER = "MeshFilter"
_RENDERERS = ("MeshRenderer", "SkinnedMeshRenderer", "SimpleSkinnedMeshRenderer")
_ANIMATORS = ("Animator", "Animation")
_TRANSFORM_PATH = {
    "localPosition": "translation",
    "position": "translation",
    "localScale": "scale",
    "scale": "scale",
    "localRotation": "rotation",
    "rotation": "rotation",
    "localRotationEuler": "rotation",
}
_OFFSET_PREFIX = "simpleAnimatorOffset."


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


def _identity():
    return (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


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
            "translation": list(node.translation),
            "rotation": list(node.rotation),
            "scale": list(node.scale),
            "children": [index_of[id(child)] for child in node.children],
        })

    root_index = index_of[id(root)]
    materials, material_index = [], {}
    meshes, animations = [], []
    baked_renderers = {}  # renderer node index -> {"ktx", "joints", "bind", "boneCount"}
    posed = set()
    summary = {"nodes": len(order), "meshes": 0, "skinned": 0, "baked": 0,
               "clipsReferenced": 0, "clips": 0, "clipsWithoutChannels": 0,
               "clipsMissing": 0, "clipsFailed": 0, "bakedInvalidFrames": 0,
               "textures": 0, "effectMeshesSkipped": 0, "hiddenMeshesSkipped": 0,
               "primitivesWithoutTexture": 0,
               "missing": [], "clipIssues": [], "skinsDropped": [], "jointFallbacks": []}

    # A node is visible only if it and every ancestor is active. Hidden meshes (swapped
    # equipment, spare effects) must not be drawn when the character has a visible body;
    # but a body that is hidden by default and shown by code is kept when nothing else is.
    visible = {}
    stack = [(root, True)]
    while stack:
        current, parent_visible = stack.pop()
        is_visible = parent_visible and bool(current.active)
        visible[id(current)] = is_visible
        for child in current.children:
            stack.append((child, is_visible))

    for node in order:  # a nested prefab that could not be instantiated is not silent
        if node.lost:
            summary["missing"].append({"what": "prefab", "ref": node.lost_ref, "error": node.lost_reason})

    pending = []
    for node in order:
        mesh_ref = renderer = None
        for component, base, scope in node.components:
            kind = _component_type(component)
            if kind == _MESH_FILTER:
                mesh_ref = (component.get("sharedMesh"), base)
            elif any(tag in kind for tag in _RENDERERS):
                renderer = (component, base, kind, scope)
        if mesh_ref and renderer:
            hidden = (not visible[id(node)]) or (not renderer[0].get("enabled", True))
            _bind_mesh(node, index_of, nodes, mesh_ref, renderer, ctx, root_index,
                       pending, baked_renderers, summary, load_bytes, texture_uri, hidden)

    # An all-effect glow plane or a hidden mesh (swapped gear, spare effect) is dropped
    # only while a visible ordinary mesh remains; with none, that mesh is the body, so it
    # is kept with its texture — including a body that is hidden by default and shown by code.
    visible_ordinary = any(not (item["effect_only"] or item["hidden"]) for item in pending)
    for item in pending:
        if visible_ordinary and (item["effect_only"] or item["hidden"]):
            if item["effect_only"]:
                summary["effectMeshesSkipped"] += 1
            else:
                summary["hiddenMeshesSkipped"] += 1
            continue
        _emit_mesh(item, meshes, materials, material_index, summary)

    for node in order:
        for component, base, _scope in node.components:
            if any(tag in _component_type(component) for tag in _ANIMATORS):
                for state_name, clip_source, _uuid, _loop in prefab.clips(component, base, ctx):
                    _bind_clip(node, state_name, clip_source, ctx, index_of, nodes,
                               baked_renderers, posed, animations, summary, load_bytes, default_fps)

    # Several Animators can each name an "idle"; a player plays one, so the body and
    # its weapon drift apart. Merge same-named clips; a real per-channel clash is kept
    # apart and reported instead of silently overwritten.
    merged, conflicts = _merge_animations(animations)
    animations[:] = merged
    for name in conflicts:
        summary["clipIssues"].append(
            {"state": name, "source": None, "why": "duplicate animation kept separate (channel conflict)"})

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


def _materials_of(renderer_component, base, ctx, texture_uri):
    """Per submesh: its bound material ``(name, uri, alpha)`` or None, and whether
    every resolved material is an additive effect (so the whole mesh is a glow plane).

    Effect materials are bound here like any other, not dropped: a mesh that mixes an
    effect submesh with ordinary ones must keep the effect submesh's own material, and
    a body made entirely of effect materials must keep its texture.
    """
    specs, resolved = [], []
    for ref in renderer_component.get("sharedMaterials") or []:
        path = _ref_path(ref)
        source = ctx.resolve(base, path) if path else None
        if not source:
            specs.append(None)
            continue
        info = ctx.material(source)
        resolved.append(info)
        uri = texture_uri(info["textureSource"]) if info["textureSource"] else None
        specs.append((info["name"], uri, info["alpha"]))
    effect_only = bool(resolved) and all(info["effect"] for info in resolved)
    return specs, effect_only


def _segment_blocks(mesh):
    """Per submesh, its list of ``(start, length)`` draw segments (bone-split pieces)."""
    blocks = mesh.get("submeshes") or []
    if not blocks:
        return [[(0, len(mesh["indices"]))]]
    return [[(start, length) for (start, length, _bone_map) in block] for block in blocks]


def _bind_mesh(node, index_of, nodes, mesh_ref, renderer, ctx, root_index,
               pending, baked_renderers, summary, load_bytes, texture_uri, hidden=False):
    ref, mesh_base = mesh_ref
    component, renderer_base, kind, scope = renderer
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

    specs, effect_only = _materials_of(component, renderer_base, ctx, texture_uri)
    entry = {
        "name": mesh["name"],
        "positions": mesh["positions"],
        "normals": mesh["normals"],
        "uvs": mesh["uvs"],
        "indices": mesh["indices"],
    }
    record = {"entry": entry, "blocks": _segment_blocks(mesh), "specs": specs,
              "effect_only": effect_only, "hidden": hidden, "skinned": False, "baked": False,
              "jointFallback": None, "skinDropped": None}

    has_weights = bool(mesh["attributes"].get("BLENDINDICES")) and bool(mesh["bind"])
    texture_ref = _ref_path(component.get("simpleAnimatorTexture"))
    texture_source = ctx.resolve(renderer_base, texture_ref) if texture_ref else None
    bones_ok = len(mesh["bones"]) == len(mesh["bind"]) > 0
    is_baked = "Simple" in kind and bool(texture_source) and bones_ok and has_weights

    if is_baked:
        # _bones is null; synthesise a joint node per mesh bone name under this node.
        node_index = index_of[id(node)]
        joints = []
        for bone_name in mesh["bones"]:
            nodes.append({"name": bone_name, "translation": [0.0, 0.0, 0.0],
                          "rotation": [0.0, 0.0, 0.0, 1.0], "scale": [1.0, 1.0, 1.0], "children": []})
            joints.append(len(nodes) - 1)
        nodes[node_index]["children"].extend(joints)
        try:
            ktx_bytes = load_bytes(texture_source)
        except (OSError, ValueError) as error:
            summary["missing"].append({"what": "bakedTexture", "ref": texture_source, "error": str(error)})
            ktx_bytes = None
        joint_values, weights = global_joints(mesh, baked=True)
        entry.update({"joints": joint_values, "weights": weights,
                      "skinJoints": joints, "inverseBind": mesh["bind"]})
        record["skinned"] = True
        record["baked"] = True
        if ktx_bytes is not None:
            baked_renderers[node_index] = {"ktx": ktx_bytes, "joints": joints,
                                           "bind": mesh["bind"], "boneCount": len(joints)}
    else:
        joints, fallbacks = _joint_nodes(component, scope, index_of, root_index)
        bone_count_ok = len(joints) == len(mesh["bind"])
        skinnable = "Skinned" in kind and has_weights and joints and bone_count_ok
        if skinnable:
            joint_values, weights = global_joints(mesh, baked=False)
            entry.update({"joints": joint_values, "weights": weights,
                          "skinJoints": joints, "inverseBind": mesh["bind"]})
            record["skinned"] = True
            if fallbacks:  # some bones did not resolve and were pinned to the root
                record["jointFallback"] = {"mesh": mesh["name"], "prefab": renderer_base, "count": fallbacks}
        elif has_weights:  # had bone data but no usable skin: say so, don't drop it silently
            if "Skinned" not in kind:
                why = f"{kind} carries bone data but is not a skinned renderer"
            elif not joints:
                why = "renderer has no _bones"
            else:
                why = f"{len(joints)} bones do not match {len(mesh['bind'])} bind matrices"
            record["skinDropped"] = {"mesh": mesh["name"], "prefab": renderer_base, "why": why}
    pending.append(record)


def _emit_mesh(record, meshes, materials, material_index, summary):
    """Intern a kept mesh's per-submesh materials and lay out its primitives.

    Every draw segment of one submesh shares that submesh's material, so bone-split
    pieces no longer slide onto the next material. A submesh with no material, or one
    whose material carries no texture, counts toward ``primitivesWithoutTexture``.
    """
    specs = record["specs"]
    primitives = []
    for submesh_index, segments in enumerate(record["blocks"]):
        if submesh_index < len(specs):
            spec = specs[submesh_index]
        else:
            spec = specs[-1] if specs else None
        if spec is None:
            material_id = None
        else:
            if spec not in material_index:
                material_index[spec] = len(materials)
                materials.append(spec)
            material_id = material_index[spec]
            if spec[1]:
                summary["textures"] += 1
        untextured = material_id is None or materials[material_id][1] is None
        for start, length in segments:
            primitives.append((start, length, material_id))
            if untextured:
                summary["primitivesWithoutTexture"] += 1
    record["entry"]["primitives"] = primitives
    meshes.append(record["entry"])
    summary["meshes"] += 1
    if record["skinned"]:
        summary["skinned"] += 1
    if record["baked"]:
        summary["baked"] += 1
    if record["jointFallback"]:
        summary["jointFallbacks"].append(record["jointFallback"])
    if record["skinDropped"]:
        summary["skinsDropped"].append(record["skinDropped"])


def _merge_animations(animations):
    """Merge clips that share a name into one, de-duplicating identical channels.

    Two clips with a channel on the same ``(node, path)`` but different keys genuinely
    conflict (one would silently overwrite the other), so those clips are kept separate
    and the name is returned for the report. Returns ``(merged, conflicting_names)``.
    """
    groups = {}
    for clip in animations:
        groups.setdefault(clip["name"], []).append(clip)
    merged, conflicts = [], []
    for name, group in groups.items():
        if len(group) == 1:
            merged.append(group[0])
            continue
        seen, conflict = {}, False
        for clip in group:
            for channel in clip["channels"]:
                key = (channel["node"], channel["path"])
                if key in seen and seen[key] != channel:
                    conflict = True
                else:
                    seen[key] = channel
        if conflict:
            merged.extend(group)
            conflicts.append(name)
        else:
            merged.append({"name": name, "channels": list(seen.values())})
    return merged, conflicts


def _joint_nodes(renderer_component, scope, index_of, root_index):
    """Translate a renderer's ``_bones[]._$ref`` ids into glTF node indices.

    ``scope`` is the id map of the prefab the renderer is defined in, so a renderer
    inside a nested prefab resolves against that prefab's own ids. A bone that is
    ``null`` or does not resolve is pinned to the root node and counted, so one
    missing bone degrades that joint instead of dropping the whole skin. Returns
    ``(joints, fallbacks)``.
    """
    joints, fallbacks = [], 0
    for bone in renderer_component.get("_bones") or []:
        ref = bone.get("_$ref") if isinstance(bone, dict) else bone
        # A _$ref may be a list naming the path into a nested prefab; turn it into the
        # same "outer/inner" scope key the nested ids were re-keyed under.
        key = prefab.ref_key(ref)
        target = scope.get(key) if key is not None else None
        if target is None or id(target) not in index_of:
            joints.append(root_index)
            fallbacks += 1
        else:
            joints.append(index_of[id(target)])
    return joints, fallbacks


def _follow(node, path, index_of):
    """Resolve a channel path (names below an Animator's node) to a node index."""
    current = node
    for name in path:
        if name == "":
            continue
        current = next((child for child in current.children if child.name == name), None)
        if current is None:
            return None
    return index_of.get(id(current))


def _sample_times(clip, default_fps):
    fps = clip["fps"] if 0 < clip["fps"] <= 120 else default_fps
    duration = clip["duration"]
    steps = max(int(round(duration * fps)), 1)
    return [min(i / fps, duration) for i in range(steps + 1)], fps


def _bind_clip(animator_node, state_name, clip_source, ctx, index_of, nodes,
               baked_renderers, posed, animations, summary, load_bytes, default_fps):
    summary["clipsReferenced"] += 1
    name = state_name or "clip"
    if not clip_source:
        summary["clipsMissing"] += 1
        summary["clipIssues"].append({"state": name, "source": None, "why": "clip file not found"})
        return
    try:
        clip = parse_clip(load_bytes(clip_source))
    except (LayaAnimationError, LayaModelError, OSError, ValueError) as error:
        summary["clipsFailed"] += 1
        summary["clipIssues"].append({"state": name, "source": clip_source, "why": str(error)})
        return

    sample_times, _fps = _sample_times(clip, default_fps)
    channels = _skeletal_channels(animator_node, clip, index_of, sample_times)
    channels += _baked_channels(animator_node, clip, index_of, baked_renderers,
                                nodes, posed, sample_times, summary)
    if channels:
        animations.append({"name": name, "channels": channels})
        summary["clips"] += 1
    else:
        summary["clipsWithoutChannels"] += 1
        summary["clipIssues"].append({"state": name, "source": clip_source, "why": "no channels resolved"})


def _skeletal_channels(animator_node, clip, index_of, sample_times):
    channels = []
    for track in clip["tracks"]:
        prop = track["property"]
        if prop.startswith(_OFFSET_PREFIX):
            continue
        path = _TRANSFORM_PATH.get(prop) or _TRANSFORM_PATH.get(prop.split(".")[-1])
        if not path or not track["times"]:
            continue
        node = _follow(animator_node, track["path"], index_of)
        if node is None:
            continue
        sampled = linalg.hermite_sample(
            track["times"], track["values"], track["inTangents"], track["outTangents"], sample_times)
        if prop.endswith("Euler"):
            values = _aligned([linalg.euler_zxy_to_quat(v) for v in sampled])
            path = "rotation"
        elif path == "rotation":
            values = _aligned([linalg.quat_normalize(tuple(v)) for v in sampled])
        else:
            values = [tuple(v) for v in sampled]
        channels.append({"node": node, "path": path, "times": sample_times, "values": values})
    return channels


def _baked_channels(animator_node, clip, index_of, baked_renderers, nodes, posed, sample_times, summary):
    offsets = {}  # renderer node index -> {"x": [...], "y": [...]}
    for track in clip["tracks"]:
        if not track["property"].startswith(_OFFSET_PREFIX) or not track["times"]:
            continue
        renderer = _follow(animator_node, track["path"], index_of)
        if renderer not in baked_renderers:
            continue
        axis = track["property"][-1]
        sampled = linalg.hermite_sample(
            track["times"], track["values"], track["inTangents"], track["outTangents"], sample_times)
        offsets.setdefault(renderer, {})[axis] = [row[0] for row in sampled]

    channels = []
    for renderer, axes in offsets.items():
        info = baked_renderers[renderer]
        bone_count = info["boneCount"]
        frames = []
        for position, time in enumerate(sample_times):
            offset_x = axes.get("x", [0.0] * len(sample_times))[position]
            offset_y = axes.get("y", [0.0] * len(sample_times))[position]
            frames.append((time, baked_texture.frame_base_pixel(offset_x, offset_y, bone_count)))
        clip_result, invalid = baked_animation(info["ktx"], info["bind"], info["joints"], frames)
        summary["bakedInvalidFrames"] += invalid
        for channel in clip_result["channels"]:
            node = channel["node"]
            if node not in posed:  # rest pose = the first baked frame, so a static render is upright
                nodes[node][channel["path"]] = list(channel["values"][0])
        posed.update(channel["node"] for channel in clip_result["channels"])
        channels += clip_result["channels"]
    return channels


def baked_animation(ktx_bytes, inverse_bind, joints, frames, *, name="baked"):
    """Recover a baked (texture) animation into glTF channels.

    ``inverse_bind`` is the mesh's inverse-bind matrices as stored in the ``.lm``
    (column-major, written straight to glTF's inverseBindMatrices). ``joints`` is the
    glTF node index each bone drives, and ``frames`` a list of ``(time, basePixel)``
    locating each frame in the texture (``baked.frame_base_pixel``).

    The texture gives a bone's skinning matrix ``S``; the joint's own transform is
    ``S x inverse(B)`` where ``B`` is the inverse-bind matrix (so ``inverse(B)`` is
    the bind pose). The stored matrix is transposed to row-major first. The result is
    decomposed into translation/rotation/scale. Returns ``(clip, invalid)`` where
    ``invalid`` counts frames with non-finite (NaN) matrices held at identity.
    """
    pixels, _width, _height, _format = baked_texture.read_float_ktx(ktx_bytes)
    bone_count = len(joints)
    bind_pose = []
    for bone in range(bone_count):
        row_major = linalg.mat4_transpose(inverse_bind[bone])
        inverse = linalg.mat4_inverse(row_major)
        bind_pose.append(inverse if inverse is not None else _identity())

    times = [time for time, _base in frames]
    per_bone = {node: {"translation": [], "rotation": [], "scale": []} for node in joints}
    invalid = 0
    for _time, base_pixel in frames:
        matrices, bad = baked_texture.frame_matrices(pixels, base_pixel, bone_count)
        invalid += bad
        for bone, node in enumerate(joints):
            joint = linalg.mat4_mul(matrices[bone], bind_pose[bone])
            translation, rotation, scale, _shear = linalg.decompose(joint)
            per_bone[node]["translation"].append(translation)
            per_bone[node]["rotation"].append(rotation)
            per_bone[node]["scale"].append(scale)
    channels = []
    for node, tracks in per_bone.items():
        for path, values in tracks.items():
            if not values:
                continue
            if path == "rotation":
                values = _aligned(values)
            channels.append({"node": node, "path": path, "times": times, "values": values})
    return {"name": name, "channels": channels}, invalid


def _aligned(quaternions):
    """Flip successive quaternions onto the shortest path for smooth LINEAR playback."""
    aligned, previous = [], (0.0, 0.0, 0.0, 1.0)
    for quaternion in quaternions:
        quaternion = linalg.quat_align(previous, quaternion)
        aligned.append(quaternion)
        previous = quaternion
    return aligned
