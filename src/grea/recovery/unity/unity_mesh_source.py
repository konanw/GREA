"""Read Unity/Tuanjie skinned meshes and their materials from resource packages, ready for glTF attachment.

This is the engine-specific companion to the pure mapping in :mod:`grea.recovery.unity.unity_mesh`.
It decodes the skinned meshes of one package at a time, so a large source is never held in memory. A
``Mesh`` carries its own bind poses and bone-name hashes, so it can be skinned to the rig on its own; a
package's meshes are gathered two ways:

* through a ``SkinnedMeshRenderer`` -- which also names the mesh's materials -- when the package has one, and
* as standalone ``Mesh`` objects, for a package that holds the geometry but binds it elsewhere. A renderer in
  another bundle of the same directory that uses the mesh then supplies the materials. When several bundles do,
  they are variants of one model: the first by name is taken, and the number of them is kept.

The two kinds are returned apart. A package that draws a mesh of its own can still hold others that nothing draws,
an older version of the same body for example, and those must not be put on top of it.

Meshes, materials and textures in other bundles are found through :mod:`grea.recovery.unity.unity_bundle_set`.
This module reads and decodes only: turning the result into glTF nodes and the final ``skinJoints`` (which need the
rig's node index) stays with the caller and the pure mapping; it writes no glTF and makes no coordinate change.
"""
from grea.recovery.unity import unity_materials
from grea.recovery.unity.unity_bundle_set import BundleSet, MissingReference, cab_name, quiet
from grea.recovery.unity.unity_mesh import decode_mesh

MESH_RENDERER = "SkinnedMeshRenderer"
MESH = "Mesh"
# Why a part of a mesh has no texture. The first four are how the source is made; the others are losses.
NO_RENDERER, NO_MATERIAL, NO_MAIN_TEXTURE = "noRenderer", "emptyMaterial", "noMainTexture"
MISSING, MATERIAL_FAILED, TEXTURE_FAILED = "missingReference", "materialFailed", "textureFailed"
# Why a mesh was not attached: nothing in the package draws it, its bones are another skeleton's, or it is unusable.
# Two more for renderers: on an object that is switched off while others are drawn, or a glow over the body.
UNUSED, OTHER_SKELETON, FAILED = "unused", "otherSkeleton", "failed"
INACTIVE, EFFECT_LAYER = "inactive", "effectLayer"
REASONS = (NO_RENDERER, NO_MATERIAL, NO_MAIN_TEXTURE, MISSING, MATERIAL_FAILED, TEXTURE_FAILED)


def _reason(error, mesh_name=""):
    return (mesh_name + ": " if mesh_name else "") + type(error).__name__ + ": " + str(error)[:160]


def _part(**known):
    return dict(dict(material=None, materialSource=None, property=None, texture=None, textureSource=None, alphaMode=None,
                     alphaCutoff=None, tiling=None, tint=None, reason=None, detail=None), **known)


