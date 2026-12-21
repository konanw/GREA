"""Put a LayaAir 2.x game together from its packages and downloads, and convert all of it into one Unity project."""

import argparse
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

CONTRACT = "grea-laya-game/1"
QUOTED = re.compile(r"""["']((?:[\w.@-]+/)+[\w.@ -]*)["']""")
TEXTS = (".js", ".json", ".lh", ".ls", ".lmat")
SAMPLE, DEPTH = 600, 8


def named_paths(texts):
    """(paths, first folders) that scripts and documents name in quotes."""
    paths, first = set(), Counter()
    for text in texts:
        for value in QUOTED.findall(text):
            value = value.removeprefix("./")
            paths.add(value)
            first[value.split("/", 1)[0]] += 1
    return paths, first


def server_depth(names, paths, first):
    """How many folders of the address stand before the path that the game uses."""
    rows = [PurePosixPath(name).parts for name in names]
    rows = rows[:: max(1, len(rows) // SAMPLE)]
    limit = min([DEPTH, *(len(row) - 1 for row in rows)]) if rows else 0
    known = {name for name, count in first.items() if count > 1} or set(first)

    def score(depth):
        cut = [row[depth:] for row in rows]
        return sum("/".join(row) in paths for row in cut), sum(len(row) > 1 and row[0] in known for row in cut)

    best = max(range(limit + 1), key=lambda depth: (*score(depth), -depth), default=0)
    if any(score(best)):
        return best
    # Nothing in the game names a file: everything below the folder that all files share.
    shared = 0
    while shared < limit and len({row[shared] for row in rows}) == 1:
        shared += 1
    return shared


def downloads(remote, texts):
    """[(path in the game, file)] of the downloaded files; of several versions the newest. Returns also how many are older."""
    groups = {}
    for url, (path, _) in remote.files.items():
        parts = urlsplit(url)
        groups.setdefault(parts.netloc, []).append((unquote(parts.path).lstrip("/"), path))
    for number, root in enumerate(remote.mirrors):
        listed = {path for path, _ in remote.files.values()}
        groups[number] = [(path.relative_to(root).as_posix(), path) for path in sorted(root.rglob("*")) if path.is_file() and not path.is_symlink() and path not in listed and not path.name.startswith(".")]
    paths, first = named_paths(texts)
    chosen, older = {}, 0
    for rows in groups.values():
        depth = server_depth([name for name, _ in rows], paths, first) if rows else 0
        for name, path in rows:
            place = "/".join(PurePosixPath(name).parts[depth:])
            if place in chosen:
                older += 1
                if path.stat().st_mtime_ns <= chosen[place].stat().st_mtime_ns:
                    continue
            chosen[place] = path
    return sorted(chosen.items()), older


def assemble(source, remote, root):
    """Copy the packages and downloads into one directory with the paths that the game uses."""
    from grea.features.analyze.remote import RemoteFiles
    from grea.kernel.errors import fail

    from .assemble_package import Assembly, put_packages

    given = RemoteFiles(remote)
    if given.problems:
        fail("REMOTE_UNREADABLE", given.problems[0]["path"], given.problems[0]["reason"])
    work = Assembly(root)
    root.mkdir(parents=True)
    skipped = put_packages(source, work)
    packaged = len(work.taken)
    texts = [path.read_text(encoding="utf-8", errors="ignore") for path in sorted(root.rglob("*")) if path.is_file() and path.suffix.lower() in TEXTS and path.stat().st_size < 64 * 1024**2]
    rows, older = downloads(given, texts)
    for name, path in rows:
        work.put(name, lambda path=path: path.open("rb"))
    return dict(files=len(work.taken), bytes=work.bytes, packageFiles=packaged, downloadedFiles=len(work.taken) - packaged, olderVersions=older, conflicts=work.conflicts, skipped=skipped)


def _fonts(values):
    from .fairygui import _fonts

    return _fonts(values)


def _convert(args):
    from grea.kernel.errors import fail
    from grea.kernel.io import new_output, safe, write_json
    from grea.recovery.laya.game import convert

    source, remote = safe(args.source), [safe(path) for path in args.remote or ()]
    if not source.exists():
        fail("LAYA_SOURCE", str(source), "The source does not exist", "blocked")
    mapping, fonts = safe(args.materials) if args.materials else None, _fonts(args.font or ())
    out = new_output(args.output, [source, *remote, *([mapping] if mapping else []), *fonts.values()])
    assembled = assemble(source, remote, out / "Source")
    project = out / "UnityProject"
    project.mkdir()
    parts = convert(out / "Source", project, mapping, fonts)
    gaps = sum(row["count"] for part in parts.values() for row in part["gaps"])
    document = dict(schemaVersion=1, contract=CONTRACT, status="partial" if gaps or assembled["skipped"] else "ok", project=str(project), source=assembled, parts=parts, native="not_run")
    write_json(out / "conversion.json", document)
    result = dict(document, report=str(out / "conversion.json"), source=dict(assembled, conflicts=len(assembled["conflicts"]), skipped=len(assembled["skipped"])),
                  parts={name: dict(counts=part["counts"], gaps={row["code"]: row["count"] for row in part["gaps"]}) for name, part in parts.items()})
    return result, 0 if document["status"] == "ok" else 1


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Plain wxapkg, unpacked directory, or a folder with the main package and its subpackages; it is only read")
    parser.add_argument("--remote", action="append", metavar="PATH", help="Downloaded resources: a WeChat gamecaches folder, a JSON index of url and path, or a CDN mirror folder; repeatable")
    parser.add_argument("--output", required=True, help="New directory for Source, UnityProject and conversion.json")
    parser.add_argument("--materials", metavar="FILE", help="JSON that gives the material types of the game their own shaders, as for grea source convert-laya")
    parser.add_argument("--font", action="append", metavar="[NAME=]FILE", help="Font file for the texts of FairyGUI interfaces, as for grea source convert-fairygui")
    command_help(parser, inputs=("FairyGUI packages, .lh and .ls trees, LayaAir atlases, pictures, sounds, JSON tables and Spine 3.8. Files may be packed with Brotli.",
                                 "Files that a game keeps in containers of its own must be unpacked first."),
                 effects=("Copies the packages and downloads together, then writes one Unity project. Nothing is downloaded and no Editor is started.",),
                 conditions=("Exit code 0: everything has a counterpart; 1: there are gaps, see UnityProject/Analysis.", "Interfaces of LayaAir itself, .sk skeletons, LayaAir 3.x files and game code are not converted."),
                 next_steps=("grea project import-laya-game --candidate PROJECT --output DIR builds the assets in Unity. grea workflow to-project runs both.",))
    return Command("source", "convert-laya-game", (), parser, {}, "Turn a whole LayaAir 2.x game, its packages and downloads, into one Unity project.", outcome(_convert))
