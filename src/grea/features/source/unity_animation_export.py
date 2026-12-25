"""Export skeletal animation from Unity/Tuanjie resource packages as glTF-binary with their rig."""

import argparse
from pathlib import Path

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

WANTED = ("AnimationClip", "Avatar")
CONTAINER = (b"UnityFS\0", b"UnityWeb\0", b"UnityRaw\0", b"TuanjieWebData1.0\0", b"UnityWebData1.0\0")
BUNDLE_SUFFIXES = (".ab", ".bundle", ".unity3d")
_PREFIX_SCAN = 519  # a Tuanjie .ab hides UnityFS behind a short random prefix; look for it this far in


def _looks_prefixed(head):
    """A standard UnityFS signature sitting after offset 0 within the first bytes -- the mark of a
    Tuanjie ``.ab`` that still carries its variable-length prefix and must be normalized first."""
    return 0 < head.find(b"UnityFS\0", 0, _PREFIX_SCAN)


def _read_source(path):
    """``[(type name, type tree)]`` for the AnimationClip and Avatar objects in one Unity source file."""
    from grea.recovery.unity.unity_source_formats import load as load_unity_source

    rows = []
    for obj in load_unity_source(Path(path).read_bytes()).objects:
        if obj.type.name in WANTED:
            rows.append((obj.type.name, obj.read_typetree()))
    return rows


def _mesh_provider(raw_meshes_by_source):
    """A callback for :func:`export_bundles`: attach each package's skinned meshes, resolved against the rig.

    ``raw_meshes_by_source`` is :func:`read_meshes_by_source`'s output. For a package ``name`` the returned
    callback finalises the decoded meshes against the rig's ``index`` (hash -> node), merges their materials,
    and reports one row per mesh (whether it was attached or dropped as a different character's) plus one row
    per mesh that could not be read.
    """
    from grea.recovery.unity.unity_mesh import mesh_entry

    def provider(name, index):
        data = raw_meshes_by_source.get(name)
        if not data:
            return [], [], [], []
        entries, materials, rows = [], [], []
        for spec in data["meshes"]:
            offset = len(materials)
            materials.extend(spec["materials"])
            slots = [offset + slot for slot in spec["material_slots"]]
            entry = mesh_entry(spec["name"], spec["decoded"], spec["bind_poses"],
                               spec["bone_name_hashes"], index, material_slots=slots)
            hashes = spec["bone_name_hashes"]
            rows.append(dict(source=name, name=spec["name"],
                             vertices=len(spec["decoded"].get("vertices") or []),
                             bones=len(hashes), matchedBones=sum(1 for h in hashes if h in index),
                             attached=entry is not None))
            if entry is not None:
                entries.append(entry)
        unresolved = [dict(source=name, reason=reason) for reason in data["unresolved"]]
        return entries, materials, rows, unresolved

    return provider


