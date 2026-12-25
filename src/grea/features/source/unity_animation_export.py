"""Export skeletal animation from Unity/Tuanjie resource packages as glTF-binary with their rig."""

import argparse
from pathlib import Path

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

WANTED = ("AnimationClip", "Avatar")
CONTAINER = (b"UnityFS\0", b"UnityWeb\0", b"UnityRaw\0", b"TuanjieWebData1.0\0", b"UnityWebData1.0\0")
BUNDLE_SUFFIXES = (".ab", ".bundle", ".unity3d")


def _named(paths, base):
    """``[(path, name in the report)]`` of the files below ``base``, named and ordered alike on every platform.

    Windows writes paths with backslashes and sorts them without regard to case. The order decides which of two
    textures with one name keeps it, so both are taken from the plain parts of the path.
    """
    return sorted(((path, path.relative_to(base).as_posix()) for path in paths), key=lambda row: row[1].split("/"))


def _container(path):
    """``(is a whole container, why not)`` for a file that yielded no clip or Avatar.

    A validated Tuanjie prefix counts as a standard container, because the loader reads it like one. A UnityFS
    signature whose recorded size does not match the file is a cut or padded bundle; ``(False, None)`` is a file
    that is no bundle at all.
    """
    from grea.recovery.unity import unity_tuanjie

    data = path.read_bytes()
    if unity_tuanjie.prefix_length(data) is not None:
        return True, None
    head = data[:unity_tuanjie.WINDOW]
    if head.startswith(unity_tuanjie.SIGNATURE) or unity_tuanjie.looks_prefixed(head):
        return False, "UnityFS signature found but its recorded size does not match the file (cut off, or with extra bytes)"
    return head.startswith(CONTAINER), None


def _read_source(path):
    """``[(type name, type tree)]`` for the AnimationClip and Avatar objects in one Unity source file."""
    from grea.recovery.unity import unity_tuanjie
    from grea.recovery.unity.unity_source_formats import load as load_unity_source

    data = Path(path).read_bytes()
    objects = load_unity_source(data).objects
    if not objects and unity_tuanjie.prefix_length(data) is not None:
        # UnityPy prints a parse error and returns nothing; without this a damaged bundle would pass as an empty one.
        raise ValueError("the bundle is complete but none of its objects could be read")
    rows = []
    for obj in objects:
        if obj.type.name in WANTED:
            rows.append((obj.type.name, obj.read_typetree()))
    return rows


