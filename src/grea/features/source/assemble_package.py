"""Put one game together: the main package, its subpackages and the bundles it downloaded, in one directory.

A mini game ships only its start-up content; the rest comes from a server after start. The conversion reads one directory,
so the downloaded bundles are laid beside the packaged ones, each in the version that the analysis would count. Every file is
a copy; nothing is fetched, and what was not given is named in the receipt.
"""

import argparse
import json
import re
import shutil
from pathlib import Path, PurePosixPath

from grea.kernel.errors import fail
from grea.kernel.io import new_output, write_json
from grea.kernel.safe_paths import collision_key, relative_name

FOLDER = "remote"
VERSIONED = re.compile(r"^(?P<name>.+?)\.(?P<version>[0-9a-zA-Z_-]+)(?P<suffix>\.[0-9a-zA-Z]+)$")


def versions(config):
    """The content versions a bundle config names, for its import and its native files."""
    tables = config.get("versions") if isinstance(config.get("versions"), dict) else {}
    return {kind: {value for value in (tables.get(kind) or [])[1::2] if isinstance(value, str)} for kind in ("import", "native")}


def current(path, named):
    """Whether a file below a bundle belongs to the build of its config; a cache keeps files of earlier builds."""
    kind = path.split("/", 1)[0]
    if kind not in named:
        return True
    # A font keeps its own name inside a folder that carries the version.
    parts = PurePosixPath(path).parts
    stem = parts[2] + ".x" if len(parts) > 3 else parts[-1]
    match = VERSIONED.match(stem)
    return match is None or not named[kind] or match["version"] in named[kind]


class Assembly:
    def __init__(self, root):
        self.root, self.taken, self.bytes, self.conflicts = root, {}, 0, []

    def put(self, name, opened):
        """Copy one file; the same path from two packages must hold the same bytes, else the first one stays."""
        target = self.root / relative_name(name)
        key = collision_key(name)
        if key in self.taken:
            with opened() as stream, self.taken[key].open("rb") as kept:
                if stream.read() != kept.read():
                    self.conflicts.append(name)
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        with opened() as stream, target.open("xb") as out:
            shutil.copyfileobj(stream, out, 1024 * 1024)
        self.taken[key] = target
        self.bytes += target.stat().st_size
        return True


def put_packages(source, work):
    """Lay out the files of the main package and its subpackages. Returns those that could not be read."""
    from grea.features.analyze.package_reader import Blocked, Package

    try:
        with Package(source) as package:
            if package.encrypted:
                fail("SOURCE_ENCRYPTED", package.encrypted[0], "先解密这些微信包：" + "、".join(package.encrypted[:8]))
            containers = {member.container for member in package.members if member.container}
            for member in package.members:
                if not member.superseded and not (member.container == "" and member.path in containers):
                    work.put(member.path, member.open)
            return list(package.skipped)
    except Blocked as stop:
        fail(stop.code, str(source), str(stop))


def assemble(source, remote, output):
    from grea.features.analyze.package_reader import Blocked
    from grea.features.analyze.remote import RemoteFiles
    from grea.features.analyze.scan import analyse

    source = Path(source).expanduser().resolve()
    remote = [Path(path).expanduser().resolve() for path in remote]
    try:
        bundles = analyse(source, remote=remote)["bundles"] if remote else []
    except Blocked as stop:
        fail(stop.code, str(source), str(stop))
    downloads = RemoteFiles(remote)
    if downloads.problems:
        fail("REMOTE_UNREADABLE", downloads.problems[0]["path"], downloads.problems[0]["reason"])
    out = new_output(output, [source, *remote])
    work = Assembly(out / "source")
    skipped = put_packages(source, work)
    packaged, rows, missing = len(work.taken), [], []
    for bundle in bundles:
        if bundle["where"] == "missing":
            missing.append(bundle["name"])
        if bundle["where"] != "remote":
            continue
        config = downloads.find(bundle["config"])
        base = bundle["config"].rsplit("/", 1)[0] + "/"
        folder = f"{FOLDER}/{bundle['name']}/"
        before = work.bytes
        named = versions(json.loads(config.read_bytes()))
        work.put(folder + bundle["config"].rsplit("/", 1)[1], lambda config=config: config.open("rb"))
        files = stale = 0
        for url, path, _ in downloads.under(base):
            name = url.split("?", 1)[0][len(base):]
            if "/" not in name and name.startswith("config."):
                continue
            if current(name, named):
                files += work.put(folder + name, lambda path=path: path.open("rb"))
            else:
                stale += 1
        rows.append(dict(name=bundle["name"], config=bundle["config"], files=files, bytes=work.bytes - before, otherBuilds=stale))
    report = dict(schemaVersion=1, source=str(source), remote=[str(path) for path in remote], output=str(work.root),
                  files=len(work.taken), bytes=work.bytes, packageFiles=packaged, remoteBundles=rows, missingBundles=missing,
                  conflicts=work.conflicts, skipped=skipped)
    write_json(out / "assembly.json", report)
    return report


def run(args):
    report = assemble(args.source, args.remote or [], args.output)
    partial = report["missingBundles"] or report["conflicts"] or report["skipped"]
    return dict(status="partial" if partial else "ok", report=str(Path(report["output"]).parent / "assembly.json"),
                **{key: report[key] for key in ("output", "files", "bytes", "packageFiles", "missingBundles", "conflicts", "skipped")},
                remoteBundles=[dict(name=row["name"], files=row["files"], bytes=row["bytes"]) for row in report["remoteBundles"]])


def command():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Plain wxapkg, APK, unpacked directory, or a folder with the main package and its subpackages")
    parser.add_argument("--remote", action="append", metavar="PATH",
                        help="Downloaded resources: a WeChat gamecaches folder, a JSON index of url and path, or a CDN mirror folder; repeatable")
    parser.add_argument("--output", required=True, help="New directory; the assembled source is its folder source/")
    command_help(parser, conditions=("Only files that are given are used; nothing is downloaded.",),
                 effects=("Writes copies to the output directory. The package and the downloads are not changed.",),
                 next_steps=("Convert the folder source/ with grea workflow to-project, which also runs this step itself with --remote.",))
    return Command("source", "assemble-package", (), parser, dict(command="source", action="assemble-package"),
                   "Put a game's packages and its downloaded Creator bundles into one source directory.",
                   structured(lambda args: development_result(args, operation=run)))