class MeshReader:
    """Reads the skinned meshes of one package on request, following references through the whole source.

    ``entries`` is ``[(absolute_path, relative_name)]``, every bundle of the source, and ``images`` an
    ``unity_image_files.ImageFiles``. Calling the reader with a relative name returns ``{"meshes": [spec, ...],
    "standalone": [spec, ...], "unresolved": [reason, ...]}``: the meshes the package's own renderers draw, and those it
    only holds. A spec carries ``name``, ``decoded`` (see :func:`decode_mesh`), ``bind_poses``,
    ``bone_name_hashes``, ``key`` (which mesh it is), ``active``, ``source`` (the bundle the mesh is in), ``renderer_source`` (the bundle its materials were
    taken from, or None), ``variants`` (how many bundles offered materials for a standalone mesh) and ``parts``: a
    callable that reads the materials, writes their textures and describes every sub-mesh, so that a mesh the caller
    leaves off costs no texture. A mesh that cannot be read is listed under ``unresolved``, or, when it is a standalone
    one, comes as ``{"name", "error"}``, because it only matters if it is needed. The others still come back.
    """

    def __init__(self, entries, images, index=None):
        self.bundles = BundleSet(entries, index)
        self._images = images
        self._users, self._shaders = {}, {}

    def __call__(self, relative):
        specs, standalone, unresolved, seen = [], [], [], set()
        found = dict(meshes=specs, standalone=standalone, unresolved=unresolved)
        if relative not in self.bundles.paths:
            return found
        with quiet():
            package = self.bundles.open(relative)
            objects = [reader for member in package.members for reader in member.objects.values()]
            # Renderer-bound meshes first, so the mesh is carried with its materials.
            for reader in (r for r in objects if r.type.name == MESH_RENDERER):
                try:
                    renderer = reader.read()
                    if not renderer.m_Mesh:
                        continue  # a renderer that was left without a mesh has nothing to attach
                    target = package.follow(reader.assets_file, renderer.m_Mesh)
                    seen.add((id(target.assets_file), target.path_id))
                    spec = self._spec(package, relative, target, renderer, relative)
                except Exception as error:  # noqa: BLE001 - one unreadable mesh is reported, not fatal
                    unresolved.append(_reason(error))
                    continue
                if spec is not None:
                    specs.append(spec)
            # Meshes the package holds but none of its renderers draws: a base package's geometry, or leftovers.
            for reader in (r for r in objects if r.type.name == MESH):
                if (id(reader.assets_file), reader.path_id) in seen:
                    continue
                try:
                    spec = self._spec(package, relative, reader, None, None)
                except Exception as error:  # noqa: BLE001
                    spec = dict(name=self._name(reader), error=_reason(error))
                if spec is not None:
                    standalone.append(spec)
        return found

    def of_rig(self, rig):
        """As calling the reader, for the renderers of a prefab's rig, see ``unity_prefab_rig.PrefabRigs``.

        The renderer lists its bones as nodes, so the rig is matched through them and not through the names the mesh
        was made with. Each spec also carries ``active``.
        """
        specs, unresolved = [], []
        with quiet():
            package = self.bundles.open(rig["source"])
            file = next(member for member in package.members if member.name == rig["file"])
            for drawn in rig["renderers"]:
                try:
                    renderer = file.objects[drawn["path_id"]].read()
                    if not renderer.m_Mesh:
                        continue
                    spec = self._spec(package, rig["source"], package.follow(file, renderer.m_Mesh), renderer, rig["source"],
                                      bones=drawn["bones"])
                except Exception as error:  # noqa: BLE001 - one unreadable mesh is reported, not fatal
                    unresolved.append(_reason(error))
                    continue
                if spec is not None:
                    specs.append(dict(spec, active=drawn["active"]))
        return dict(meshes=specs, standalone=[], unresolved=unresolved)

    @staticmethod
    def _name(reader):
        try:
            return reader.peek_name() or ""
        except Exception:  # noqa: BLE001 - damaged before its name
            return ""

    def _spec(self, package, relative, reader, renderer, renderer_source, bones=()):
        """One decoded mesh as plain data, or ``None`` when it holds no geometry or has no bones to skin by."""
        mesh = reader.read()
        hashes = [int(value) for value in (mesh.m_BoneNameHashes or [])]
        if bones and len(bones) == len(mesh.m_BindPose or []):
            hashes = list(bones)
        if not hashes:
            return None  # not a skinned mesh -- a static prop mesh is not attached to the rig
        decoded = decode_mesh(mesh)
        if decoded is None:
            return None
        spec = dict(key=(cab_name(reader.assets_file.name), reader.path_id), active=True,
                    name=mesh.m_Name or relative.rsplit("/", 1)[-1], decoded=decoded, bind_poses=list(mesh.m_BindPose or []),
                    bone_name_hashes=hashes, source=package.source(reader), renderer_source=renderer_source, variants=0)

        def parts():
            with quiet():
                user = renderer
                if user is None:
                    user, spec["renderer_source"], spec["variants"] = self._variant(package, relative, reader)
                return self._parts(package, user, len(decoded["submeshes"]))

        spec["parts"] = parts
        return spec

    def _variant(self, package, relative, mesh):
        """``(renderer, bundle, number of bundles)`` of the first neighbour that draws a standalone mesh."""
        users = self._directory_users(relative).get((cab_name(mesh.assets_file.name), mesh.path_id), {})
        for source, (file_name, path_id) in users.items():
            try:
                file = next(member for member in package.load(source) if member.name == file_name)
                return file.objects[path_id].read(), source, len(users)
            except Exception:  # noqa: BLE001 - the next variant may still be readable
                continue
        return None, None, len(users)

    def _directory_users(self, relative):
        """``{(file, mesh path id): {bundle: (its file, renderer path id)}}`` of the renderers in a package's directory
        that draw a mesh of another bundle, bundles in order of name. Built once, when a package first needs it."""
        directory = self.bundles.paths[relative].parent
        if directory not in self._users:
            users = self._users[directory] = {}
            for source in sorted([relative, *self.bundles.neighbours(relative)]):
                try:
                    readers = [reader for member in self.bundles.open(source).members
                               for _, reader in sorted(member.objects.items()) if reader.type.name == MESH_RENDERER]
                except Exception:  # noqa: BLE001 - its own export reports it
                    continue
                for reader in readers:
                    try:
                        mesh, externals = reader.read().m_Mesh, reader.assets_file.externals
                    except Exception:  # noqa: BLE001
                        continue
                    if mesh and 0 < mesh.m_FileID <= len(externals):
                        key = cab_name(externals[mesh.m_FileID - 1].path), mesh.m_PathID
                        users.setdefault(key, {}).setdefault(source, (reader.assets_file.name, reader.path_id))
        return self._users[directory]

    def _parts(self, package, renderer, count):
        """One description for each of ``count`` sub-meshes: Unity gives sub-mesh ``i`` the material ``i``."""
        if renderer is None:
            return [_part(reason=NO_RENDERER) for _ in range(count)]
        pointers, file = list(renderer.m_Materials or []), renderer.object_reader.assets_file
        return [self._describe(package, file, pointers[i]) if i < len(pointers) and pointers[i] else _part(reason=NO_MATERIAL)
                for i in range(count)]

    def _describe(self, package, file, pointer):
        try:
            reader = package.follow(file, pointer)
            material = reader.read()
        except MissingReference as error:
            return _part(reason=MISSING, detail="material: " + str(error))
        except Exception as error:  # noqa: BLE001 - one bad material must not lose the mesh
            return _part(reason=MATERIAL_FAILED, detail=_reason(error))
        part = _part(material=material.m_Name or "material", materialSource=package.source(reader))
        try:
            part["alphaMode"] = unity_materials.alpha_mode(material, lambda: self._shader(package, reader, material)) or "OPAQUE"
            part["alphaCutoff"] = unity_materials.alpha_cutoff(material) if part["alphaMode"] == "MASK" else None
            found = unity_materials.main_texture(material.m_SavedProperties)
            if found is None:
                return dict(part, reason=NO_MAIN_TEXTURE)
            part["property"], entry = found
            part["tint"] = unity_materials.tint(material.m_SavedProperties, part["property"])
        except Exception as error:  # noqa: BLE001
            return dict(part, reason=MATERIAL_FAILED, detail=_reason(error))
        try:
            texture = package.follow(reader.assets_file, entry.m_Texture)
            part["textureSource"] = package.source(texture)
            part["texture"] = self._images.write(texture, part["textureSource"])
            part["tiling"] = unity_materials.tiling(entry)
        except MissingReference as error:
            return dict(part, reason=MISSING, detail="texture: " + str(error))
        except Exception as error:  # noqa: BLE001
            return dict(part, reason=TEXTURE_FAILED, detail=str(error)[:200])
        return part

    def _shader(self, package, reader, material):
        """What the material's shader declares, or None when it is not in the source. Shaders are large; each is read once."""
        try:
            shader = package.follow(reader.assets_file, material.m_Shader)
            key = package.source(shader), shader.assets_file.name, shader.path_id
            if key not in self._shaders:
                self._shaders[key] = None
                self._shaders[key] = unity_materials.shader_tags(shader.read())
            return self._shaders[key]
        except Exception:  # noqa: BLE001 - most shaders are built into the game; the material's own signs then decide
            return None
