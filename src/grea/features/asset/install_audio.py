"""Install prepared PCM audio into a game project at the Resources paths its original bundles declared.

Projects that keep the original loader read clips by Resources key (`Media/Music/BGM_x` for the bundle address
`assets/resources/media/music/bgm_x.ogg`). Each prepared WAV is copied to `<resources root>/<address folder>/<clip
name>.wav` with an AudioImporter meta that keeps the source load type and preload flags, and a GUID derived from the
source object identity, so a rerun writes the same files. Existing different files are never overwritten."""
import argparse
import hashlib
import json
import uuid
from pathlib import Path, PurePosixPath

from grea.kernel.io import new_output, safe, write_json

PREFIX = "assets/resources/"
AUDIO_SUFFIXES = (".wav", ".ogg", ".mp3", ".aif", ".aiff", ".m4a", ".flac")
LOAD_TYPES = {0: 0, 1: 1, 2: 2}  # DecompressOnLoad, CompressedInMemory, Streaming


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _guid(kind, identity):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"grea-asset/unity-audio/{kind}/{identity}").hex


def audio_meta(guid, row):
    load = LOAD_TYPES.get(row.get("sourceLoadType", 0), 0)
    preload = 1 if row.get("preloadAudioData", True) else 0
    background = 1 if row.get("loadInBackground", False) else 0
    return ("fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "AudioImporter:\n"
            "  externalObjects: {}\n"
            "  serializedVersion: 8\n"
            "  defaultSettings:\n"
            "    serializedVersion: 2\n"
            f"    loadType: {load}\n"
            "    sampleRateSetting: 0\n"
            "    sampleRateOverride: 0\n"
            "    compressionFormat: 1\n"
            "    quality: 1\n"
            "    conversionMode: 0\n"
            f"    preloadAudioData: {preload}\n"
            "  platformSettingOverrides: {}\n"
            "  forceToMono: 0\n"
            "  normalize: 0\n"
            f"  loadInBackground: {background}\n"
            "  ambisonic: 0\n"
            "  3D: 1\n"
            "  userData: \n"
            "  assetBundleName: \n"
            "  assetBundleVariant: \n")


def folder_meta(guid):
    return ("fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "folderAsset: yes\n"
            "DefaultImporter:\n"
            "  externalObjects: {}\n"
            "  userData: \n"
            "  assetBundleName: \n"
            "  assetBundleVariant: \n")


def resource_target(root, row):
    """`<root>/<address folder>/<clip name>.wav`; the name keeps the clip's case when it matches the address."""
    address = row.get("address")
    if not isinstance(address, str) or not address.casefold().startswith(PREFIX):
        raise ValueError(f"Audio {row['identity']} has no Resources address")
    relative = PurePosixPath(address[len(PREFIX):])
    if not relative.parts or any(part in ("", ".", "..") for part in relative.parts):
        raise ValueError(f"Invalid Resources address: {address}")
    stem = row["name"] if row["name"].casefold() == relative.stem.casefold() else relative.stem
    return PurePosixPath(root) / relative.parent / (stem + ".wav")


def _write(path, raw):
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError(f"Refusing to overwrite a different file: {path}")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return True


def install(args):
    plan_path, source, project = safe(args.plan), safe(args.source), safe(args.project)
    raw = plan_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.expected_plan:
        raise ValueError("Audio plan identity changed")
    root = PurePosixPath(args.resources_root)
    if root.is_absolute() or not root.parts or root.parts[0] != "Assets" or root.name != "Resources" or ".." in root.parts:
        raise ValueError("--resources-root must be a project-relative Assets/.../Resources folder")
    if not (project / "Assets").is_dir() or not (project / "ProjectSettings").is_dir():
        raise ValueError("A Unity project with Assets/ and ProjectSettings/ is required")
    records = json.loads(raw)["records"]
    if not 1 <= len(records) <= 10000:
        raise ValueError("A bounded nonempty audio plan is required")
    # Validate every row and collision before writing anything into the project.
    planned, seen = [], {}
    for row in records:
        prepared = safe(source / row["target"])
        if not prepared.is_relative_to(source) or _sha(prepared) != row["sha256"]:
            raise ValueError(f"Prepared audio changed or escaped: {row['target']}")
        target = resource_target(root, row)
        key = target.with_suffix("").as_posix().casefold()
        if key in seen:
            raise ValueError(f"Two clips map to one Resources key: {target}")
        seen[key] = row["identity"]
        destination = project / target
        for suffix in AUDIO_SUFFIXES:
            other = destination.with_suffix(suffix)
            if suffix != ".wav" and other.exists():
                raise ValueError(f"Another audio file already holds this Resources key: {other}")
        planned.append((row, prepared, target, destination))
    out = new_output(args.output, [plan_path, source])
    written = skipped = 0
    folders = []
    results = []
    for row, prepared, target, destination in planned:
        folder = destination.parent
        missing = []
        while not folder.exists():
            missing.append(folder)
            folder = folder.parent
        for created in reversed(missing):
            created.mkdir()
            relative = created.relative_to(project).as_posix()
            _write(Path(str(created) + ".meta"), folder_meta(_guid("folder", relative)).encode())
            folders.append(relative)
        guid = _guid("clip", row["identity"])
        changed = _write(destination, prepared.read_bytes())
        changed |= _write(Path(str(destination) + ".meta"), audio_meta(guid, row).encode())
        written += changed
        skipped += not changed
        results.append(dict(identity=row["identity"], address=row["address"], name=row["name"], target=target.as_posix(),
                            guid=guid, sha256=row["sha256"], resourcesKey=target.relative_to(root).with_suffix("").as_posix(),
                            sourcePayloadSha256=row.get("sourcePayloadSha256"), loadType=row.get("sourceLoadType", 0)))
    receipt = dict(schemaVersion=1, status="installed", planSha256=args.expected_plan, project=str(project),
                   resourcesRoot=root.as_posix(), records=results, folders=folders, written=written, unchanged=skipped,
                   native="not_run", routing="not_verified")
    write_json(out / "audio-install.json", receipt)
    return dict(status="installed", report=str(out / "audio-install.json"), installed=len(results), written=written,
                unchanged=skipped, folders=len(folders), native="not_run")


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    helps = {"plan": "audio-plan.json written by prepare-unity-audio",
             "expected-plan": "SHA-256 of that plan",
             "source": "The prepared Unity/ folder the plan's targets are relative to",
             "project": "Game Unity project to install into",
             "resources-root": "Project-relative Assets/.../Resources folder the original addresses map to",
             "output": "New directory for audio-install.json"}
    for name, text in helps.items():
        parser.add_argument("--" + name, required=True, help=text)
    return Command("asset", "install-unity-audio", (), parser, {"command": "asset", "action": "install-unity-audio"},
                   "Install prepared audio into a project's Resources at the addresses of its source bundles.",
                   structured(lambda a: development_result(a, operation=install)))
