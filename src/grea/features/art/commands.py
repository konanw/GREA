"""Command ownership for the art feature: what has to be replaced, and how its originals are recognised later."""

import argparse
import contextlib
from pathlib import Path

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

HELPERS = ()
OPERATIONS = ()
RECOVERY = None
DEVELOPMENT = None


@contextlib.contextmanager
def _output(path, *inputs):
    """A new output directory, removed again when the command is refused before it wrote anything."""
    from grea.kernel.io import new_output

    output = new_output(path, [Path(value) for value in inputs])
    try:
        yield output
    except Exception:
        for folder in sorted((path for path in output.rglob("*") if path.is_dir()), reverse=True):
            if not any(folder.iterdir()):
                folder.rmdir()
        if not any(output.iterdir()):
            output.rmdir()
        raise


def _inventory(args):
    from jsonschema import Draft202012Validator

    from grea.contracts.art import INVENTORY_DOCUMENT
    from grea.kernel.io import write_json

    from . import inventory, page

    with _output(args.output, args.project) as output:
        document = inventory.inventory(args.project, args.analysis, args.configs or (), args.shown or ())
        Draft202012Validator(INVENTORY_DOCUMENT).validate(document)
        write_json(output / "inventory.json", document)
        page.write(document, Path(args.project).resolve(), output)
    result = dict(status=document["status"], inventory=str(output / "inventory.json"), page=str(output / "index.html"), counts=document["counts"],
                  batches=document["batches"][:20], batchCount=len(document["batches"]), placeholders=len(document["missing"]["placeholders"]),
                  followUps=document["followUps"], timings=document["timings"])
    return result, {"ok": 0, "partial": 1, "not_checked": 3}[document["status"]]


def _library(args):
    from . import library

    with _output(args.output) as output:
        return library.create(args.inventory, output, args.project), 0


def _editor(args):
    from grea.features.workflow.editors import declared_editor, find_editor, missing_editor
    from grea.kernel.errors import fail

    editor = declared_editor(args.editor_path) if args.editor_path else find_editor()
    if not editor:
        fail("EDITOR_MISSING", "--editor-path", missing_editor()["message"])
    return editor


def _request(args):
    from . import request

    with _output(args.output, args.inventory, *([args.project] if args.project else [])) as output:
        return request.create(args, output), 0


def _check(args):
    from jsonschema import Draft202012Validator

    from grea.contracts.art_replacement import CHECK_DOCUMENT
    from grea.kernel.io import write_json

    from . import candidates, request, review_page

    with _output(args.output, args.request, args.result, args.inventory, args.library) as output:
        document = candidates.check(args, output)
        Draft202012Validator(CHECK_DOCUMENT).validate(document)
        write_json(output / "check.json", document)
        review_page.write_check(document, request.read_inventory(args.inventory)[1], Path(document["project"]["path"]), output)
    refused = [dict(id=item["id"], reasons=list(dict.fromkeys(value["message"] for row in item["tried"] for value in row["findings"] if value["level"] == "reject"))
                    + [value["message"] for value in item.get("findings", ()) if value["level"] == "reject"]) for item in document["items"] if item["verdict"] == "rejected"]
    return dict(status=document["status"], check=str(output / "check.json"), page=str(output / "index.html"), batch=document["batch"], counts=document["counts"],
                rejected=refused[:50]), 0 if document["status"] == "ok" else 1


