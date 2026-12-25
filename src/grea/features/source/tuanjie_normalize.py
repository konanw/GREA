"""Normalize Tuanjie AssetBundles: remove the random prefix so the files are standard UnityFS packages."""

import argparse

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

MAX_BYTES = 512 * 1024 * 1024


def _normalize(args):
    from grea.contracts.tuanjie import CONTRACT, SCHEMA_VERSION
    from grea.kernel.errors import fail
    from grea.kernel.io import inside, new_output, read, safe, write_json
    from grea.recovery.unity import unity_tuanjie

    source = safe(args.source)
    if not source.exists():
        fail("TUANJIE_SOURCE", str(source), "Expected a Tuanjie AssetBundle file or a directory of them", "blocked")
    output = new_output(args.output, [source])

    if source.is_file():
        base, entries = source.parent, [source]
    else:
        base = source
        entries = sorted(p for p in source.rglob("*") if p.is_file() and not p.is_symlink())

    normalized, failures, offsets = [], [], {}
    prefixed = passthrough = skipped = 0
    for path in entries:
        relative = path.name if source.is_file() else str(path.relative_to(base))
        try:
            data = read(path, max_bytes=MAX_BYTES)
        except Exception as error:  # an unreadable or oversized file is reported, not fatal
            failures.append(dict(source=relative, reason=type(error).__name__ + ": " + str(error)[:160]))
            continue
        magic = unity_tuanjie.prefix_length(data)
        if magic is None:
            # Only a file that looked like a container but failed the size check is a failure; other
            # files in the tree (indexes, loose resources) are simply not bundles and are left out.
            if data[:len(unity_tuanjie.SIGNATURE)] == unity_tuanjie.SIGNATURE or unity_tuanjie.looks_prefixed(data[:unity_tuanjie.WINDOW]):
                failures.append(dict(source=relative, reason="UnityFS signature found but its recorded size does not match the file"))
            else:
                skipped += 1
            continue
        stripped = data[magic:]
        target = inside(output, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(stripped)
        offsets[str(magic)] = offsets.get(str(magic), 0) + 1
        normalized.append(dict(source=relative, output=relative, prefix=magic, bytes=len(stripped)))
        if magic:
            prefixed += 1
        else:
            passthrough += 1

    document = dict(
        schemaVersion=SCHEMA_VERSION,
        contract=CONTRACT,
        status="ok" if not failures else "partial",
        source=str(source),
        output=str(output),
        counts=dict(total=len(entries), normalized=prefixed, passthrough=passthrough, skipped=skipped, failed=len(failures)),
        offsets=dict(sorted(offsets.items(), key=lambda kv: int(kv[0]))),
        normalized=normalized,
        failures=failures,
    )
    write_json(output / "tuanjie-normalize.json", document)
    result = dict(
        status=document["status"],
        counts=document["counts"],
        offsets=document["offsets"],
        normalized=normalized[:40],
        failures=failures[:20],
        report=str(output / "tuanjie-normalize.json"),
    )
    return result, 0 if document["status"] == "ok" else 1


def tuanjie_commands():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="A Tuanjie AssetBundle (.ab) or a directory of them; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the standard UnityFS copies and the tuanjie-normalize.json report")
    command_help(
        parser,
        inputs=("One Tuanjie AssetBundle, or a directory tree of them. Each file is read as bytes; the random prefix "
                "a Tuanjie bundle carries before the UnityFS container is removed by locating the signature and "
                "confirming the container's recorded size reaches the end of the file. No key or decryption is used.",),
        effects=("Reads the source; writes a standard UnityFS copy of every bundle under the output directory, keeping "
                 "the relative paths, plus a tuanjie-normalize.json report. Files that are already standard UnityFS are "
                 "copied unchanged; files that are not bundles are left out and counted as skipped.",),
        conditions=("Exit code 0: every file that looked like a bundle became a byte-complete standard UnityFS package; "
                    "1: some files carried a UnityFS signature whose recorded size did not match the file, or could not "
                    "be read, see failures.",),
        next_steps=("Read the standard UnityFS copies with any Tuanjie-aware Unity command, for example grea source "
                    "export-unity or grea source inspect.",),
    )
    yield Command(
        "source", "normalize-tuanjie", ("normalize-tuanjie",), parser, {},
        "Remove the variable-length prefix from Tuanjie AssetBundles and write byte-complete standard UnityFS "
        "packages, so the pinned Unity reader and exporter read them unchanged.",
        outcome(_normalize),
    )