def _mesh_provider(read_meshes):
    """A callback for :func:`export_bundles`: attach each package's skinned meshes, resolved against the rig.

    ``read_meshes`` returns one package's decoded meshes, see ``unity_mesh_source.MeshReader``. For a package
    ``name`` the returned callback finalises them against the rig's ``index`` (hash -> node), merges their
    materials, and reports one row per mesh (whether it was attached, or why not, and what each of its sub-meshes
    is coloured with) plus one row per mesh that could not be read or used. Meshes the package holds but does not
    draw are attached only when none of those it draws was.
    """
    from urllib.parse import quote

    from grea.recovery.unity.unity_materials import texture_transform
    from grea.recovery.unity.unity_mesh import mesh_entry
    from grea.recovery.unity.unity_mesh_source import FAILED, OTHER_SKELETON, UNUSED

    def material(name, part):
        """The shared writer's material of one sub-mesh; the texture path is relative to the package's .glb."""
        uri = part["texture"] and "../" * name.count("/") + quote(part["texture"])
        return (part["material"], uri, None if part["alphaMode"] == "OPAQUE" else part["alphaMode"],
                texture_transform(part["tiling"]) if part["tiling"] else None)

    def provider(name, index):
        data = dict(dict(meshes=[], standalone=[], unresolved=[]), **(read_meshes(name) or {}))
        entries, materials, rows = [], [], []
        unresolved = [dict(source=name, reason=reason) for reason in data["unresolved"]]

        def row(spec, reason, parts=()):
            hashes = spec.get("bone_name_hashes", ())
            rows.append(dict(source=name, name=spec["name"], vertices=len(spec.get("decoded", {}).get("vertices") or []),
                             bones=len(hashes), matchedBones=sum(1 for h in hashes if h in index), attached=reason is None,
                             reason=reason, meshSource=spec.get("source", name), materialSource=spec.get("renderer_source"),
                             variants=spec.get("variants", 0), submeshes=list(parts)))

        def attach(spec):
            try:
                if "error" in spec:
                    raise ValueError(spec["error"])
                entry = mesh_entry(spec["name"], spec["decoded"], spec["bind_poses"], spec["bone_name_hashes"], index)
            except Exception as error:  # noqa: BLE001 - one bad mesh is reported; the others are still attached
                reason = spec.get("error") or type(error).__name__ + ": " + str(error)[:160]
                unresolved.append(dict(source=name, reason=spec["name"] + ": " + reason))
                return row(spec, FAILED)
            if entry is None:
                return row(spec, OTHER_SKELETON)
            parts, slots = spec["parts"](), []
            for part in parts:
                slots.append(len(materials) if part["material"] else None)
                if part["material"]:
                    materials.append(material(name, part))
            entry["primitives"] = [(start, length, slot) for (start, length, _), slot in zip(entry["primitives"], slots)]
            entries.append(entry)
            return row(spec, None, parts)

        for spec in data["meshes"]:
            attach(spec)
        drawn = bool(entries)
        for spec in data["standalone"]:
            if drawn:  # the package draws its own body; what it holds besides belongs to a variant or to nothing
                row(spec, UNUSED)
            else:
                attach(spec)
        return entries, materials, rows, unresolved

    return provider


def _material_counts(meshes, bundles, images):
    """``meshesFound`` is ``meshesAttached`` plus the meshes left off for each reason. ``submeshes``, of the attached meshes
    only, is ``submeshesTextured`` plus the count of every reason for having no texture."""
    from grea.recovery.unity.unity_mesh_source import FAILED, OTHER_SKELETON, REASONS, UNUSED

    attached = [row for row in meshes if row["attached"]]
    parts = [(row, part) for row in attached for part in row["submeshes"]]
    counts = dict(submeshes=len(parts), submeshesTextured=sum(1 for _, part in parts if part["texture"]))
    counts.update({reason: sum(1 for _, part in parts if part["reason"] == reason) for reason in REASONS})
    counts.update(
        {key: sum(1 for row in meshes if row["reason"] == reason) for key, reason in (
            ("meshesUnused", UNUSED), ("meshesOtherSkeleton", OTHER_SKELETON), ("meshesFailed", FAILED))},
        texturesWritten=len(images.written), texturesFailed=len(images.failed),
        texturedFromOtherDirectory=sum(1 for row, part in parts if part["texture"]
                                       and not bundles.same_directory(row["source"], part["textureSource"])),
        meshesFromOtherDirectory=sum(1 for row in attached if not bundles.same_directory(row["source"], row["meshSource"])),
        materialsFromVariant=sum(1 for row in attached if row["variants"] and row["materialSource"]))
    return counts