def _compare(args):
    from jsonschema import Draft202012Validator

    from grea.contracts.art_replacement import COMPARE_DOCUMENT
    from grea.kernel.io import sha, write_json

    from . import compare, review_page

    editor = _editor(args)
    with _output(args.output, args.check, *([args.project] if args.project else [])) as output:
        document = compare.create(args, output, editor)
        Draft202012Validator(COMPARE_DOCUMENT).validate(document)
        write_json(output / "compare.json", document)
        review_page.write_compare(document, sha((output / "compare.json").read_bytes()), output)
    rows = [row for row in document["interfaces"] if row["status"] == "ok"]
    return dict(status=document["status"], compare=str(output / "compare.json"), page=str(output / "index.html"), interfaces=len(rows), pictures=len(document["items"]),
                notShown=sum(not item["shown"] for item in document["items"]), top=[{name: row[name] for name in ("prefab", "changed", "requested")} for row in rows[:10]],
                followUps=document["followUps"], timings=document["timings"]), {"ok": 0, "partial": 1, "not_checked": 3}[document["status"]]


def _confirm(args):
    from jsonschema import Draft202012Validator

    from grea.contracts.art_replacement import CONFIRMATIONS_DOCUMENT
    from grea.kernel.io import write_json

    from . import confirm

    with _output(args.output, args.compare) as output:
        document, counts, pending = confirm.create(args.compare, args.review, args.confirmed)
        Draft202012Validator(CONFIRMATIONS_DOCUMENT).validate(document)
        write_json(output / confirm.NAME, document)
    return dict(status="partial" if counts["returned"] or counts["pending"] else "ok", confirmations=str(output / confirm.NAME), counts=counts, pending=pending[:50],
                total=len(document["items"])), 1 if counts["returned"] or counts["pending"] else 0


def _import(args):
    from . import imports

    editor = _editor(args)
    with _output(args.output, args.check, *([args.project] if args.project else [])) as output:
        return imports.create(args, output, editor)


def _rollback(args):
    from . import imports

    editor = _editor(args)
    with _output(args.output, args.imported) as output:
        return imports.rollback(args, output, editor)


