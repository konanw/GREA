"""Export everything in Unity/Tuanjie resource packages to common formats, with an account of every file and object."""

import argparse
import json
import os
from collections import Counter
from pathlib import Path

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

from .unity_animation_export import _container, _mesh_provider, _named, _read_source

SHOWN = 40
MEGABYTE = 1024 * 1024


def _discover(source, largest):
    """``(bundles [(name, bytes, modified)], other files [(name, state, reason)])`` of the source, in one order on every platform."""
    if source.is_file():
        files = _named([source], source.parent)
    else:
        files = _named((path for path in source.rglob("*") if path.is_file() and not path.is_symlink()), source)
    bundles, others = [], []
    for path, name in files:
        facts = path.stat()
        if facts.st_size > largest:
            with path.open("rb") as stream:
                head = stream.read(20)
            packed = head.startswith((b"UnityFS\0", b"UnityWeb\0", b"UnityRaw\0"))
            others.append((name, "tooLarge" if packed else "notBundle", f"{facts.st_size} bytes, the limit is {largest}" if packed else None))
            continue
        try:
            whole, mismatch = _container(path)
        except OSError as error:
            others.append((name, "unreadable", f"{type(error).__name__}: {error.strerror}"))
            continue
        if whole:
            bundles.append((name, facts.st_size, facts.st_mtime_ns))
        else:
            others.append((name, "damaged" if mismatch else "notBundle", mismatch))
    return bundles, others


class _ExportedImages:
    """Stands in for ``ImageFiles``: the textures are exported already, so a mesh only needs the path of its own."""

    def __init__(self, inventory, output):
        self._inventory, self._output = inventory, output
        self.written, self.failed = [], []

    def write(self, reader, source):
        from grea.recovery.unity.unity_bundle_set import cab_name
        from grea.recovery.unity.unity_image_files import TextureError

        found = self._inventory.object((cab_name(reader.assets_file.name), reader.path_id), source)
        if not found or not (self._output / found[2]).is_file():
            raise TextureError("the texture was not exported")
        return found[2]


def _move(inventory, output, root, fps):
    """Export the clips of every bundle that is not done yet with their skeletons, one bundle at a time."""
    from grea.recovery.unity.unity_animation import export_bundles
    from grea.recovery.unity.unity_mesh_source import MeshReader
    from grea.recovery.unity.unity_prefab_rig import PrefabRigs

    finished = {bundle for bundle, _ in inventory.movement()}
    waiting = sorted(inventory.bundles_with("AnimationClip") - finished)
    if not waiting:
        return
    entries = [(root / name, name) for name, *_ in inventory.bundles("done")]
    meshes = MeshReader(entries, _ExportedImages(inventory, output), inventory.holders())
    rigs = PrefabRigs(meshes.bundles, inventory.bundles_with("Prefab", "Scene") & {name for _, name in entries})
    provider = _mesh_provider(meshes, meshes.of_rig, "../")
    for name in waiting:
        try:
            objects, keys = _read_source(root / name)
            clips = [tree for kind, tree in objects if kind == "AnimationClip"]
            document = export_bundles([(name, objects)], output / "animations", fps=fps, mesh_provider=provider,
                                      rig_finder=lambda _, keys=keys, clips=clips: rigs.assign(name, keys, clips))
        except Exception as error:  # noqa: BLE001 - the clips of one bundle; the others follow
            inventory.add_movement(name, dict(clips=[], failures=[f"{type(error).__name__}: {str(error)[:200]}"], withoutSkeleton=[], meshes=[], rigs=[]))
            continue
        inventory.add_movement(name, dict(
            clips=[{key: row[key] for key in ("name", "file", "seconds", "loop", "channels", "moving")} for row in document["animations"]],
            failures=[row["reason"] for row in document["failures"]], withoutSkeleton=[clip for row in document["packagesWithoutSkeleton"] for clip in row["clips"]],
            meshes=[dict(file=row["file"], name=row["name"], textures=sorted({part["texture"] for part in row["submeshes"] if part["texture"]}))
                    for row in document["meshes"] if row["attached"]],
            rigs=[{key: row[key] for key in ("file", "rigSource", "rig")} for row in document["prefabRigs"]]))


