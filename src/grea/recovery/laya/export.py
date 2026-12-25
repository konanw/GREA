"""Walk a LayaAir resource cache and write an AI-readable export tree.

The adapter reads every file under the source (only reading, never executing it),
classifies it by content and sorts it into a readable layout:

    models/       LAYAMODEL meshes decoded to .glb
    images/       PNG and JPG copied as-is; KTX copied and its header recorded
    scenes/       LAYASCENE / HIERARCHY / PREFAB JSON (pretty-printed)
    materials/    LAYAMATERIAL JSON (pretty-printed), with the textures it cites
    shaders/      Shader3D blobs and GLSL includes (as text)
    animations/   LAYAANIMATOR JSON and LAYAANIMATION clip headers
    interface/    FairyGUI packages, left as .bytes for the FairyGUI command
    audio/        MP3
    config/       configuration JSON, including repaired config-table archives
    other/        everything unrecognised

An ``index.jsonl`` lists every file; the returned document summarises the counts,
the decoded meshes, the repaired archives, the KTX textures and anything that
could not be decoded.
"""

import json
import os
import shutil
import struct
from pathlib import Path

from grea.contracts.laya import CONTRACT, SCHEMA_VERSION

from .classify import Kind, classify, json_category
from .config_archive import ConfigArchiveError, entries as archive_entries
from .model import LayaModelError, LayaUnsupported, parse_model, write_glb

CATEGORIES = (
    "models", "images", "scenes", "materials", "shaders",
    "animations", "interface", "audio", "config", "other",
)
MAX_FILE_BYTES = 64 * 1024 * 1024
_HEAD_BYTES = 64


class _Output:
    """Create-once category directories and collision-free names under one root."""

    def __init__(self, root):
        self.root = root
        self._used = {}

    def path(self, category, name):
        """Reserve a collision-free name in ``category`` and return (path, name).

        Names are deduplicated case-insensitively so two sources that differ only
        in case do not overwrite each other on a case-insensitive filesystem; the
        chosen name is what the caller records in the index.
        """
        directory = self.root / category
        directory.mkdir(parents=True, exist_ok=True)
        used = self._used.setdefault(category, set())
        stem, _, suffix = name.partition(".")
        suffix = ("." + suffix) if suffix else ""
        candidate, counter = name, 1
        while candidate.casefold() in used:
            candidate = f"{stem}-{counter}{suffix}"
            counter += 1
        used.add(candidate.casefold())
        return directory / candidate, candidate


def _read(path, limit=MAX_FILE_BYTES):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"file exceeds the {limit}-byte budget")
    return data


def _head(path, count=_HEAD_BYTES):
    """Read at most ``count`` bytes, without enforcing a whole-file budget."""
    with path.open("rb") as stream:
        return stream.read(count)


def _ktx_header(data):
    little = data[12:16] == b"\x01\x02\x03\x04"
    order = "<" if little else ">"
    return {
        "internalFormat": struct.unpack_from(order + "I", data, 28)[0],
        "width": struct.unpack_from(order + "I", data, 36)[0],
        "height": struct.unpack_from(order + "I", data, 40)[0],
    }


def export(source, output):
    """Export the LayaAir cache at ``source`` into the fresh directory ``output``.

    Both are ``Path`` objects; ``output`` already exists and is empty. Returns the
    summary document described by ``grea.contracts.laya``.
    """
    source, output = Path(source), Path(output)
    sink = _Output(output)
    files = sorted(
        Path(root) / name
        for root, _dirs, names in os.walk(source)
        for name in names
        if not (Path(root) / name).is_symlink()
    )

    counts = {category: 0 for category in CATEGORIES}
    models, config_archives, ktx_textures, unsupported, failures = [], [], [], [], []
    index = []

    for path in files:
        relative = path.relative_to(source).as_posix()
        stem = path.stem or path.name
        try:
            size = path.stat().st_size
            head = _head(path)
            kind = classify(head)
            record = _handle(path, relative, stem, size, kind, sink, models, config_archives,
                             ktx_textures, unsupported)
        except LayaUnsupported as error:
            unsupported.append({"source": relative, "kind": "model", "reason": str(error)})
            _copy(path, sink, "other", stem + ".bin")
            record = {"category": "other", "name": stem + ".bin", "source": relative, "bytes": _safe_size(path),
                      "note": f"unsupported LAYAMODEL: {error}"}
        except (LayaModelError, ConfigArchiveError, OSError, ValueError) as error:
            failures.append({"source": relative, "error": f"{type(error).__name__}: {error}"})
            continue
        counts[record["category"]] += 1
        index.append(record)

    (output / "index.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in index), encoding="utf-8", newline="\n"
    )

    counts["files"] = len(files)
    counts["failures"] = len(failures)
    counts["unsupported"] = len(unsupported)
    status = "ok" if not failures and not unsupported else "partial"
    return {
        "schemaVersion": SCHEMA_VERSION,
        "contract": CONTRACT,
        "status": status,
        "source": str(source),
        "counts": counts,
        "models": models,
        "configArchives": config_archives,
        "ktxTextures": ktx_textures,
        "unsupported": unsupported,
        "failures": failures,
        "index": str(output / "index.jsonl"),
    }