def declared_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project with the original art; it is only read")
    parser.add_argument("--output", required=True, help="New directory outside the project for inventory.json, index.html and thumbs/")
    parser.add_argument("--analysis", help="analysis.json from grea analyze scan-package of the original package, to compare the counts with")
    parser.add_argument("--configs", action="append", metavar="DIR",
                        help="Folder of plain config tables outside the project, searched for file names; repeatable")
    parser.add_argument("--shown", action="append", metavar="RESULTS", help="results.json of a qa progression-suite run with --capture-windows: the windows that "
                        "showed a picture count as its use; repeatable")
    command_help(parser, inputs=("A Unity project whose Prefabs and scenes are saved as text (Force Text).",),
                 effects=("Reads files only; no Editor runs. Writes the list, a page to filter it and small pictures. They show the "
                          "original art: keep them local.",),
                 conditions=("Exit code 0: complete; 1: some pictures or Prefabs could not be read; 3: no art was found.",
                             "A picture loaded by name has no reference; its folder and name are given as clues, not as a use."),
                 next_steps=("Before replacing anything: grea art library --inventory inventory.json --output DIR",))
    yield Command("art", "inventory", ("inventory",), parser, {}, "List the pictures, Spine skeletons, sounds, fonts and effects of a Unity "
                  "project once each, with size, use and the batch to replace them in.", outcome(_inventory))

    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", required=True, help="inventory.json from grea art inventory, or its directory")
    parser.add_argument("--output", required=True, help="New directory for art-library.json and art-library.xz")
    parser.add_argument("--project", help="The project when it has moved since the inventory")
    command_help(parser, inputs=("The project must still hold the original files the inventory lists; changed files are refused.",),
                 effects=("Writes two files that belong together. Keep them in the game project's own private repository: they hold a "
                          "24x24 likeness of every original.",),
                 next_steps=("After a release build: grea build release-art --build BUILD --library DIR --purpose release",))
    yield Command("art", "library", ("library",), parser, {}, "Record fingerprints of the original art before it is replaced, so that a "
                  "build can be searched for what is left of it.", outcome(_library))

    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", required=True, help="inventory.json of the original art, or its directory")
    parser.add_argument("--style", required=True, help="Style document the pictures have to follow; it is copied into the request")
    parser.add_argument("--output", required=True, help="New directory to hand over: request.json, the style document and its pictures")
    parser.add_argument("--batch", action="append", metavar="ID", help="Batch of the inventory, for example shared; repeatable")
    parser.add_argument("--interface", action="append", metavar="PREFAB", help="Every picture of this Prefab, nested Prefabs included; repeatable")
    parser.add_argument("--item", action="append", metavar="ID", help="One picture by its id; repeatable")
    parser.add_argument("--refused", metavar="CHECK", help="Directory or check.json of an earlier check: asks again for what it refused, with the reasons")
    parser.add_argument("--name", help="Name of the batch (default: the output directory's name); it is sent along")
    parser.add_argument("--purposes", help='JSON file {"art-id": "what to draw"}')
    parser.add_argument("--variants", type=int, default=1, choices=range(1, 17), metavar="1..16", help="Versions wanted of each picture (default 1)")
    parser.add_argument("--style-reference", action="append", metavar="PICTURE", help="Picture that shows the new style; an original is refused; repeatable")
    parser.add_argument("--confirmed", help="confirmations.json: leaves out what is accepted and adds the reasons of what was returned")
    parser.add_argument("--include-originals", action="store_true", help="Put the original pictures into this request; needs --approved-by")
    parser.add_argument("--approved-by", metavar="NAME", help="Person who allowed the originals to be handed over for this batch")
    parser.add_argument("--project", help="The project when it has moved since the inventory")
    command_help(parser, inputs=("The inventory taken before anything was replaced.",),
                 effects=("Reads the project only. The request names no path, file or feature of the game and holds no original picture unless a person allowed it.",),
                 conditions=("Only PNG files imported as one Sprite can be replaced; the others are listed as left out.",
                             "The buttons' pressed and disabled pictures come along with the normal one."),
                 next_steps=("Draw the pictures by any means and write result.json, then: grea art check --request DIR --result DIR --inventory DIR --library DIR --output DIR",))
    yield Command("art", "request", ("request",), parser, {}, "Write one batch of pictures to draw as a folder: sizes, uses and style, without "
                  "the originals.", outcome(_request))

    parser = argparse.ArgumentParser()
    for name, text in (("request", "Request directory or request.json"), ("result", "Result directory or result.json"),
                       ("inventory", "inventory.json of the original art, or its directory"), ("library", "Library of the originals from grea art library")):
        parser.add_argument("--" + name, required=True, help=text)
    parser.add_argument("--output", required=True, help="New directory for check.json, index.html and the accepted pictures")
    parser.add_argument("--pick", action="append", metavar="ID=N", help="Take the N-th version of a picture instead of the first that passes; repeatable")
    parser.add_argument("--project", help="The project when it has moved since the inventory")
    command_help(parser, effects=("Reads the project only. Writes the accepted pictures at the size of the original, and a page that also shows the originals: keep it local.",),
                 conditions=("Exit code 0: every picture asked for passed; 1: some were refused or are missing.",
                             "Refused: another shape, no transparency where the original has it, no provenance or licence, an original sent back.",
                             "Provenance is checked for being there, not for being valid."),
                 next_steps=("grea art compare --check DIR --contract change-contract.json --output DIR",))
    yield Command("art", "check", ("check",), parser, {}, "Check returned pictures against the originals they replace and say why one is refused.", outcome(_check))

    contract_help = "Change contract of the product (change-contract.json); its product_id must be the product name of the project"
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", required=True, help="Directory or check.json from grea art check")
    parser.add_argument("--contract", required=True, help=contract_help)
    parser.add_argument("--output", required=True, help="New directory for compare.json, index.html and the pictures")
    parser.add_argument("--interface", action="append", metavar="PREFAB", help="Interface to show first; repeatable")
    parser.add_argument("--limit", type=int, default=60, help="Interfaces to photograph, the shared ones included (default 60)")
    parser.add_argument("--project", help="The project when it has moved since the check")
    parser.add_argument("--editor-path", help="Unity executable (default: the supported version installed)")
    parser.add_argument("--timeout", type=int, help="Seconds Unity may take")
    command_help(parser, effects=("Works in a copy of the project, which is removed afterwards. Unity runs once, without a window.",),
                 conditions=("Exit code 0: every interface was photographed; 1: some were not; 3: none.", "The stills show no animation and nothing the game fills in at run time."),
                 next_steps=("Open index.html, pass or return each interface and export review.json, then: grea art confirm --compare DIR --review review.json --output DIR",))
    yield Command("art", "compare", ("compare",), parser, {}, "Photograph every interface that uses the checked pictures with the old and the new art, side by side.",
                  outcome(_compare))

    parser = argparse.ArgumentParser()
    parser.add_argument("--compare", required=True, help="Directory or compare.json from grea art compare")
    parser.add_argument("--review", required=True, help="review.json exported from its page by a person")
    parser.add_argument("--output", required=True, help="New directory for confirmations.json")
    parser.add_argument("--confirmed", help="Earlier confirmations.json to continue")
    command_help(parser, inputs=("The decisions must come from a person looking at the page; GREA records the name, it does not judge the pictures.",),
                 effects=("Writes the decisions with the hashes of the old file, the new file and both stills, and the provenance of every picture.",),
                 conditions=("Exit code 0: every picture is confirmed; 1: some were returned or not looked at.", "A picture returned in one interface is returned, however often it passed elsewhere.",
                             "A confirmation ends when the picture or the project file changes."),
                 next_steps=("grea art import --check DIR --confirmed confirmations.json --contract change-contract.json --output DIR",
                             "For returned pictures: grea art request --confirmed confirmations.json ...",))
    yield Command("art", "confirm", ("confirm",), parser, {}, "Record which pictures a person accepted or returned, bound to exactly what they saw.", outcome(_confirm))

    parser = argparse.ArgumentParser()
    parser.add_argument("--check", required=True, help="Directory or check.json from grea art check")
    parser.add_argument("--contract", required=True, help=contract_help)
    parser.add_argument("--output", required=True, help="New directory outside the project for the bundles and receipts; keep it, the rollback needs it")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--confirmed", help="confirmations.json: imports only what a person accepted")
    group.add_argument("--unconfirmed", action="store_true", help="Import every checked picture, to try the game in a copy of the project")
    parser.add_argument("--project", help="The project to change (default: the one that was checked)")
    parser.add_argument("--editor-path", help="Unity executable (default: the supported version installed)")
    parser.add_argument("--timeout", type=int, help="Seconds Unity may take")
    command_help(parser, effects=("Replaces picture files in the project through its Editor, without a window; .meta files stay as they are.",
                                  "Copies two scripts into Assets/GreaArt for the run and removes them again."),
                 conditions=("The project must be closed and saved with the supported Unity version.", "When one picture fails, those already replaced go back to the originals."),
                 next_steps=("To undo: grea art rollback --import DIR --output DIR",))
    yield Command("art", "import", ("import",), parser, {}, "Replace the pictures a person accepted in the Unity project, all or none.", outcome(_import))

    parser = argparse.ArgumentParser()
    parser.add_argument("--import", dest="imported", required=True, help="Output directory of grea art import")
    parser.add_argument("--output", required=True, help="New directory for the receipts")
    parser.add_argument("--project", help="The project when it has moved since the import")
    parser.add_argument("--editor-path", help="Unity executable (default: the supported version installed)")
    parser.add_argument("--timeout", type=int, help="Seconds Unity may take")
    command_help(parser, effects=("Puts the original files back through the project's Editor.",), conditions=("A picture that was edited after the import stops the rollback.",))
    yield Command("art", "rollback", ("rollback",), parser, {}, "Take an import out of the project again.", outcome(_rollback))
