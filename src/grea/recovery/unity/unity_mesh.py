"""Attach a Unity/Tuanjie ``SkinnedMeshRenderer`` mesh to its rig for glTF export.

A ``Mesh`` is decoded with UnityPy's ``MeshHandler``, which unpacks the vertex and
skin streams, the compressed-mesh case included (where ``m_VertexCount`` is 0 in the
type tree and the real count comes from the decoded vertices). The decoded arrays are
then mapped onto the engine-neutral ``character`` mesh description the shared glTF
writer consumes: per-vertex positions, normals and UVs, triangle indices, ``JOINTS``/
``WEIGHTS`` and inverse bind matrices, plus a ``skinJoints`` node list that ties each of
the mesh's bones to a rig node by its CRC-32 path hash (``m_BoneNameHashes``).

Unity is left-handed and glTF right-handed, so -- exactly as the skeleton is converted
in ``unity_animation`` -- positions and normals negate X, the texture V is flipped,
triangle winding is reversed, and a bind matrix ``M`` becomes ``F·M·F`` with
``F = diag(-1, 1, 1, 1)`` (equivalently ``N[r][c] = s[r]·s[c]·M[r][c]``). All four were
pinned against reference exports. A mesh whose bones mostly do not match the rig -- a
different character sharing the package -- is dropped rather than mis-skinned.

This module only decodes and maps; it does not read packages, resolve external mesh
references, pick materials or assemble the final glTF. Those sit in the caller, so the
mapping here stays a pure function over plain lists and is simple to test. The glTF
writing is the shared engine-neutral writer's job -- this module writes no glTF itself.
"""

# Basis change that turns Unity's left-handed frame into glTF's right-handed one: negate X.
_SIGN = (-1.0, 1.0, 1.0, 1.0)


def convert_position(vertex):
    """Unity ``(x, y, z)`` to glTF: negate X."""
    return [-vertex[0], vertex[1], vertex[2]]


def convert_normal(normal):
    """Unity normal to glTF: negate X (a direction, so no renormalisation needed)."""
    return [-normal[0], normal[1], normal[2]]


def convert_uv(uv):
    """Unity UV (origin bottom-left) to glTF (origin top-left): flip V."""
    return [uv[0], 1.0 - uv[1]]


def _cell(e, row, col):
    """One ``e<row><col>`` of a bind-pose matrix, from a type-tree dict or a UnityPy ``Matrix4x4f``."""
    key = "e%d%d" % (row, col)
    return e[key] if isinstance(e, dict) else getattr(e, key)


def convert_bind_pose(e):
    """A bind-pose matrix (``e00..e33``, row-major, Unity column-vector ``M·v``; a type-tree dict or a
    UnityPy ``Matrix4x4f``) to a glTF inverse-bind matrix: ``N = F·M·F`` with ``F = diag(-1, 1, 1, 1)``,
    returned as the 16 floats glTF stores column-major."""
    out = []
    for col in range(4):
        for row in range(4):
            out.append(_SIGN[row] * _SIGN[col] * _cell(e, row, col))
    return out


def _flatten_submeshes(submeshes):
    """Reverse each triangle's winding (X was negated) and lay the sub-meshes out as one
    index list with a ``(start, length)`` span per sub-mesh."""
    flat, spans = [], []
    for triangles in submeshes:
        start = len(flat)
        for a, b, c in triangles:
            flat.extend((c, b, a))
        spans.append((start, len(flat) - start))
    return flat, spans


def sanitize_skin(joints, weights):
    """Make one vertex's four ``(joint, weight)`` pairs valid for glTF.

    The decoder can leave a negative or junk weight on a bone a vertex does not really use
    (seen as a lone ``-27`` where the slot should be empty). glTF wants non-negative weights
    that sum to one, so negatives are clamped to zero, the weights renormalised, and any slot
    whose weight is now zero is pointed at joint 0 (the convention for an unused slot)."""
    clamped = [w if w > 0 else 0.0 for w in weights]
    total = sum(clamped)
    if total > 1e-9:
        clamped = [w / total for w in clamped]
    joints = [j if w > 0 else 0 for j, w in zip(joints, clamped)]
    return tuple(joints), tuple(clamped)