def _safe_size(path):
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _copy(path, sink, category, name):
    target, final = sink.path(category, name)
    shutil.copyfile(path, target)
    return final


def _handle(path, relative, stem, size, kind, sink, models, config_archives, ktx_textures, unsupported):
    if kind in (Kind.PNG, Kind.JPG):
        extension = ".png" if kind == Kind.PNG else ".jpg"
        name = _copy(path, sink, "images", stem + extension)
        return {"category": "images", "name": name, "source": relative, "bytes": size}

    if kind == Kind.KTX:
        header = _ktx_header(_head(path, 64))
        name = _copy(path, sink, "images", stem + ".ktx")
        ktx_textures.append({"name": name, "source": relative, "bytes": size, **header})
        return {"category": "images", "name": name, "source": relative, "bytes": size,
                "ktx": header, "note": "KTX compressed texture, not decoded"}

    if kind == Kind.MP3:
        name = _copy(path, sink, "audio", stem + ".mp3")
        return {"category": "audio", "name": name, "source": relative, "bytes": size}

    if kind == Kind.SHADER:
        name = _copy(path, sink, "shaders", stem + ".shader3d.txt")
        return {"category": "shaders", "name": name, "source": relative, "bytes": size}

    if kind == Kind.GLSL:
        name = _copy(path, sink, "shaders", stem + ".glsl.txt")
        return {"category": "shaders", "name": name, "source": relative, "bytes": size}

    if kind == Kind.INTERFACE:
        head = _head(path, 8)
        version = struct.unpack_from(">I", head, 4)[0] if len(head) >= 8 else 0
        name = _copy(path, sink, "interface", stem + ".fairygui.bytes")
        return {"category": "interface", "name": name, "source": relative, "bytes": size,
                "fairyguiVersion": version, "note": "convert with grea source convert-fairygui"}

    if kind == Kind.MODEL:
        mesh = parse_model(_read(path))
        glb = write_glb(mesh)
        target, name = sink.path("models", stem + ".glb")
        target.write_bytes(glb)
        summary = {
            "name": name, "source": relative, "bytes": size, "meshName": mesh["name"],
            "vertices": mesh["vertexCount"], "triangles": mesh["triangleCount"],
            "declaration": mesh["declaration"], "bones": len(mesh["bones"]), "bounds": mesh["bounds"],
        }
        models.append(summary)
        return {"category": "models", **summary}

    if kind == Kind.ANIMATION:
        from .model import _Reader

        name_text, _ = _Reader(_head(path, 64)).string(0)
        name = _copy(path, sink, "animations", stem + ".lani.bytes")
        return {"category": "animations", "name": name, "source": relative, "bytes": size,
                "format": name_text, "note": "LAYAANIMATION binary clip, recorded only"}

    if kind == Kind.CONFIG_ARCHIVE:
        return _handle_config_archive(path, relative, stem, size, sink, config_archives)

    if kind in (Kind.JSON, Kind.JSON_LIST, Kind.LAYA_STRING):
        return _handle_json(path, relative, stem, size, kind, sink)

    name = _copy(path, sink, "other", stem + ".bin")
    return {"category": "other", "name": name, "source": relative, "bytes": size}


def _handle_config_archive(path, relative, stem, size, sink, config_archives):
    directory = (sink.path("config", stem)[0])
    directory.mkdir(parents=True, exist_ok=True)
    count = 0
    for name, raw, document in archive_entries(_read(path)):
        destination = directory / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if document is not None:
            destination.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        else:
            destination.write_bytes(raw)
        count += 1
    config_archives.append({"name": directory.name, "source": relative, "bytes": size, "files": count})
    return {"category": "config", "name": directory.name + "/", "source": relative, "bytes": size,
            "files": count, "note": "config-table archive (leading byte repaired)"}


def _handle_json(path, relative, stem, size, kind, sink):
    raw = _read(path)
    try:
        document = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        name = _copy(path, sink, "other", stem + ".bin")
        return {"category": "other", "name": name, "source": relative, "bytes": size}
    category = json_category(document)
    target, name = sink.path(category, stem + ".json")
    target.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    record = {"category": category, "name": name, "source": relative, "bytes": size}
    if category == "materials" and isinstance(document, dict):
        props = document.get("props")
        if isinstance(props, dict):
            textures = [t.get("path") for t in props.get("textures", []) if isinstance(t, dict)]
            if textures:
                record["textures"] = textures
        record["materialVersion"] = document.get("version")
    return record
