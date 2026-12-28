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
WEIGHT_STEPS = 31  # a compressed skin stores a weight as a 5-bit number out of this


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


def matrix_of(position, rotation, scale):
    """The four rows of the matrix of a node, in Unity's axes, from the values of a type tree."""
    x, y, z, w = (rotation[axis] for axis in "xyzw")
    turned = ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)), (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
              (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))
    return [[turned[row][column] * scale[axis] for column, axis in enumerate("xyz")] + [position["xyz"[row]]] for row in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def multiply(a, b):
    return [[sum(a[row][k] * b[k][column] for k in range(4)) for column in range(4)] for row in range(4)]


def stand(bind_poses, bone):
    """How a skinned mesh stands in the prefab that draws it, as the 16 floats of a glTF matrix, or None when that is not known.

    The points of a skinned mesh are often stored lying down; only its bones raise it. ``bone`` is ``[index, matrix]`` of one of them. In the
    pose the character was bound in, all bones give the same matrix."""
    if not bone or bone[0] >= len(bind_poses or ()):
        return None
    made = multiply(bone[1], [[_cell(bind_poses[bone[0]], row, column) for column in range(4)] for row in range(4)])
    return convert_bind_pose({"e%d%d" % (row, column): made[row][column] for row in range(4) for column in range(4)})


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

    glTF wants non-negative weights that sum to one. A negative weight can only be damaged data --
    :func:`decode_mesh` has already restored the fourth weight of a compressed skin -- so it is
    clamped to zero, the weights are renormalised, and any slot whose weight is zero is pointed at
    joint 0 (the convention for an unused slot)."""
    # A mesh skinned to fewer than four bones per vertex stores only that many, and with one bone no weight at all.
    joints = [*joints, 0, 0, 0, 0][:4]
    weights = [*(weights or (1.0,)), 0.0, 0.0, 0.0, 0.0][:4]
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
    ``None``. Raises ``ValueError`` when the skin data contradicts itself, which would give an invalid glTF."""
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

    count = len(decoded["vertices"])
    bone_indices = decoded["bone_indices"]
    bone_weights = decoded["bone_weights"] or [None] * len(bone_indices)
    if len(bind_poses) != total:
        raise ValueError("%d bind poses for %d bones" % (len(bind_poses), total))
    if len(bone_indices) != count or len(bone_weights) != count:
        raise ValueError("skin data for %d of %d vertices" % (min(len(bone_indices), len(bone_weights)), count))
    if any(not 0 <= index < count for index in flat):
        raise ValueError("a triangle points at a vertex the mesh does not have")

    joints, weights = [], []
    for raw_joints, raw_weights in zip(bone_indices, bone_weights):
        j, w = sanitize_skin(raw_joints, raw_weights)
        if max(j) >= total or min(j) < 0:
            raise ValueError("a vertex is bound to bone %d of %d" % (max(j), total))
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


def static_entry(name, decoded, material_slots):
    """A ``character`` mesh entry without a skin: the mesh as it is stored, in glTF's axes."""
    flat, spans = _flatten_submeshes(decoded["submeshes"])
    count = len(decoded["vertices"])
    if any(not 0 <= index < count for index in flat):
        raise ValueError("a triangle points at a vertex the mesh does not have")
    entry = dict(name=name, positions=[convert_position(v) for v in decoded["vertices"]], indices=flat,
                 primitives=[(start, length, slot) for (start, length), slot in zip(spans, material_slots, strict=True)])
    if decoded.get("normals"):
        entry["normals"] = [convert_normal(n) for n in decoded["normals"]]
    if decoded.get("uvs"):
        entry["uvs"] = [convert_uv(uv) for uv in decoded["uvs"]]
    return entry


def decode_drawing(unity_mesh):
    """As :func:`decode_mesh`, for a mesh of which some sub-meshes are lines or points: ``submeshes`` is then a list of
    ``(glTF mode, [index, ...])``. The positions are all that is kept besides."""
    from UnityPy.helpers.MeshHelper import MeshHandler

    handler = MeshHandler(unity_mesh)
    handler.process()
    if not handler.m_Vertices or (handler.m_VertexCount or 0) <= 0:
        return None
    size, parts = 2 if handler.m_Use16BitIndices else 4, []
    for part in unity_mesh.m_SubMeshes:
        first = part.firstByte // size
        indices = [index + (part.baseVertex or 0) for index in handler.m_IndexBuffer[first:first + part.indexCount]]
        topology = int(part.topology)
        if topology == 0:
            indices = [indices[i + k] for i in range(0, len(indices) // 3 * 3, 3) for k in (2, 1, 0)]
        elif topology == 2:
            indices = [indices[i + k] for i in range(0, len(indices) // 4 * 4, 4) for k in (2, 1, 0, 3, 2, 0)]
        elif topology not in (3, 4, 5):
            raise ValueError(f"sub-mesh topology {topology} is not exported")
        parts.append(({3: 1, 4: 3, 5: 0}.get(topology, 4), indices))
    return dict(vertices=handler.m_Vertices, submeshes=parts, vertex_count=handler.m_VertexCount)


def drawing_entry(name, decoded, material_slots):
    """The ``character`` mesh entry of :func:`decode_drawing`."""
    flat, primitives = [], []
    for (mode, indices), slot in zip(decoded["submeshes"], material_slots, strict=True):
        if any(not 0 <= index < len(decoded["vertices"]) for index in indices):
            raise ValueError("a line or point uses a vertex the mesh does not have")
        primitives.append((len(flat), len(indices), slot, mode))
        flat.extend(indices)
    return dict(name=name, positions=[convert_position(v) for v in decoded["vertices"]], indices=flat, primitives=primitives)


def restore_fourth_weights(bone_weights):
    """The weights of a compressed skin with the fourth one of each vertex as the mesh means it.

    A compressed skin stores up to three weights per vertex in 31sts and leaves the fourth to be worked out as
    what is missing to one. UnityPy 1.25.4 does that as ``1 - sum`` on the 31sts instead of ``(31 - sum) / 31``,
    so 15, 9 and 3 give -26 rather than 4/31. Only a value that is exactly this mistake is replaced: an unused
    fourth slot stays empty, and a reader that has the sum right is left alone."""
    restored = []
    for weights in bone_weights:
        stored = round(sum(weights[:3]) * WEIGHT_STEPS)
        if stored < WEIGHT_STEPS and weights[3] == 1 - stored:
            weights = (*weights[:3], (WEIGHT_STEPS - stored) / WEIGHT_STEPS)
        restored.append(weights)
    return restored


def decode_mesh(unity_mesh):
    """Decode a UnityPy ``Mesh`` object to plain lists, or ``None`` if it has no geometry.

    ``MeshHandler`` unpacks compressed vertex and skin data and corrects a compressed mesh's
    ``m_VertexCount`` of 0, so an empty result here means the mesh really holds no vertices.
    Only the weights of a compressed skin need :func:`restore_fourth_weights`."""
    from UnityPy.helpers.MeshHelper import MeshHandler

    handler = MeshHandler(unity_mesh)
    handler.process()
    if not handler.m_Vertices or (handler.m_VertexCount or 0) <= 0:
        return None
    bone_weights = handler.m_BoneWeights or []
    compressed = getattr(unity_mesh, "m_CompressedMesh", None)
    if compressed is not None and compressed.m_Weights.m_NumItems > 0:
        bone_weights = restore_fourth_weights(bone_weights)
    return dict(
        vertices=handler.m_Vertices,
        normals=handler.m_Normals,
        uvs=handler.m_UV0,
        submeshes=handler.get_triangles(),
        bone_weights=bone_weights,
        bone_indices=handler.m_BoneIndices or [],
        vertex_count=handler.m_VertexCount,
    )
