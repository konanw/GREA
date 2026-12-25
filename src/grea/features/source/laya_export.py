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
        conditions=("Exit code 0: every file was classified and no mesh was left undecoded; 1: some files failed or "
                    "hold variants that are not decoded yet (compressed meshes, KTX textures), see unsupported and failures.",),
        next_steps=("Review laya-export.json; open the .glb models and run grea source convert-fairygui on interface/ packages.",),
    )
    yield Command(
        "source", "export-laya", ("export-laya",), parser, {},
        "Read a LayaAir resource cache and export an AI-readable tree: LAYAMODEL meshes to glb, plus sorted textures, "
        "scenes, materials, shaders, animations, interface packages, audio and configuration tables.",
        outcome(_export),
    )