def _movement_rows(output, bundle, facts, clip_rows):
    """The index rows of a bundle's animated ``.glb`` files. Each clip's own document learns which file holds its movement."""
    files, waiting = {}, {}
    for row in clip_rows:
        waiting.setdefault(row["name"], []).append(row)
    for clip in facts["clips"]:
        path = "animations/" + clip["file"]
        row = waiting.get(clip["name"], [None])
        own = row.pop(0) if len(row) > 1 else row[0]
        if not clip["channels"] or not (output / path).is_file():
            continue
        entry = files.setdefault(path, dict(type="Animation", path=path, name=Path(clip["file"]).stem, source=bundle, clips=[], seconds=0.0, uses=set()))
        entry["clips"].append(clip["name"])
        entry["seconds"] = max(entry["seconds"], clip["seconds"])
        if own:
            own["motion"], own["uses"] = path, sorted({*own.get("uses", ()), path})
            document = json.loads((output / own["path"]).read_text(encoding="utf-8"))
            document["motion"] = dict(file=path, clip=clip["name"])
            (output / own["path"]).write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
            entry["uses"].add(own["path"])
    for mesh in facts["meshes"]:
        entry = files.get("animations/" + mesh["file"])
        if entry:
            entry["meshes"] = entry.get("meshes", 0) + 1
            entry["uses"] |= set(mesh["textures"])
    for rig in facts["rigs"]:
        entry = files.get("animations/" + rig["file"])
        if entry:
            entry.update(rig=rig["rig"], rigSource=rig["rigSource"])
    return [dict(row, uses=sorted(row["uses"])) for row in files.values()]


