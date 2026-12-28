"""Turn LayaAir per-vertex skin weights into global glTF JOINTS_0 / WEIGHTS_0.

A vertex's BLENDINDICES are numbered **within its SUBMESH segment**, so each
segment carries a bone map from its local index to the mesh's global bone index
(``_bones`` / the bind-pose order). The map must be applied before the joints mean
anything globally.

Baked meshes are the exception: their segment map is a placeholder ``[1, 2, 3]``
and the vertices already hold global indices — remapping those would scramble the
skeleton, so they are left alone.
"""

_PLACEHOLDER = [1, 2, 3]


def global_joints(mesh, *, baked=False):
    """Return ``(joints, weights)`` as lists of 4-tuples, remapped to global bones.

    ``joints`` are clamped to the bone count; components with zero weight are set to
    joint 0. ``baked`` (a SimpleSkinnedMeshRenderer) skips remapping entirely.
    """
    indices = mesh["attributes"].get("BLENDINDICES") or mesh["attributes"].get("BLENDINDICES0")
    raw_weights = mesh["attributes"].get("BLENDWEIGHT") or mesh["attributes"].get("BLENDWEIGHT0")
    if indices is None or raw_weights is None:
        raise ValueError("mesh has no BLENDINDICES/BLENDWEIGHT to skin")

    weights = []
    for weight in raw_weights:
        total = sum(weight)
        weights.append(tuple(w / total for w in weight) if total > 1e-9 else tuple(weight))
    joints = [list(j) for j in indices]
    bone_count = max(len(mesh["bones"]), 1)

    if not baked:
        done = [False] * len(joints)
        segments = [segment for block in mesh.get("submeshes", []) for segment in block]
        for start, length, bone_map in segments:
            if not bone_map or bone_map == _PLACEHOLDER:
                continue
            vertices = sorted({i for i in mesh["indices"][start : start + length] if not done[i]})
            if not vertices:
                continue
            reach = max(
                (joints[v][k] for v in vertices for k in range(4) if weights[v][k] > 0),
                default=0,
            )
            if reach >= len(bone_map):
                continue  # indices already exceed the local map, i.e. already global
            for v in vertices:
                joints[v] = [bone_map[min(j, len(bone_map) - 1)] for j in joints[v]]
                done[v] = True

    result = []
    for joint, weight in zip(joints, weights):
        result.append(tuple(min(j, bone_count - 1) if w > 0 else 0 for j, w in zip(joint, weight)))
    return result, [tuple(w) for w in weights]
