"""LayaAir resource export: turn a LayaAir resource cache into an AI-readable tree."""

import argparse

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome


def _export(args):
    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.laya.export import export

    root = safe(args.source)
    if not root.is_dir():
        fail("LAYA_SOURCE", str(root), "Expected a LayaAir resource directory", "blocked")
    output = new_output(args.output, [root])
    document = export(root, output)
    write_json(output / "laya-export.json", document)
    result = dict(
        status=document["status"],
        counts=document["counts"],
        models=document["models"][:40],
        modelCount=len(document["models"]),
        configArchives=document["configArchives"][:20],
        ktxTextures=document["ktxTextures"][:20],
        unsupported=document["unsupported"][:20],
        failures=document["failures"][:20],
        report=str(output / "laya-export.json"),
    )
    return result, 0 if document["status"] == "ok" else 1


def laya_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="LayaAir resource directory or runtime cache; it is only read. Files are identified by content, whatever their names")
    parser.add_argument("--output", required=True, help="New directory for the export tree and laya-export.json")
    command_help(
        parser,
        inputs=("A directory of LayaAir resources: a runtime cache of hash-named files, or an unpacked resource folder. "
                "No code in it is executed; every file is read as bytes and identified by its magic number.",),
        effects=("Reads the source; writes an export tree (models/ images/ scenes/ materials/ shaders/ animations/ "
                 "interface/ audio/ config/ other/), an index.jsonl and a laya-export.json summary. LAYAMODEL meshes "
                 "become .glb; config-table archives stored without their leading byte are repaired and unpacked.",),
        conditions=("Exit code 0 (status ok): every file is accounted for, none failed, every LAYAMODEL mesh was "
                    "decoded, and every character exported cleanly. KTX textures (including the float KTX that carry "
                    "baked bone matrices) are copied as-is and listed in ktxTextures; they do not affect the exit code.",
                    "Exit code 1 (status partial): some files failed (failures), some LAYAMODEL meshes could not be "
                    "decoded (unsupported, e.g. compressed-mesh variants), the file count did not reconcile, or a "
                    "character has gaps: missing meshes/textures/nested prefabs (missing), dropped skins (skinsDropped), "
                    "bones fallen back to the root (jointFallbacks), clip problems (clipsMissing/clipsWithoutChannels/"
                    "clipsFailed), or a prefab with an Animator or renderer that produced no output (charactersDropped). "
                    "See unsupported, failures and the characters[] report.",),
        next_steps=("Review laya-export.json; open the .glb models and run grea source convert-fairygui on interface/ packages.",),
    )
    yield Command(
        "source", "export-laya", ("export-laya",), parser, {},
        "Read a LayaAir resource cache and export an AI-readable tree: LAYAMODEL meshes to glb, plus sorted textures, "
        "scenes, materials, shaders, animations, interface packages, audio and configuration tables.",
        outcome(_export),
    )
