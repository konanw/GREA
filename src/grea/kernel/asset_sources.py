"""Where assets of a project came from: which facts have to be known, and which taken files lack them."""
import json
import os
from pathlib import Path

from grea.common import hash_file
from grea.kernel.errors import fail

RECORD = "asset-sources.json"
REQUIRED = ("method", "creator", "license", "licenseReference")
METHODS = ("human", "ai", "purchased", "open-license")
AI_REQUIRED = ("tool", "model")
UNKNOWN = {"", "unknown", "未知", "none", "n/a", "todo"}
# Folders of a Unity project that Unity makes itself, and version control.
GENERATED = {"library", "temp", "logs", "obj", "usersettings", ".git", "node_modules"}


def _absent(provenance, names):
    return [name for name in names if str(provenance.get(name, "")).strip().lower() in UNKNOWN]


def missing(provenance):
    """The facts about a source that are not known. A picture made with AI also has to name the tool and the model."""
    provenance = provenance or {}
    return _absent(provenance, REQUIRED) + (_absent(provenance, AI_REQUIRED) if provenance.get("method") == "ai" else [])


def lacking(provenance):
    """What a person still has to write down: what is missing, and a way of making that GREA does not know."""
    absent = missing(provenance)
    return absent if "method" in absent or provenance["method"] in METHODS else ["method", *absent]


def read(path):
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = document["files"]
        if document["contract"] != "grea-asset-sources/1" or not all(isinstance(row["file"], str) and isinstance(row["provenance"], dict) for row in rows):
            raise ValueError("unknown contract")
    except (OSError, ValueError, KeyError, TypeError) as error:
        fail("ASSET_SOURCES_RECORD", str(path), f"This record of taken assets cannot be read: {type(error).__name__}: {str(error)[:200]}", "blocked")
    return document


def records(root):
    """The records of taken assets below ``root``."""
    found = []
    for folder, below, files in os.walk(root):
        below[:] = sorted(name for name in below if name.lower() not in GENERATED)
        if RECORD in files:
            found.append(Path(folder) / RECORD)
    return found


def check(root):
    """``dict(records, files, incomplete, changed, absent)`` of everything that was taken into ``root``.

    ``incomplete`` are files that are in use without a known source or licence. ``changed`` files were edited after they were taken, which is
    what usually is wanted. ``absent`` files are no longer where the record says; where they went is not known."""
    result = dict(records=[], files=0, incomplete=[], changed=[], absent=[])
    for path in records(root):
        result["records"].append(path.relative_to(root).as_posix())
        for row in read(path)["files"]:
            file = path.parent / row["file"]
            name = file.relative_to(root).as_posix()
            result["files"] += 1
            if not file.is_file():
                result["absent"].append(name)
                continue
            if absent := lacking(row["provenance"]):
                result["incomplete"].append(dict(file=name, missing=absent))
            if hash_file(file)["sha256"] != row["sha256"]:
                result["changed"].append(name)
    return result
