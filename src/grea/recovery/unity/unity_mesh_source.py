"""Read Unity/Tuanjie skinned meshes from resource packages, ready for glTF attachment.

This is the engine-specific companion to the pure mapping in :mod:`grea.recovery.unity.unity_mesh`.
It decodes the skinned meshes of one package at a time, so a large directory is never held in memory. A
``Mesh`` carries its own bind poses and bone-name hashes, so it can be skinned to the rig on its own; a
package's meshes are gathered two ways and de-duplicated by mesh:

* through a ``SkinnedMeshRenderer`` -- which also names the mesh's materials -- when the package has one, and
* as standalone ``Mesh`` objects, for a package that holds the geometry but binds it elsewhere (a base package
  whose meshes are referenced by separate variant packages that carry only the renderers and materials).

A mesh that a renderer references in another bundle of the same directory resolves: that bundle is found by the
name of the serialized file inside it and loaded next to the package. Materials that live only in such variant packages are not matched back here yet, so a
standalone mesh is attached without a material. This module reads and decodes only: turning the result into
glTF nodes and the final ``skinJoints`` (which need the rig's node index) stays with the caller and the pure
mapping, it writes no glTF and makes no coordinate change, and textures are not exported.
"""
import contextlib
import os
import sys
from pathlib import Path

from grea.recovery.unity import unity_67_source, unity_tuanjie
from grea.recovery.unity.unity_mesh import decode_mesh
from grea.recovery.unity.unity_source_formats import REVISION_VARIABLE, _assume_revision, _members

MESH_RENDERER = "SkinnedMeshRenderer"
MESH = "Mesh"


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


def _cab(path):
    """The name a bundle member is referenced by: the last part of ``archive:/CAB-x/CAB-x``, in lower case."""
    return path.replace("\\", "/").rsplit("/", 1)[-1].lower()


def _reason(error, mesh_name=""):
    return (mesh_name + ": " if mesh_name else "") + type(error).__name__ + ": " + str(error)[:160]


class MeshReader:
    """Reads the skinned meshes of one package on request, following references into its directory.

    ``entries`` is ``[(absolute_path, relative_name)]``, every bundle of the source. Calling the reader with a
    relative name returns ``{"meshes": [spec, ...], "unresolved": [reason, ...]}``; a spec carries ``name``,
    ``decoded`` (see :func:`decode_mesh`), ``bind_poses``, ``bone_name_hashes``, ``materials`` and
    ``material_slots``. A mesh that cannot be read is listed under ``unresolved`` and the others still come back.
    """

    def __init__(self, entries):
        self._paths = {relative: Path(absolute) for absolute, relative in entries}
        self._indexes = {}

    @staticmethod
    @contextlib.contextmanager
    def _quiet():
        # UnityPy prints parse failures; keep them off a command's JSON output, as the source loader does.
        with contextlib.redirect_stdout(sys.stderr), _assume_revision(os.environ.get(REVISION_VARIABLE)):
            yield

    @staticmethod
    def _load(environment, path):
        """The serialized files of one bundle, read into ``environment`` in the formats the reader knows."""
        data = unity_67_source.rewrite(unity_tuanjie.normalize(path.read_bytes()))
        return list(_members(environment.load_file(data, name=str(path))))

    @staticmethod
    def _environment():
        import UnityPy

        # Without a path UnityPy searches the working directory for every reference it cannot resolve.
        return UnityPy.Environment(path="")

    def _index(self, directory):
        """``{serialized file name: bundle path}`` for one directory, built when a reference first needs it."""
        if directory not in self._indexes:
            index = self._indexes[directory] = {}
            for path in self._paths.values():
                if path.parent != directory:
                    continue
                try:
                    for member in self._load(self._environment(), path):
                        index.setdefault(_cab(member.name), path)
                except Exception:  # noqa: BLE001 - an unreadable neighbour is reported by the animation path
                    continue
        return self._indexes[directory]

    def _load_referenced(self, environment, path, own, renderer):
        """Load the bundles that hold a renderer's mesh and materials, when they are not in the package itself."""
        file = renderer.object_reader.assets_file
        loaded = {_cab(member.name) for member in own}
        for pointer in [renderer.m_Mesh, *(renderer.m_Materials or [])]:
            if not pointer or not 0 < pointer.m_FileID <= len(file.externals):
                continue
            name = _cab(file.externals[pointer.m_FileID - 1].path)
            if name in loaded or environment.get_cab(name) is not None:
                continue
            target = self._index(path.parent).get(name)
            if target is not None:
                self._load(environment, target)

    def __call__(self, relative):
        path = self._paths.get(relative)
        specs, unresolved, seen = [], [], set()
        if path is None:
            return dict(meshes=specs, unresolved=unresolved)
        fallback = relative.rsplit("/", 1)[-1]
        with self._quiet():
            environment = self._environment()
            own = self._load(environment, path)
            objects = [reader for member in own for reader in member.objects.values()]
            # Renderer-bound meshes first, so the mesh is carried with its materials.
            for reader in (r for r in objects if r.type.name == MESH_RENDERER):
                try:
                    renderer = reader.read()
                    if not renderer.m_Mesh:
                        continue  # a renderer that was left without a mesh has nothing to attach
                    self._load_referenced(environment, path, own, renderer)
                    target = renderer.m_Mesh.deref()
                    seen.add((target.assets_file.name, target.path_id))
                    spec = _spec(target.read(), fallback, *_materials(renderer))
                except Exception as error:  # noqa: BLE001 - one unreadable mesh is reported, not fatal
                    unresolved.append(_reason(error))
                    continue
                if spec is not None:
                    specs.append(spec)
            # Standalone meshes the package holds but no local renderer bound (a base package's geometry).
            for reader in (r for r in objects if r.type.name == MESH):
                if (reader.assets_file.name, reader.path_id) in seen:
                    continue
                name = ""
                try:
                    mesh = reader.read()
                    name = getattr(mesh, "m_Name", "")
                    spec = _spec(mesh, fallback, [], [])
                except Exception as error:  # noqa: BLE001
                    unresolved.append(_reason(error, name))
                    continue
                if spec is not None:
                    specs.append(spec)
        return dict(meshes=specs, unresolved=unresolved)