def _report(inventory, output, others, animated):
    """Write ``assets.jsonl`` and ``files.jsonl`` and return the report that adds them up."""
    from grea.contracts.unity_assets import CONTRACT, SCHEMA_VERSION

    exists, assets, followed, broken = {}, Counter(), 0, Counter()
    moves = dict(inventory.movement())
    moving = Counter()

    def rows():
        current, clips = None, []
        for bundle, row in inventory.rows():
            if bundle != current and current is not None:
                moved = _movement_rows(output, current, moves[current], clips) if current in moves else []
                yield from clips  # after the line above, which tells them where their movement is
                yield from moved
                clips = []
            current = bundle
            if row["type"] == "AnimationClip":
                clips.append(row)
            else:
                yield row
        if current is not None:
            moved = _movement_rows(output, current, moves[current], clips) if current in moves else []
            yield from clips
            yield from moved

    with (output / "assets.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows():
            for path in row.get("uses", ()):
                followed += 1
                if path not in exists:
                    exists[path] = (output / path).is_file()
                if not exists[path]:
                    broken[path] += 1
            assets[row["type"]] += 1
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    files, missing, problems = Counter(), Counter(), []
    extensions = Counter()
    with (output / "files.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        found = [(name, state, reason, size) for name, _, size, _, state, reason in inventory.all_bundles()] + [(*row, None) for row in others]
        for name, state, reason, size in sorted(found, key=lambda row: row[0].split("/")):
            state = "exported" if state == "done" else state
            files[state] += 1
            entry = dict(file=name, state=state, **({"bytes": size} if size is not None else {}))
            if state == "notBundle":
                extensions[os.path.splitext(name)[1].lower() or "(none)"] += 1
            elif state == "exported":
                facts = json.loads(reason)
                missing.update(facts["missing"])
                problems += [dict(source=name, **row) for row in facts["problems"]]
                objects = {}
                for kind, result, why, count in inventory.ledger(name):
                    objects.setdefault(kind, {})[f"{result}: {why}" if why else result] = count
                entry["objects"] = objects
                if facts["missing"]:
                    entry["missing"] = facts["missing"]
            elif reason:
                entry["reason"] = reason
                problems.append(dict(source=name, type="file", name="", reason=reason))
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")

    types = {}
    for kind, result, why, count in inventory.ledger():
        entry = types.setdefault(kind, dict(objects=0, exported=0, inside=0, read=0, skipped=0, failed=0, skippedBecause={}, failedBecause={}))
        entry["objects"] += count
        entry[result] += count
        if result in ("skipped", "failed"):
            entry[result + "Because"][why] = entry[result + "Because"].get(why, 0) + count
    objects = {name: sum(entry[name] for entry in types.values()) for name in ("exported", "inside", "read", "skipped", "failed")}
    for bundle, facts in moves.items():
        moving.update(clips=len(facts["clips"]) + len(facts["withoutSkeleton"]), moving=sum(1 for clip in facts["clips"] if clip["channels"]),
                      withoutSkeleton=len(facts["withoutSkeleton"]), failed=len(facts["failures"]))
        problems += [dict(source=bundle, type="Animation", name="", reason=reason) for reason in facts["failures"]]
    bad_files = sum(files[state] for state in ("unreadable", "failed", "tooLarge", "damaged"))
    status = "partial" if bad_files or objects["failed"] or missing or broken or problems else "ok"
    return dict(
        schemaVersion=SCHEMA_VERSION, contract=CONTRACT, status=status,
        files=dict(input=sum(files.values()), **{state: files[state] for state in ("exported", "unreadable", "failed", "tooLarge", "damaged")},
                   notBundles=files["notBundle"], notBundlesByExtension=dict(sorted(extensions.items()))),
        objects=dict(total=sum(objects.values()), **objects), types=dict(sorted(types.items())), assets=dict(sorted(assets.items())),
        references=dict(followed=followed, missing=sum(missing.values()), broken=sum(broken.values()), missingFiles=dict(missing.most_common(200)),
                        brokenFiles=sorted(broken)[:200]),
        animations=dict(requested=animated, clips=moving["clips"], moving=moving["moving"], files=assets["Animation"], withoutSkeleton=moving["withoutSkeleton"],
                        failed=moving["failed"]),
        problemCount=len(problems), problems=problems[:1000])


def _export(args):
    import importlib.util

    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.unity.unity_asset_export import STATE, run
    from grea.recovery.unity.unity_export_names import Names
    from grea.recovery.unity.unity_inventory import Inventory

    if importlib.util.find_spec("UnityPy") is None:
        fail("UNITY_ASSETS_ENVIRONMENT", "UnityPy", "UnityPy is not available in this environment; this command runs in the managed UnityPy environment", "blocked")
    source = safe(args.source)
    if not source.exists():
        fail("UNITY_ASSETS_SOURCE", str(source), "Expected a Unity/Tuanjie bundle file or a directory of them", "blocked")
    root = source.parent if source.is_file() else source
    bundles, others = _discover(source, args.max_bundle_mb * MEGABYTE)
    settings = dict(source=str(source), maxBundleMb=args.max_bundle_mb, animations=not args.no_animations, fps=args.fps)
    if args.resume:
        output = safe(args.output)
        if not (output / STATE).is_file():
            fail("UNITY_ASSETS_RESUME", str(output), "There is no unfinished export in this directory", "blocked")
        inventory = Inventory(output / STATE, write=True)
        if inventory.get("settings") != settings:
            fail("UNITY_ASSETS_RESUME", str(output), "The unfinished export was started with other options or another source; use the same ones or a new directory", "blocked")
        if [(name, size, modified) for name, _, size, modified, *_ in inventory.all_bundles()] != sorted(bundles):
            fail("UNITY_ASSETS_RESUME", str(source), "The source changed since the export was started; export it into a new directory", "blocked")
    else:
        output = new_output(args.output, [source])
        inventory = Inventory(output / STATE, create=True)
        folders = Names()
        inventory.add_bundles([(name, folders.folder(name), size, modified) for name, size, modified in bundles])
        inventory.set("settings", settings)
    try:
        run(inventory, output / STATE, output, root, args.jobs or max(1, min(4, (os.cpu_count() or 2) // 2)))
        if not args.no_animations:
            _move(inventory, output, root, args.fps)
        document = _report(inventory, output, others, not args.no_animations)
    finally:
        inventory.close()
    write_json(output / "unity-assets.json", document)
    for leftover in output.glob(STATE + "*"):
        leftover.unlink()
    result = {key: document[key] for key in ("status", "files", "objects", "assets", "animations", "problemCount")}
    result.update(
        failedTypes={kind: row["failedBecause"] for kind, row in document["types"].items() if row["failed"]},
        skippedTypes={kind: row["skippedBecause"] for kind, row in document["types"].items() if row["skipped"]},
        references={key: document["references"][key] for key in ("followed", "missing", "broken")}, problems=document["problems"][:SHOWN],
        assetList=str(output / "assets.jsonl"), fileList=str(output / "files.jsonl"), report=str(output / "unity-assets.json"))
    return result, 0 if document["status"] == "ok" else 1


def _positive(largest):
    def parse(text):
        value = int(text)
        if not 1 <= value <= largest:
            raise argparse.ArgumentTypeError(f"expected 1..{largest}")
        return value

    parse.__name__ = "int"
    return parse


def unity_asset_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="A Unity/Tuanjie AssetBundle, or a directory of them; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the exported files, assets.jsonl, files.jsonl and unity-assets.json")
    parser.add_argument("--resume", action="store_true", help="Go on with an export into --output that was interrupted; the source and the other options must be the same")
    parser.add_argument("--no-animations", action="store_true", help="Leave out the animated .glb files; clips then only get their length, loop flag and events")
    parser.add_argument("--fps", type=_positive(240), help="Override the clips' sample rate when sampling animations")
    parser.add_argument("--jobs", type=_positive(64), help="Bundles read at the same time; each one is in memory as a whole (default: half of the processors, at most 4)")
    parser.add_argument("--max-bundle-mb", type=_positive(16384), default=1024, help="Leave out larger bundles and report them (default: %(default)s)")
    command_help(
        parser,
        inputs=("One Unity/Tuanjie AssetBundle or a directory tree of them, UnityFS and older containers, including a Tuanjie .ab with a prefix and data.unity3d. "
                "Loose serialized files of an installed game (level0, *.assets) are not read, use source convert for them. Encrypted packages have to be decrypted first.",),
        effects=("Reads the source; writes one file per asset below <kind>/<path of its bundle>/: textures and sprites as .png, meshes and terrains as .glb, sounds as "
                 ".wav or as they were stored, videos, texts and fonts as they are, and prefabs, scenes, materials, shaders, animator controllers, clips and data assets "
                 "as .json. animations/ holds one .glb per bundle with clips, see source export-unity-animation.",
                 "In the .json files a reference is {ref: path of the exported file} or {node: path of a node in the same file}; missing, builtin and unexported say why it "
                 "leads nowhere. Values stay in Unity's axes, .glb files are in glTF's. A mesh gets the materials of a renderer that draws it, one "
                 "with a picture in the source first, then one in its own bundle. A skinned mesh is the shape in the pose of its prefab without the skeleton, which is in animations/.",
                 "assets.jsonl has a row per exported file with what it uses; files.jsonl has a row per input file with the result of every class of object. In "
                 "unity-assets.json, files.input is the sum of the states, and for each class objects = exported + inside (written in a prefab or scene) + read (facts "
                 "only) + skipped + failed, with the reasons.",
                 "Not exported: compiled shader programs, light probes, navigation meshes and baked light data, cube maps whose faces are crunched into one stream, looks that a "
                 "script sets while the game runs, and script fields of bundles built without type trees. Lines and points keep their positions only.",),
        conditions=("Exit code 0: every bundle was read, no object failed, and every reference was followed to a file that exists. 1: something failed or is missing, see "
                    "failedTypes, problems and references; everything else was exported. 3: the source, the output or --resume cannot be used.",),
        next_steps=("Run asset check-glb on the output, and look at some files of every kind. After an interruption run the same command with --resume.",),
    )
    yield Command("source", "export-unity-assets", (), parser, {},
                  "Export everything in Unity/Tuanjie packages to common formats: pictures, models, sounds, prefabs, scenes, materials, controllers and clips, with an account "
                  "of every file and object.", outcome(_export))
