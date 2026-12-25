"""Export skeletal animation from Unity/Tuanjie resource packages as glTF-binary with their rig."""

import argparse
from pathlib import Path

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

WANTED = ("AnimationClip", "Avatar")
CONTAINER = (b"UnityFS\0", b"UnityWeb\0", b"UnityRaw\0", b"TuanjieWebData1.0\0", b"UnityWebData1.0\0")
BUNDLE_SUFFIXES = (".ab", ".bundle", ".unity3d")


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
    materials, and reports one row per mesh (whether it was attached or dropped as a different character's) plus
    one row per mesh that could not be read or used.
    """
    from grea.recovery.unity.unity_mesh import mesh_entry

    def provider(name, index):
        data = read_meshes(name) or dict(meshes=[], unresolved=[])
        entries, materials, rows = [], [], []
        unresolved = [dict(source=name, reason=reason) for reason in data["unresolved"]]
        for spec in data["meshes"]:
            hashes, entry = spec["bone_name_hashes"], None
            slots = [len(materials) + slot for slot in spec["material_slots"]]
            try:
                entry = mesh_entry(spec["name"], spec["decoded"], spec["bind_poses"], hashes, index, material_slots=slots)
            except Exception as error:  # noqa: BLE001 - one bad mesh is reported; the others are still attached
                unresolved.append(dict(source=name, reason=spec["name"] + ": " + type(error).__name__ + ": " + str(error)[:160]))
            rows.append(dict(source=name, name=spec["name"], vertices=len(spec["decoded"].get("vertices") or []),
                             bones=len(hashes), matchedBones=sum(1 for h in hashes if h in index),
                             attached=entry is not None))
            if entry is not None:
                entries.append(entry)
                materials.extend(spec["materials"])
        return entries, materials, rows, unresolved

    return provider


def _export(args):
    import importlib.util

    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.unity.unity_animation import export_bundles
    from grea.recovery.unity.unity_mesh_source import MeshReader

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
        base, files = source.parent, [source]
    else:
        base, files = source, sorted(p for p in source.rglob("*") if p.is_file() and not p.is_symlink())

    sources, read_failures, skipped, bundles = [], [], [], []
    without_animation = not_bundles = 0
    for path in files:
        relative = path.name if source.is_file() else str(path.relative_to(base))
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

    # Meshes are read package by package while exporting; a mesh that fails is recorded and the rig still exports.
    document = export_bundles(sources, output, skeleton=skeleton_objects, fps=args.fps,
                              mesh_provider=_mesh_provider(MeshReader(bundles)))
    document["failures"] = read_failures + document["failures"]
    document["counts"]["failed"] = len(document["failures"])
    document["skippedFiles"] = skipped
    document["counts"].update(inputFiles=len(files), withoutAnimation=without_animation, unreadable=len(read_failures),
                              skipped=len(skipped), notBundles=not_bundles)
    if (read_failures or skipped) and document["status"] == "ok":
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
                 "animation per clip, and the package's skinned meshes attached to that skeleton) and a "
                 "unity-animation.json report. A mesh in another bundle of the same directory is found and attached; a "
                 "mesh whose bones mostly do not match the skeleton is reported and left off as another character's. A "
                 "mesh that cannot be read is listed under unresolvedMeshes and the animation still exports. A "
                 "package that holds clips but no usable skeleton is reported, not skipped, and a file with a bundle extension that is not readable UnityFS "
                 "is listed under skippedFiles, as is a bundle whose recorded size does not match the file. In counts, "
                 "inputFiles = bundles + withoutAnimation (read, but no clip or Avatar) + unreadable + skipped + "
                 "notBundles. Transform curves only; materials carry a name but no "
                 "texture, and static meshes are not exported. Choosing a skeleton for an animation-only package and "
                 "grouping clips into files are left to the caller.",),
        conditions=("Exit code 0: every clip found was exported under a skeleton, every bundle-extension file was "
                    "read, and every skinned mesh was readable; 1: some packages had clips but no skeleton, a clip, "
                    "bundle or mesh could not be decoded, or a bundle-extension file was not readable, see "
                    "packagesWithoutSkeleton, failures, unresolvedMeshes and skippedFiles.",),
        next_steps=("Open the .glb files in any glTF viewer; review unity-animation.json for unbound paths, empty "
                    "clips, quaternion-deviation warnings, meshes that were not attached and any skippedFiles "
                    "(a cut-off or padded bundle has to be fetched again).",),
    )
    yield Command(
        "source", "export-unity-animation", ("export-unity-animation",), parser, {},
        "Export skeletal animation from Unity/Tuanjie packages to glTF-binary: decode streamed, dense and constant "
        "transform curves against the Avatar skeleton and write the rig and one animation per clip.",
        outcome(_export),
    )
