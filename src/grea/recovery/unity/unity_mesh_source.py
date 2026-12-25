"""Read Unity/Tuanjie skinned meshes from resource packages, ready for glTF attachment.

This is the engine-specific companion to the pure mapping in :mod:`grea.recovery.unity.unity_mesh`.
It loads the packages and decodes the skinned meshes of each one, keyed by the package's relative path. A
``Mesh`` carries its own bind poses and bone-name hashes, so it can be skinned to the rig on its own; a
package's meshes are gathered two ways and de-duplicated by mesh:

* through a ``SkinnedMeshRenderer`` -- which also names the mesh's materials -- when the package has one, and
* as standalone ``Mesh`` objects, for a package that holds the geometry but binds it elsewhere (a base package
  whose meshes are referenced by separate variant packages that carry only the renderers and materials).

A mesh that a renderer references in a sibling bundle resolves because a directory's bundles are loaded into
one environment. Materials that live only in such variant packages are not matched back here yet, so a
standalone mesh is attached without a material. This module reads and decodes only: turning the result into
glTF nodes and the final ``skinJoints`` (which need the rig's node index) stays with the caller and the pure
mapping, it writes no glTF and makes no coordinate change, and textures are not exported.
"""
from collections import defaultdict
from pathlib import Path

from grea.recovery.unity import unity_67_source
from grea.recovery.unity.unity_mesh import decode_mesh

MESH_RENDERER = "SkinnedMeshRenderer"
MESH = "Mesh"


def _bytes(path):
    data = Path(path).read_bytes()
    # A Tuanjie 6.7 bundle is rewritten into the formats the reader knows, exactly as the single-file loader does.
    if unity_67_source.may_need_rewrite(data[:256]):
        return unity_67_source.rewrite(data)
    return data


def _materials(renderer):
    """``([(name, image_uri, alpha)], [slot, ...])`` for a renderer: one material spec per material it uses and
    the material index of each sub-mesh in order. Textures are not exported, so the image uri is always ``None``."""
    specs, slots = [], []
    for pointer in getattr(renderer, "m_Materials", None) or []:
        name = "material"
        try:
            name = getattr(pointer.read(), "m_Name", "") or "material"
        except Exception:  # noqa: BLE001 - a missing material must not lose the mesh
            pass
        slots.append(len(specs))
        specs.append((name, None, None))
    return specs, slots


def _spec(mesh, fallback_name, materials, slots):
    """One decoded mesh as plain data, or ``None`` when it holds no geometry or has no bones to skin by."""
    decoded = decode_mesh(mesh)
    if decoded is None:
        return None
    hashes = [int(h) for h in (getattr(mesh, "m_BoneNameHashes", None) or [])]
    if not hashes:
        return None  # not a skinned mesh -- a static prop mesh is not attached to the rig
    return dict(
        name=getattr(mesh, "m_Name", "") or fallback_name,
        decoded=decoded,
        bind_poses=list(getattr(mesh, "m_BindPose", None) or []),
        bone_name_hashes=hashes,
        materials=materials,
        material_slots=slots,
    )


def _mesh_path_id(mesh):
    reader = getattr(mesh, "object_reader", None)
    return getattr(reader, "path_id", None)


def read_meshes_by_source(entries):
    """Decode skinned meshes from packages, grouped by the package's relative path.

    ``entries`` is ``[(absolute_path, relative_name)]``. Returns ``{relative_name: {"meshes": [spec, ...],
    "unresolved": [reason, ...]}}``; a spec carries ``name``, ``decoded`` (see :func:`decode_mesh`),
    ``bind_poses``, ``bone_name_hashes``, ``materials`` and ``material_slots``. Only packages that hold a
    renderer or a skinned mesh appear. Files are grouped by directory and each group is loaded into one
    environment, so a renderer whose mesh lives in a sibling bundle resolves; a renderer whose mesh still
    cannot be read is listed under ``unresolved`` rather than dropped silently.
    """
    import UnityPy

    by_directory = defaultdict(list)
    for absolute, relative in entries:
        by_directory[str(Path(absolute).parent)].append((absolute, relative))

    result = {}
    for group in by_directory.values():
        environment = UnityPy.Environment()
        serialized_to_source = {}
        for absolute, relative in group:
            try:
                bundle = environment.load_file(_bytes(absolute), name=str(absolute))
            except Exception:  # noqa: BLE001 - an unreadable sibling is the animation path's concern, not this one
                continue
            members = getattr(bundle, "files", None)
            for name in (members.keys() if members else ()):
                serialized_to_source[name] = relative

        renderers, meshes = defaultdict(list), defaultdict(list)
        for reader in environment.objects:
            relative = serialized_to_source.get(getattr(reader.assets_file, "name", None))
            if relative is None:
                continue
            if reader.type.name == MESH_RENDERER:
                renderers[relative].append(reader)
            elif reader.type.name == MESH:
                meshes[relative].append(reader)

        for relative in set(renderers) | set(meshes):
            specs, unresolved, seen = [], [], set()
            # Renderer-bound meshes first, so the mesh is carried with its materials.
            for reader in renderers[relative]:
                try:
                    renderer = reader.read()
                    mesh = renderer.m_Mesh.read()
                    spec = _spec(mesh, relative.rsplit("/", 1)[-1], *_materials(renderer))
                except Exception as error:  # noqa: BLE001 - an unresolved external mesh is reported, not fatal
                    unresolved.append(type(error).__name__ + ": " + str(error)[:120])
                    continue
                seen.add(_mesh_path_id(mesh))
                if spec is not None:
                    specs.append(spec)
            # Standalone meshes the package holds but no local renderer bound (a base package's geometry).
            for reader in meshes[relative]:
                if reader.path_id in seen:
                    continue
                try:
                    spec = _spec(reader.read(), relative.rsplit("/", 1)[-1], [], [])
                except Exception as error:  # noqa: BLE001
                    unresolved.append(type(error).__name__ + ": " + str(error)[:120])
                    continue
                if spec is not None:
                    specs.append(spec)
            result[relative] = dict(meshes=specs, unresolved=unresolved)
    return result