def _export(args):
    import importlib.util

    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.unity.unity_animation import export_bundles
    from grea.recovery.unity.unity_image_files import ImageFiles
    from grea.recovery.unity.unity_mesh_source import MATERIAL_FAILED, MISSING, TEXTURE_FAILED, MeshReader

    # UnityPy is kept out of the installed plugin's own environment; this command is registered in
    # unitypy_commands.COMMANDS so it runs in the managed UnityPy environment instead. If it still runs
    # without UnityPy, that is one environment problem -- report it once, rather than failing every package
    # with the same ModuleNotFoundError.
    if importlib.util.find_spec("UnityPy") is None:
        fail("UNITY_ANIMATION_ENVIRONMENT", "UnityPy",
             "UnityPy is not available in this environment; this command runs in the managed UnityPy environment",
             "blocked")

    source = safe(args.source)
    if not source.exists():
        fail("UNITY_ANIMATION_SOURCE", str(source), "Expected a Unity/Tuanjie bundle file or a directory of them", "blocked")
    inputs, skeleton_path = [source], None
    if args.skeleton:
        skeleton_path = safe(args.skeleton)
        if not skeleton_path.is_file():
            fail("UNITY_ANIMATION_SKELETON", str(skeleton_path), "Expected a bundle that holds an Avatar", "blocked")
        inputs.append(skeleton_path)
    output = new_output(args.output, inputs)

    if source.is_file():
        files = _named([source], source.parent)
    else:
        files = _named((p for p in source.rglob("*") if p.is_file() and not p.is_symlink()), source)

    sources, read_failures, skipped, bundles = [], [], [], []
    without_animation = not_bundles = 0
    for path, relative in files:
        whole = mismatch = objects = read_error = None
        try:
            objects = _read_source(path)
            if not objects:
                whole, mismatch = _container(path)
        except Exception as error:  # the loader raised partway through a bundle it could not finish
            read_error = type(error).__name__ + ": " + str(error)[:160]
            try:
                whole, mismatch = _container(path)
            except OSError:  # the file itself cannot be read
                whole = True
        # Every input file ends up in exactly one place, so the counts add up to inputFiles. The loader returns an
        # empty environment for junk rather than raising, so an exception alone does not tell a bundle from junk.
        if read_error is None and (objects or whole):
            bundles.append((path, relative))  # any readable bundle may hold the mesh another package refers to
        if objects:
            sources.append((relative, objects))
        elif whole and read_error is not None:
            read_failures.append(dict(source=relative, name="", reason=read_error))
        elif whole:
            without_animation += 1  # read fine, but holds no clip and no Avatar: meshes, materials, textures
        elif mismatch:
            skipped.append(dict(source=relative, reason=mismatch))
        elif path.suffix.lower() in BUNDLE_SUFFIXES:
            skipped.append(dict(source=relative, reason=read_error or "not a readable UnityFS bundle"))
        else:
            not_bundles += 1

    skeleton_objects = None
    if skeleton_path is not None:
        try:
            skeleton_objects = _read_source(skeleton_path)
        except Exception as error:
            fail("UNITY_ANIMATION_SKELETON", str(skeleton_path), "The skeleton bundle could not be read: " + str(error)[:160], "blocked")

    # Meshes and textures are read package by package while exporting; one that fails is recorded and the rig still exports.
    images = ImageFiles(output)
    meshes = MeshReader(bundles, images)
    document = export_bundles(sources, output, skeleton=skeleton_objects, fps=args.fps, mesh_provider=_mesh_provider(meshes))
    document["failures"] = read_failures + document["failures"]
    document["counts"]["failed"] = len(document["failures"])
    document["skippedFiles"] = skipped
    document["counts"].update(inputFiles=len(files), withoutAnimation=without_animation, unreadable=len(read_failures),
                              skipped=len(skipped), notBundles=not_bundles,
                              **_material_counts(document["meshes"], meshes.bundles, images))
    document["textures"], document["failedTextures"] = images.written, images.failed
    document["ambiguousFiles"] = [dict(file=name, chosen=chosen, bundles=count)
                                  for name, (chosen, count) in sorted(meshes.bundles.ambiguous.items())]
    lost = any(document["counts"][reason] for reason in (MISSING, MATERIAL_FAILED, TEXTURE_FAILED))
    if (read_failures or skipped or lost) and document["status"] == "ok":
        document["status"] = "partial"
    write_json(output / "unity-animation.json", document)

    result = dict(
        status=document["status"],
        counts=document["counts"],
        animations=document["animations"][:40],
        packagesWithoutSkeleton=document["packagesWithoutSkeleton"][:20],
        clipsWithoutChannels=document["clipsWithoutChannels"][:20],
        quaternionDeviation=document["quaternionDeviation"][:20],
        failures=document["failures"][:20],
        skippedFiles=document["skippedFiles"][:20],
        meshes=document["meshes"][:40],
        unresolvedMeshes=document["unresolvedMeshes"][:20],
        failedTextures=document["failedTextures"][:20],
        report=str(output / "unity-animation.json"),
    )
    return result, 0 if document["status"] == "ok" else 1