def _export(args):
    import importlib.util

    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.unity.unity_animation import export_bundles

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

    sources, read_failures, skipped, bundle_files = [], [], [], []
    for path in files:
        relative = path.name if source.is_file() else str(path.relative_to(base))
        with open(path, "rb") as handle:
            head = handle.read(_PREFIX_SCAN + len(b"UnityFS\0"))
        if head.startswith(CONTAINER) or path.suffix.lower() in BUNDLE_SUFFIXES:
            # A candidate bundle, loaded again (into a shared per-directory environment) for skinned meshes,
            # so a mesh that lives in a sibling bundle resolves. Non-bundles are left out.
            bundle_files.append((str(path), relative))
        try:
            objects = _read_source(path)
            read_error = None
        except Exception as error:  # the loader raised partway through a bundle it could not finish
            objects, read_error = None, type(error).__name__ + ": " + str(error)[:160]
        if objects:
            sources.append((relative, objects))
            continue
        # No usable objects. A standard container at offset 0 is a real bundle: a decode error is a failure,
        # and an empty-but-valid bundle (no clip or Avatar) is skipped silently. Otherwise a file that carries
        # a bundle extension is not readable UnityFS -- most often a non-bundle or a Tuanjie .ab that still has
        # its prefix; it is listed under skippedFiles so it is never mistaken for exported. The loader returns
        # an empty environment for junk rather than raising, so this cannot lean on an exception alone.
        if head.startswith(CONTAINER):
            if read_error is not None:
                read_failures.append(dict(source=relative, name="", reason=read_error))
        elif path.suffix.lower() in BUNDLE_SUFFIXES:
            reason = read_error or "not a readable UnityFS bundle"
            if _looks_prefixed(head):
                reason += "; looks prefixed -- run `grea source normalize-tuanjie` first"
            skipped.append(dict(source=relative, reason=reason))

    skeleton_objects = None
    if skeleton_path is not None:
        try:
            skeleton_objects = _read_source(skeleton_path)
        except Exception as error:
            fail("UNITY_ANIMATION_SKELETON", str(skeleton_path), "The skeleton bundle could not be read: " + str(error)[:160], "blocked")

    # Decode skinned meshes (resolving sibling-bundle references) so each package's rig also carries its mesh.
    # Mesh reading never blocks the animation export: a failure is recorded and the rigs still export.
    raw_meshes, mesh_read_error = {}, None
    try:
        from grea.recovery.unity.unity_mesh_source import read_meshes_by_source

        raw_meshes = read_meshes_by_source(bundle_files)
    except Exception as error:  # noqa: BLE001 - mesh reading is best-effort alongside the animation export
        mesh_read_error = type(error).__name__ + ": " + str(error)[:160]

    document = export_bundles(sources, output, skeleton=skeleton_objects, fps=args.fps,
                              mesh_provider=_mesh_provider(raw_meshes) if raw_meshes else None)
    document["failures"] = read_failures + document["failures"]
    document["counts"]["failed"] = len(document["failures"])
    document["skippedFiles"] = skipped
    document["counts"]["skipped"] = len(skipped)
    if mesh_read_error is not None:
        document["unresolvedMeshes"].append(dict(source="*", reason=mesh_read_error))
    if (read_failures or skipped or document["unresolvedMeshes"]) and document["status"] == "ok":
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
                "Avatar objects. Byte-complete standard UnityFS packages are expected; a Tuanjie .ab that carries a "
                "prefix must be normalized to standard UnityFS first.",),
        effects=("Reads the source; writes one <name>.glb per package (the skeleton as a node hierarchy, one "
                 "animation per clip, and any SkinnedMeshRenderer mesh attached to that rig) and a "
                 "unity-animation.json report. A mesh that lives in a sibling bundle resolves because a directory's "
                 "bundles are read together; a mesh whose bones mostly do not match the rig is reported and left off "
                 "as a different character's. A package that holds clips but no usable skeleton is reported, not "
                 "skipped, and a file with a bundle extension that is not readable UnityFS is listed under "
                 "skippedFiles (with a normalize-tuanjie hint when it looks prefixed) rather than dropped silently. "
                 "Transform curves only, and textures are not exported yet; choosing a skeleton for an "
                 "animation-only package and grouping clips into files are left to the caller.",),
        conditions=("Exit code 0: every clip found was exported under a skeleton, every bundle-extension file was "
                    "read, and every renderer's mesh resolved; 1: some packages had clips but no skeleton, a clip or "
                    "bundle could not be decoded, a bundle-extension file was not readable, or a mesh could not be "
                    "resolved, see packagesWithoutSkeleton, failures, skippedFiles and unresolvedMeshes.",),
        next_steps=("Open the .glb files in any glTF viewer; review unity-animation.json for unbound paths, empty "
                    "clips, quaternion-deviation warnings, dropped or unresolved meshes, and any skippedFiles "
                    "(normalize prefixed .ab first).",),
    )
    yield Command(
        "source", "export-unity-animation", ("export-unity-animation",), parser, {},
        "Export skeletal animation from Unity/Tuanjie packages to glTF-binary: decode streamed, dense and constant "
        "transform curves against the Avatar skeleton and write the rig and one animation per clip.",
        outcome(_export),
    )
