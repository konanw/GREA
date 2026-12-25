"""Assemble a skinned, animated, textured character into one ``.glb``.

This is engine-neutral: it turns an already-resolved description of a scene into
glTF, doing no file reading, reference resolution or engine-specific coordinate
handling. An engine adapter decodes its own geometry, skin weights, materials and
animation curves, samples the curves to plain keyframes, applies any axis or
handedness flip, and hands the result here.

The input ``character`` dict::

    {
      "name": str,
      "nodes": [ {"name", "translation":[3], "rotation":[4], "scale":[3],
                  "children":[int, ...]}, ... ],   # glTF node order
      "roots": [int, ...],                          # scene root node indices
      "meshes": [ {"name", "positions", "normals", "uvs", "indices",
                   "joints":[(4)], "weights":[(4)],     # optional skin
                   "primitives":[(start, length, material_index_or_None[, mode])],   # mode: 4 triangles, 1 lines, 3 a line, 0 points
                   "skinJoints":[int, ...], "inverseBind":[mat4, ...],
                   "matrix": mat4,                       # optional, places a mesh without a skin
                   } ],
      "materials": [ (name, image_uri_or_None, alpha_or_None[, texture_transform_or_None[, alpha_cutoff_or_None]]), ... ],
                   # texture_transform: (offset_u, offset_v, scale_u, scale_v) in glTF texture space
      "animations": [ {"name",
                       "channels":[{"node":int, "path":"translation|rotation|scale",
                                    "times":[float], "values":[tuple]}]} ],
    }
"""

from .gltf import (
    ARRAY_BUFFER,
    ELEMENT_ARRAY_BUFFER,
    FLOAT,
    UNSIGNED_INT,
    UNSIGNED_SHORT,
    GlbBuilder,
)

TRIANGLES = 4
_PATH_TYPE = {"translation": "VEC3", "scale": "VEC3", "rotation": "VEC4"}


def build_glb(character):
    """Serialise a resolved ``character`` description to glTF-binary bytes."""
    builder = GlbBuilder()
    nodes = character.get("nodes") or []

    # Nodes first (so joints and channels can reference them), children wired after.
    indices = []
    for node in nodes:
        indices.append(
            builder.node(
                name=node.get("name") or None,
                translation=_vec(node.get("translation"), (0.0, 0.0, 0.0)),
                rotation=_vec(node.get("rotation"), (0.0, 0.0, 0.0, 1.0)),
                scale=_vec(node.get("scale"), (1.0, 1.0, 1.0)),
            )
        )
    for node, index in zip(nodes, indices):
        for child in node.get("children") or []:
            builder.add_child(index, child)
    for root in character.get("roots") or []:
        builder._doc["scenes"][0]["nodes"].append(root)

    material_ids = [builder.material(spec) for spec in character.get("materials") or []]

    for mesh in character.get("meshes") or []:
        _add_mesh(builder, mesh, material_ids)

    for clip in character.get("animations") or []:
        _add_animation(builder, clip)

    return builder.to_bytes()


def _vec(value, default):
    if not value:
        return list(default)
    return [float(component) for component in value]


def _add_mesh(builder, mesh, material_ids):
    positions = mesh["positions"]
    attributes = {
        "POSITION": builder.accessor(positions, "VEC3", FLOAT, target=ARRAY_BUFFER, minmax=True)
    }
    if mesh.get("normals") and len(mesh["normals"]) == len(positions):
        attributes["NORMAL"] = builder.accessor(mesh["normals"], "VEC3", FLOAT, target=ARRAY_BUFFER)
    if mesh.get("uvs") and len(mesh["uvs"]) == len(positions):
        attributes["TEXCOORD_0"] = builder.accessor(mesh["uvs"], "VEC2", FLOAT, target=ARRAY_BUFFER)

    skinned = bool(mesh.get("joints")) and bool(mesh.get("skinJoints"))
    if skinned:
        attributes["JOINTS_0"] = builder.accessor(
            mesh["joints"], "VEC4", UNSIGNED_SHORT, target=ARRAY_BUFFER
        )
        attributes["WEIGHTS_0"] = builder.accessor(
            mesh["weights"], "VEC4", FLOAT, target=ARRAY_BUFFER
        )

    use_uint32 = len(positions) > 65535
    index_accessor = builder.accessor(
        mesh["indices"], "SCALAR", UNSIGNED_INT if use_uint32 else UNSIGNED_SHORT,
        target=ELEMENT_ARRAY_BUFFER,
    )

    primitives = []
    segments = mesh.get("primitives") or [(0, len(mesh["indices"]), None)]
    if len(segments) == 1:
        start, length, material, mode = (*segments[0], TRIANGLES)[:4]
        primitive = {"attributes": attributes, "indices": index_accessor, "mode": mode}
        if material is not None:
            primitive["material"] = material_ids[material]
        primitives.append(primitive)
    else:
        for segment in segments:
            start, length, material, mode = (*segment, TRIANGLES)[:4]
            segment = builder.accessor(
                mesh["indices"][start:start + length], "SCALAR",
                UNSIGNED_INT if use_uint32 else UNSIGNED_SHORT, target=ELEMENT_ARRAY_BUFFER,
            )
            primitive = {"attributes": attributes, "indices": segment, "mode": mode}
            if material is not None:
                primitive["material"] = material_ids[material]
            primitives.append(primitive)

    mesh_index = builder.mesh(mesh.get("name") or "mesh", primitives)
    mesh_node = {"mesh": mesh_index, "name": (mesh.get("name") or "mesh") + "_node"}
    if skinned:
        bind_accessor = builder.accessor(mesh["inverseBind"], "MAT4", FLOAT)
        mesh_node["skin"] = builder.skin(mesh["skinJoints"], bind_accessor)
    elif mesh.get("matrix"):
        mesh_node["matrix"] = list(mesh["matrix"])
    node = builder.node(**{k: v for k, v in mesh_node.items()})
    builder._doc["scenes"][0]["nodes"].append(node)


def _add_animation(builder, clip):
    samplers, channels = [], []
    for channel in clip.get("channels") or []:
        path = channel["path"]
        # glTF requires an animation sampler's input (time) accessor to carry min/max.
        times = builder.accessor(channel["times"], "SCALAR", FLOAT, minmax=True)
        values = builder.accessor(channel["values"], _PATH_TYPE[path], FLOAT)
        samplers.append({"input": times, "output": values, "interpolation": "LINEAR"})
        channels.append(
            {"sampler": len(samplers) - 1, "target": {"node": channel["node"], "path": path}}
        )
    if samplers:
        builder.animation(clip.get("name") or "clip", samplers, channels)
