"""Index, search, preview and take exported assets. The indexed directory is only read."""
import argparse
import functools
from pathlib import Path

from grea.common import GreaError
from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome
from grea.kernel.errors import DevelopmentError, fail

SHOWN = 20


def operation(function):
    """A core operation: a refused request keeps its code on the way to the caller."""

    @functools.wraps(function)
    def run(**arguments):
        try:
            return function(**arguments)
        except DevelopmentError as error:
            problem = error.as_dict()
            raise GreaError(problem["code"], problem["message"], details=dict(location=problem["location"])) from error

    return run


@operation
def index_assets(source, output, config=None, check=False):
    from grea.features.asset.library import store
    from grea.features.asset.library.config import Config, load
    from grea.kernel.io import safe

    root, folder = safe(source), safe(output)
    if not root.is_dir():
        fail("ASSET_ROOT", str(root), "Expected a directory of assets", "blocked")
    if folder == root or folder.is_relative_to(root) or root.is_relative_to(folder):
        fail("ASSET_INDEX_OUTPUT", str(folder), "Keep the index outside of the directory it is made from; that directory is only read", "blocked")
    target = folder / store.NAME
    if check:
        with store.Index(target) as index:
            if index.root != root:
                fail("ASSET_INDEX", str(target), f"This is the index of another directory: {index.root}", "blocked")
            found = index.compare()
        counts = {name: len(paths) for name, paths in found.items()}
        return dict(status="stale" if any(counts.values()) else "current", index=str(target), **{name: paths[:SHOWN] for name, paths in found.items()}, counts=counts), 1 if any(counts.values()) else 0
    if folder.exists() and not target.is_file() and any(folder.iterdir()):
        fail("ASSET_INDEX_OUTPUT", str(folder), "This directory holds other files; name a new one or that of an earlier index", "blocked")
    chosen = load(safe(config)) if config else _kept(target, root) or Config()
    folder.mkdir(parents=True, exist_ok=True)
    counts = store.build(root, target, chosen)
    with store.Index(target) as index:
        damaged = [dict(row) for row in index.rows("SELECT path, problem FROM assets WHERE problem IS NOT NULL LIMIT ?", (SHOWN,))]
        kinds, categories = ({row[0]: row[1] for row in index.rows(f"SELECT {column}, count(*) FROM assets GROUP BY 1 ORDER BY 2 DESC")} for column in ("kind", "category"))
    return dict(status="partial" if counts["unreadableLists"] else "ok", index=str(target), counts=counts, kinds=kinds, categories=categories, damaged=damaged), 1 if counts["unreadableLists"] else 0


def _kept(target, root):
    """The configuration of the index that is built again."""
    from grea.features.asset.library import store

    if not target.is_file():
        return None
    try:
        with store.Index(target) as index:
            return index.config if index.root == root else None
    except Exception:  # noqa: BLE001 - an index that cannot be read is simply replaced
        return None


@operation
def search_assets(index, words="", asset=None, kinds=(), categories=(), limit=20, offset=0, **conditions):
    from grea.features.asset.library import search, store

    with store.Index(Path(index).absolute()) as opened:
        if asset is not None:
            return search.details(opened, asset), 0
        if not (words.strip() or kinds or categories or conditions):
            return search.overview(opened), 0
        return search.search(opened, words, kinds, categories, limit=limit, offset=offset, **conditions), 0


@operation
def preview_assets(index, assets, output, renderer=None, clip=None, timeout=300):
    from grea.features.asset.library import preview, store
    from grea.kernel.io import new_output

    if len(assets) > preview.MOST:
        fail("ASSET_PREVIEW_LIMIT", str(len(assets)), f"Preview at most {preview.MOST} assets at a time", "blocked")
    with store.Index(Path(index).absolute()) as opened:
        for name in assets:
            opened.asset(name)
        result = preview.preview(opened, assets, new_output(output, [opened.root]), renderer, clip, timeout)
    return dict(status="ok" if not result["notShown"] else "partial", **result), 1 if result["notShown"] else 0


@operation
def take_assets(index, assets, output):
    from grea.features.asset.library import store, take

    with store.Index(Path(index).absolute()) as opened:
        result = take.take(opened, assets, output)
    return result, 0 if result["status"] == "ok" else 1