def map_skin_joints(bone_name_hashes, hash_to_node):
    """``skinJoints`` (a rig node per mesh bone) and how many bones found a node.

    ``JOINTS_0`` keep the mesh's own 0-based bone indices, so ``skinJoints[i]`` is the rig
    node for mesh bone ``i``; a bone with no matching node falls back to node 0 (it should
    carry ~0 weight on any kept mesh, and a mesh with many such bones is dropped upstream)."""
    joints = [hash_to_node.get(h) for h in bone_name_hashes]
    matched = sum(1 for node in joints if node is not None)
    return [node if node is not None else 0 for node in joints], matched


def mesh_entry(name, decoded, bind_poses, bone_name_hashes, hash_to_node, *,
               material_slots=None, min_bound_fraction=0.5):
    """Build one ``character`` mesh entry, or ``None`` to drop a mostly-unbound mesh.

    ``decoded`` is :func:`decode_mesh`'s output. ``bind_poses`` and ``bone_name_hashes`` come
    from the ``Mesh`` type tree (``m_BindPose`` / ``m_BoneNameHashes``); ``hash_to_node`` maps a
    CRC-32 path hash to a rig node index. ``material_slots`` gives a character-level material
    index per sub-mesh (``None`` for an unbound sub-mesh). A mesh whose bones match the rig in
    fewer than ``min_bound_fraction`` of cases is a different character's mesh and returns
    ``None``."""
    total = len(bone_name_hashes)
    if total == 0 or not decoded.get("vertices"):
        return None
    skin_joints, matched = map_skin_joints(bone_name_hashes, hash_to_node)
    if matched / total < min_bound_fraction:
        return None

    flat, spans = _flatten_submeshes(decoded["submeshes"])
    slots = material_slots or []
    primitives = [(start, length, slots[i] if i < len(slots) else None)
                  for i, (start, length) in enumerate(spans)]

    joints, weights = [], []
    for raw_joints, raw_weights in zip(decoded["bone_indices"], decoded["bone_weights"]):
        j, w = sanitize_skin(raw_joints, raw_weights)
        joints.append(j)
        weights.append(w)

    entry = dict(
        name=name,
        positions=[convert_position(v) for v in decoded["vertices"]],
        indices=flat,
        primitives=primitives,
        skinJoints=skin_joints,
        joints=joints,
        weights=weights,
        inverseBind=[convert_bind_pose(bp) for bp in bind_poses],
    )
    if decoded.get("normals"):
        entry["normals"] = [convert_normal(n) for n in decoded["normals"]]
    if decoded.get("uvs"):
        entry["uvs"] = [convert_uv(uv) for uv in decoded["uvs"]]
    return entry


def decode_mesh(unity_mesh):
    """Decode a UnityPy ``Mesh`` object to plain lists, or ``None`` if it has no geometry.

    ``MeshHandler`` unpacks compressed vertex and skin data and corrects a compressed mesh's
    ``m_VertexCount`` of 0, so an empty result here means the mesh really holds no vertices."""
    from UnityPy.helpers.MeshHelper import MeshHandler

    handler = MeshHandler(unity_mesh)
    handler.process()
    if not handler.m_Vertices or (handler.m_VertexCount or 0) <= 0:
        return None
    return dict(
        vertices=handler.m_Vertices,
        normals=handler.m_Normals,
        uvs=handler.m_UV0,
        submeshes=handler.get_triangles(),
        bone_weights=handler.m_BoneWeights or [],
        bone_indices=handler.m_BoneIndices or [],
        vertex_count=handler.m_VertexCount,
    )