def unity_animation_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="A Unity/Tuanjie AssetBundle, or a directory of them; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the .glb files and the unity-animation.json report")
    parser.add_argument("--skeleton", help="A bundle whose Avatar supplies the rig for packages that hold only animation; "
                                           "without it each package uses its own single Avatar")
    parser.add_argument("--fps", type=int, help="Override the clips' sample rate when sampling")
    command_help(
        parser,
        inputs=("One Unity/Tuanjie AssetBundle, or a directory tree of them, holding AnimationClip and (for the rig) "
                "Avatar objects. Byte-complete standard UnityFS packages, including a Tuanjie .ab that carries a "
                "prefix: the prefix is stripped automatically on read, so no separate normalise step is needed.",),
        effects=("Reads the source; writes one <name>.glb per package (the skeleton as a node hierarchy, one "
                 "animation per clip, and the package's skinned meshes attached to that skeleton), the main texture of "
                 "every material as a PNG below images/, and a unity-animation.json report. The .glb files refer to the "
                 "pictures by relative path, so keep the output directory together. Meshes, materials and textures in "
                 "other bundles are looked for in the same directory first, then in the whole source. A mesh that "
                 "no renderer of its package draws is left off as unused when the package draws another one; otherwise "
                 "it is attached with the materials of the first bundle in its directory that draws it. A mesh whose "
                 "bones mostly do not match the skeleton is left off as another character's.",
                 "A mesh, material or texture that cannot be read is recorded, see unresolvedMeshes, the reason of each "
                 "sub-mesh under meshes, and failedTextures; everything else still exports. In counts, meshesFound = "
                 "meshesAttached + meshesUnused + meshesOtherSkeleton + meshesFailed, submeshes = "
                 "submeshesTextured + noRenderer + emptyMaterial + noMainTexture + missingReference + materialFailed + "
                 "textureFailed, and inputFiles = bundles + withoutAnimation (read, but no clip or Avatar) + unreadable "
                 "+ skipped + notBundles. A package that holds clips but no usable skeleton is reported, not skipped; a "
                 "file with a bundle extension that is not readable UnityFS, or whose recorded size does not match the "
                 "file, is listed under skippedFiles.",
                 "Transform curves only. Of a material only the main texture, its tiling and the way it is blended are "
                 "used; its tint is reported and not applied. Static meshes are not exported. Choosing a skeleton for an "
                 "animation-only package and grouping clips into files are left to the caller.",),
        conditions=("Exit code 0: every clip found was exported under a skeleton, every bundle-extension file was "
                    "read, and every skinned mesh, material and main texture that is referred to was found and readable; "
                    "1: some packages had clips but no skeleton, a clip, bundle, mesh, material or texture could not be "
                    "found or decoded, or a bundle-extension file was not readable, see packagesWithoutSkeleton, "
                    "failures, unresolvedMeshes, meshes, failedTextures and skippedFiles.",),
        next_steps=("Open the .glb files in any glTF viewer; review unity-animation.json for unbound paths, empty "
                    "clips, quaternion-deviation warnings, meshes that were not attached and any skippedFiles "
                    "(a cut-off or padded bundle has to be fetched again).",),
    )
    yield Command(
        "source", "export-unity-animation", ("export-unity-animation",), parser, {},
        "Export animated characters from Unity/Tuanjie packages to glTF-binary: decode streamed, dense and constant "
        "transform curves against the Avatar skeleton and write the rig, one animation per clip, and the skinned meshes "
        "with their main textures.",
        outcome(_export),
    )