def check_sources(project):
    from grea.kernel import asset_sources
    from grea.kernel.io import safe

    root = safe(project)
    if not root.is_dir():
        fail("ASSET_PROJECT", str(root), "Expected a directory", "blocked")
    found = asset_sources.check(root)
    if not found["records"]:
        fail("ASSET_SOURCES_NONE", str(root), f"No {asset_sources.RECORD} was found, so nothing was checked. asset take-assets writes one next to the files it copies", "blocked")
    return dict(status="incomplete" if found["incomplete"] else "ok", records=found["records"], files=found["files"],
                counts={name: len(found[name]) for name in ("incomplete", "changed", "absent")}, **{name: found[name][:SHOWN] for name in ("incomplete", "changed", "absent")}), 1 if found["incomplete"] else 0


# What the help of an operation adds to its contract in grea.contracts.
HELP = {
    "index_assets": dict(
        inputs=("Any directory of asset files. Of an export of source export-unity-assets the assets.jsonl files are read too: they add the name, package, bones and references.",
                "The configuration sorts assets into categories with regular expressions that are searched in the path, the name, the package and the path in the original "
                "project; the first rule that fits counts, and what no rule fits is 未分类. sources gives the maker and licence of assets in the same way. Without --config "
                "the index that is brought up to date keeps its own.",),
        effects=("Reads only the headers of the files and writes one SQLite file. Files with the same size and time as in the earlier index are not read again.",),
        conditions=("Exit code 0: the index is complete; damaged files are in it with their problem. 1: an assets.jsonl could not be read, or with --check the index is stale. 2: "
                    "a path or the configuration cannot be used.",
                    "Sizes come from pictures, models, .wav files and what the export says; the length of other sounds and of videos is not known."),
        next_steps=("asset search-assets --index OUTPUT --words with some words.",)),
    "search_assets": dict(
        inputs=("The index of asset index-assets. The indexed directory has to be there.",),
        effects=("Reads the index and looks at the times of the folders for a quarter of a second. Nothing is written.",),
        conditions=("Exit code 0, also when nothing is found; 2: the index or the directory cannot be used.",
                    "index.state is current, stale (something changed since; run asset index-assets again) or partlyChecked (too many folders to look at all; asset index-assets "
                    "--check does).", "searchedFor shows the other spellings a word was looked for with."),
        next_steps=("Look at the assets with asset preview-assets before using them; a name says little. Then asset take-assets.",)),
    "preview_assets": dict(
        inputs=("A prefab, material or sprite is shown by the pictures and models it uses.",),
        effects=("Writes small pictures, one sheet of all of them, and Blender's log. Models are drawn in the background by Blender; it is never installed for this.",),
        conditions=("Exit code 0: every asset is shown. 1: some are not, see notShown; without Blender these are the models, pictures are shown all the same. 2: an asset is not in "
                    "the index.", "farAway names parts of a model that lie so far off that they were left out of the picture."),
        next_steps=("Open sheet/sheet.png. The labels are the numbers of the assets.",)),
    "take_assets": dict(
        inputs=("The sources in the configuration of the index give the maker and the licence.",),
        effects=("Copies the assets and every file they refer to, at the same relative paths, so that references still work. A file that is there with other content is refused and "
                 "nothing is copied.",
                 "Writes asset-sources.json next to them (asset-sources.schema.json): content, package, original path, maker and licence of every file. Keep it with the files.",),
        conditions=("Exit code 0: everything was copied and every source is known. 1: copied, but a source, a licence or a file it refers to is missing. 2: nothing was copied.",
                    "GREA checks that a source is written down, not that a licence is valid."),
        next_steps=("Fill in what is missing in asset-sources.json, or add it to the configuration and take the files again. asset check-sources tells what is left; build "
                    "release-build refuses a project with files whose source is not known.",)),
}


def library_operations(commands):
    """The core operations with the guidance of ``HELP``."""
    for command in commands:
        if command.operation in HELP:
            command_help(command.parser, **HELP[command.operation])
        yield command


def check_sources_command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Project or directory with files from asset take-assets; it is only read")
    command_help(
        parser, inputs=("Every asset-sources.json below the directory, except in the folders Unity makes itself.",),
        conditions=("Exit code 0: the source and licence of every taken file are written down. 1: some are missing, see incomplete. 3: there is no record, nothing was checked.",
                    "changed and absent are for information: a taken file may be edited, and one that was moved is not looked for."),
        next_steps=("Complete the provenance of the listed files in asset-sources.json: method, creator, license and licenseReference; with method ai also tool and model.",))
    return Command("asset", "check-sources", (), parser, {}, "Check that every asset taken into a project has a maker and a licence on record.", outcome(lambda args: check_sources(args.project)))
