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
        if not any(output.iterdir()):
            output.rmdir()
        raise


def _inventory(args):
    from jsonschema import Draft202012Validator

    from grea.contracts.art import INVENTORY_DOCUMENT
    from grea.kernel.io import write_json

    from . import inventory, page

    with _output(args.output, args.project) as output:
        document = inventory.inventory(args.project, args.analysis, args.configs or ())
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


def declared_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project with the original art; it is only read")
    parser.add_argument("--output", required=True, help="New directory outside the project for inventory.json, index.html and thumbs/")
    parser.add_argument("--analysis", help="analysis.json from grea analyze scan-package of the original package, to compare the counts with")
    parser.add_argument("--configs", action="append", metavar="DIR",
                        help="Folder of plain config tables outside the project, searched for file names; repeatable")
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
