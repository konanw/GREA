"""Check exported .glb files: every file whole, every picture it refers to in place."""
import argparse
from pathlib import Path

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

SHOWN = 40


def _check(args):
    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.scene3d.check import check_glb

    source = safe(args.source)
    if source.is_file():
        files, base = [source], source.parent
    else:
        files, base = [path for path in source.rglob("*") if path.is_file() and path.suffix.lower() == ".glb"], source
    if not files:
        fail("GLB_SOURCE", str(source), "Expected a .glb file or a directory that holds some", "blocked")
    output = new_output(args.output, [source]) if args.output else None

    counts = dict(files=len(files), damaged=0, withMissingImages=0, missingImages=0, images=0, meshes=0, skins=0,
                  animations=0, vertices=0)
    damaged, missing = [], []
    for name, path in sorted((path.relative_to(base).as_posix(), path) for path in files):
        found = check_glb(path)
        for key in ("images", "meshes", "skins", "animations", "vertices"):
            counts[key] += found[key]
        if found["problems"]:
            damaged.append(dict(file=name, problems=found["problems"][:20]))
        if found["missingImages"]:
            counts["missingImages"] += len(found["missingImages"])
            missing.append(dict(file=name, images=found["missingImages"]))
    counts.update(damaged=len(damaged), withMissingImages=len(missing))
    status = "ok" if not damaged and not missing else "problems"
    result = dict(status=status, counts=counts, damaged=damaged[:SHOWN], missingImages=missing[:SHOWN], report=None)
    if output is not None:
        write_json(output / "glb-check.json", dict(schemaVersion=1, status=status, counts=counts, damaged=damaged, missingImages=missing))
        result["report"] = str(Path(output) / "glb-check.json")
    return result, 0 if status == "ok" else 1


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="A .glb file, or a directory that is searched for them; it is only read")
    parser.add_argument("--output", help="New directory for glb-check.json, which lists every file with a problem")
    command_help(
        parser,
        inputs=("One .glb file or a directory tree of them, for example the output of source export-unity-animation or "
                "source export-laya. Keep the pictures next to the .glb files as they were exported.",),
        effects=("Reads every .glb: whether the file is whole, whether its nodes, meshes, skins, animations and materials "
                 "refer to parts that exist, whether its data lies inside the file, and whether every picture it refers "
                 "to is there. The first %d files of each kind are shown; --output keeps all of them." % SHOWN,
                 "Only the structure is checked. Open a few files in a viewer to see that they look right.",),
        conditions=("Exit code 0: no file has a problem; 1: some files are damaged or miss a picture, see damaged and "
                    "missingImages; 3: the source holds no .glb file.",),
        next_steps=("Export damaged files again. For missing pictures, see failedTextures and the reason of each "
                    "sub-mesh in the report of the export.",),
    )
    return Command("asset", "check-glb", (), parser, {}, "Check that exported .glb files are whole and that the pictures they refer to exist.",
                   outcome(_check))
