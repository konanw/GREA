"""Publish downloadable content in versions that never change, hand a version to a part of the players, and take it back.

A store is a plain folder that any static server or CDN can deliver:

    files/<platform>/...              every file of every version, once; a name never gets other bytes
    releases/<platform>/<version>.json    what a version consists of and which installed apps it fits
    channels/<platform>/<channel>.json    which version a channel hands out, the only file that changes
    history/<platform>/<channel>.jsonl    every change of the channel with its reason; not needed by the game

Building, downloading and caching the files stays with the game's resource system, YooAsset for projects made by GREA.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import zipfile
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.content import CHANNEL, CHANNEL_DOCUMENT, NAME, RELEASE, RELEASE_DOCUMENT, WHOLE
from grea.host.files import atomic_write, file_lock
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, safe, sha
from grea.kernel.output_limits import BUILD_FILE_BYTES, MANIFEST_BYTES, MANIFEST_NODES, digest_file

from . import workspace as copies
from .artifact import read_manifest

# What a resource build leaves beside the content for the Editor or for reading: reports, logs, the pointer to the newest
# version (the channel decides that) and link.xml. They change with every build and the game never loads them.
BESIDE = (".DS_Store", "*.report", "*.version", "*.manifest", "*.meta", "link.xml", "buildlogtep.json", "OutputCache/*")
CODE = (".cs", ".asmdef", ".asmref", ".rsp", ".dll", ".so", ".a", ".aar", ".jar", ".java", ".kt", ".mm", ".m", ".h", ".c", ".cpp", ".jslib", ".jspre")
CODE_FILES = ("Packages/manifest.json", "Packages/packages-lock.json")
PACKAGE_FILE = re.compile(r"^(.+?)_([^/]+)\.hash$")
LIMIT = 50


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def named(value, what):
    if not re.fullmatch(NAME, value):
        fail("CONTENT_NAME", value, f"{what}用字母、数字、点、减号或下划线，最长 64 个字符，以字母或数字开头。")
    return value


@contextlib.contextmanager
def opened(store, *, create=False):
    """The store's folder, changed by one program at a time."""
    store = safe(store)
    if create:
        store.mkdir(parents=True, exist_ok=True)
        if any(store.iterdir()) and not (store / "releases").is_dir():
            fail("CONTENT_STORE", store, "这个目录里有别的内容，不是内容仓库。请换一个新目录。")
    elif not (store / "releases").is_dir():
        fail("CONTENT_STORE", store, "这里没有内容仓库。先用 content-publish 发布一个版本。")
    lock = store / ".lock"
    lock.touch(exist_ok=True)
    with file_lock(lock):
        yield store


def document(path, schema, code, missing):
    if not path.is_file():
        fail(code, path, missing)
    value = load(read(path, max_bytes=MANIFEST_BYTES), max_nodes=MANIFEST_NODES)
    if error := next(Draft202012Validator(schema).iter_errors(value), None):
        fail(code, path, error.message[:500])
    return value


def release(store, platform, version):
    return document(store / "releases" / platform / f"{named(version, '版本')}.json", RELEASE_DOCUMENT, "CONTENT_VERSION",
                    f"仓库里没有 {platform} 的这个版本。")


def channel(store, platform, name):
    return document(store / "channels" / platform / f"{named(name, '渠道')}.json", CHANNEL_DOCUMENT, "CONTENT_CHANNEL",
                    f"{platform} 还没有这个渠道。第一次用 content-rollout --percent 100 建立。")


def bucket(version, install):
    """Where an install stands between 0 and 9999 for one version. The game computes the same, see CHANNEL_DOCUMENT."""
    return int.from_bytes(hashlib.sha256(f"{version}:{install}".encode()).digest()[:4], "big") % WHOLE


def pick(state, build, install):
    """The version a channel hands to one install, or None when nothing fits its app. The game decides the same way."""
    fits = [entry for entry in (state["candidate"], state["current"])
            if entry and entry["minBuild"] <= build and (entry["maxBuild"] is None or build <= entry["maxBuild"])]
    for entry in fits:
        if "share" not in entry or bucket(entry["version"], install) < entry["share"]:
            return entry["version"]
    return None


# -- publish -----------------------------------------------------------------------------------------------------


def code_files(rows):
    """Files that decide which scripts an app contains. Editor code is never part of it."""
    return {row["path"]: row["sha256"] for row in rows
            if (row["path"].endswith(CODE) or row["path"] in CODE_FILES) and "/Editor/" not in row["path"]}


def code_changes(build, project, extra):
    """Code that differs between the project the content comes from and the app that will load it."""
    path = Path(build) / "inputs.json"
    if not path.is_file():
        fail("CONTENT_BUILD", path, "这次构建没有留下输入清单，无法核对代码。请用当前版本的 release-build 重新构建安装包。")
    app = code_files(load(read(path, max_bytes=MANIFEST_BYTES), max_nodes=MANIFEST_NODES)["files"])
    files = [place for place in copies.inputs(project, extra)
             if place.name.endswith(CODE) or place.relative_to(project).as_posix() in CODE_FILES]
    here = code_files([dict(path=place.relative_to(project).as_posix(), sha256=digest_file(place, max_bytes=BUILD_FILE_BYTES)) for place in files])
    return sorted(name for name in app.keys() | here.keys() if app.get(name) != here.get(name))


def collect(source, exclude):
    """(files to publish, files left out) of a built content folder."""
    kept, left = [], []
    for path in sorted(source.rglob("*")):
        name = path.relative_to(source).as_posix()
        if path.is_symlink():
            fail("CONTENT_LINK", path, "内容目录里不应有符号链接。")
        if path.is_file():
            skip = any(fnmatchcase(path.name, pattern) or fnmatchcase(name, pattern) for pattern in (*BESIDE, *exclude))
            (left if skip else kept).append(name)
    return kept, left


def publish(store, source, version, build, *, project=None, min_build=None, max_build=None, accept=None, exclude=()):
    named(version, "版本")
    manifest, _ = read_manifest(build, ("android", "ios"))
    source = safe(source)
    if not source.is_dir():
        fail("CONTENT_SOURCE", source, "找不到内容目录。")
    platform, number = manifest["parameters"]["platform"], manifest["app"]["buildNumber"]
    if not number.isdigit() or not int(number):
        fail("CONTENT_BUILD", number, "这个安装包的编号不是正整数，游戏无法据此判断能否加载内容。请用 --build-number 重新构建。")
    first = min_build or int(number)
    if max_build and max_build < first:
        fail("CONTENT_BUILDS", f"{first}..{max_build}", "安装包编号的上限小于下限。")
    workspace = Path(build).absolute() / "workspace"
    if project is None and not source.is_relative_to(workspace.resolve()):
        fail("CONTENT_PROJECT", source, "内容不是这次构建生成的。请用 --project 指出生成它的工程，以便核对代码。")
    changed = []
    if project is not None:
        project = copies.unity_project(project)
        changed = code_changes(build, project, ())
        if changed and not accept:
            fail("CONTENT_CODE_CHANGED", changed[0], f"工程代码和安装包不同，共 {len(changed)} 个文件。内容会引用安装包里没有或不一样的脚本，加载后会出错。"
                 "请用和安装包相同的代码生成内容，或重新发布安装包。确认不影响内容时，用 --accept-code-change 写明理由。")
    kept, left = collect(source, exclude)
    if not kept:
        fail("CONTENT_SOURCE", source, "内容目录里没有可发布的文件。")
    packages = {found[2] for name in kept if (found := PACKAGE_FILE.match(name)) and f"{found[1]}_{found[2]}.bytes" in kept}
    if packages and version not in packages:
        fail("CONTENT_VERSION_NAME", version, f"这个资源包自己的版本是 {'、'.join(sorted(packages))}，游戏按它加载。--version 要写成一样的。")
    with opened(store, create=True) as root:
        target = root / "releases" / platform / f"{version}.json"
        if target.exists():
            fail("CONTENT_VERSION_EXISTS", version, "这个版本已经发布过，发布后不能改。内容有变化时换一个版本号。")
        files = root / "files" / platform
        rows = [dict(path=name, bytes=(source / name).stat().st_size, sha256=digest_file(source / name, max_bytes=BUILD_FILE_BYTES)) for name in kept]
        new = []
        for row in rows:
            place = files / row["path"]
            if not place.is_file():
                new.append(row)
            elif place.stat().st_size != row["bytes"] or digest_file(place, max_bytes=BUILD_FILE_BYTES) != row["sha256"]:
                fail("CONTENT_NAME_REUSED", row["path"], "仓库里已有同名但内容不同的文件，玩家的缓存和 CDN 会分不清新旧。请让资源构建使用带哈希的文件名。")
        for row in new:
            place = files / row["path"]
            place.parent.mkdir(parents=True, exist_ok=True)
            part = place.with_name(place.name + ".part")
            shutil.copyfile(source / row["path"], part)
            if digest_file(part, max_bytes=BUILD_FILE_BYTES) != row["sha256"]:
                part.unlink()
                fail("CONTENT_SOURCE_CHANGED", row["path"], "复制过程中这个文件变了。请等资源构建结束后重试。")
            os.replace(part, place)
        value = dict(contract=RELEASE, version=version, platform=platform, createdUtc=now(), unity=manifest["tools"]["unity"], app=manifest["app"]["id"],
                     minBuild=first, maxBuild=max_build, code=dict(state="accepted" if changed else "same", changed=changed, reason=accept if changed else None),
                     contentSha256=sha(encoded(rows)), bytes=sum(row["bytes"] for row in rows), files=rows)
        Draft202012Validator(RELEASE_DOCUMENT).validate(value)
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, encoded(value))
    return dict({key: value[key] for key in ("version", "platform", "unity", "app", "minBuild", "maxBuild", "code", "contentSha256", "bytes")},
                files=len(rows), newFiles=len(new), newBytes=sum(row["bytes"] for row in new), leftOut=left[:LIMIT], leftOutCount=len(left),
                release=str(target))


# -- compare and hand out ----------------------------------------------------------------------------------------


def difference(store, platform, before, after, archive=None):
    """What a player who has one version still has to download for the other."""
    with opened(store) as root:
        old, new = ({row["path"]: row for row in release(root, platform, version)["files"]} for version in (before, after))
        added = [new[name] for name in sorted(new.keys() - old.keys())]
        result = dict(platform=platform, **{"from": before, "to": after}, download=dict(files=len(added), bytes=sum(row["bytes"] for row in added)),
                      unused=dict(files=len(old.keys() - new.keys()), bytes=sum(old[name]["bytes"] for name in old.keys() - new.keys())),
                      kept=len(old.keys() & new.keys()), total=sum(row["bytes"] for row in new.values()),
                      largest=sorted(added, key=lambda row: (-row["bytes"], row["path"]))[:20])
        if archive:
            archive = Path(archive).absolute()
            if archive.exists():
                fail("OUTPUT_EXISTS", archive, "差异包已经存在，不会覆盖。")
            archive.parent.mkdir(parents=True, exist_ok=True)
            part = archive.with_name(archive.name + ".part")
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as file:  # Content is compressed already.
                for row in added:
                    entry = zipfile.ZipInfo(f"files/{platform}/{row['path']}", (1981, 1, 1, 1, 1, 2))
                    with (root / entry.filename).open("rb") as reader, file.open(entry, "w", force_zip64=row["bytes"] >= 1 << 31) as writer:
                        shutil.copyfileobj(reader, writer, 1024**2)
                file.writestr(zipfile.ZipInfo(f"releases/{platform}/{after}.json", (1981, 1, 1, 1, 1, 2)), read(root / "releases" / platform / f"{after}.json", MANIFEST_BYTES))
            os.replace(part, archive)
            result["archive"] = dict(path=str(archive), bytes=archive.stat().st_size, sha256=digest_file(archive, max_bytes=BUILD_FILE_BYTES))
        return result


def damaged(store, platform, value):
    """Files of a release that are missing or no longer what was published."""
    found = []
    for row in value["files"]:
        place = store / "files" / platform / row["path"]
        if not place.is_file() or place.stat().st_size != row["bytes"] or digest_file(place, max_bytes=BUILD_FILE_BYTES) != row["sha256"]:
            found.append(row["path"])
    return found


def whole(store, platform, version):
    value = release(store, platform, version)
    if broken := damaged(store, platform, value):
        fail("CONTENT_DAMAGED", broken[0], f"版本 {version} 有 {len(broken)} 个文件缺失或被改动，不能发给玩家。")
    return dict(version=version, minBuild=value["minBuild"], maxBuild=value["maxBuild"])


def save(store, state, action, reason, **details):
    state.update(revision=state["revision"] + 1, updatedUtc=now())
    Draft202012Validator(CHANNEL_DOCUMENT).validate(state)
    platform, name = state["platform"], state["channel"]
    history = store / "history" / platform / f"{name}.jsonl"
    history.parent.mkdir(parents=True, exist_ok=True)
    place = store / "channels" / platform / f"{name}.json"
    place.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(place, encoded(state))
    candidate = state["candidate"]
    row = dict(revision=state["revision"], utc=state["updatedUtc"], action=action, reason=reason, current=state["current"]["version"],
               candidate=candidate["version"] if candidate else None, percent=candidate["share"] / 100 if candidate else None, **details)
    with history.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")
    return dict(state, path=str(place), history=str(history))


def rollout(store, platform, name, version, share, reason=None):
    """Hand a version to a share of the installs. The whole share makes it the current version."""
    with opened(store) as root:
        entry, warnings = whole(root, platform, version), []
        place = root / "channels" / platform / f"{named(name, '渠道')}.json"
        if not place.is_file():
            if share != WHOLE:
                fail("CONTENT_FIRST", name, "渠道还没有正式版本，第一个版本要用 --percent 100。")
            state = dict(contract=CHANNEL, platform=platform, channel=name, revision=0, updatedUtc="", current=entry, candidate=None, previous=[], withdrawn=[])
            return dict(save(root, state, "start", reason), warnings=warnings)
        state = channel(root, platform, name)
        current, candidate = state["current"], state["candidate"]
        if version in state["withdrawn"]:
            fail("CONTENT_WITHDRAWN", version, "这个版本已经撤回，不能再发。改好后换一个新版本号发布。")
        if version == current["version"]:
            fail("CONTENT_CURRENT", version, "它已经是正式版本。" + ("要停掉放量中的版本，用 content-rollback。" if candidate else ""))
        if candidate and candidate["version"] != version:
            fail("CONTENT_CANDIDATE", candidate["version"], "另一个版本正在放量。先把它放到 100%，或者回滚。")
        if entry["minBuild"] > current["minBuild"] or (entry["maxBuild"] or 1 << 62) < (current["maxBuild"] or 1 << 62):
            warnings.append(f"这个版本只支持编号 {entry['minBuild']} 到 {entry['maxBuild'] or '最新'} 的安装包，比正式版本的范围小。"
                            "范围外的玩家" + ("会停在自己已有的内容上。" if share == WHOLE else "继续使用正式版本。"))
        if share == WHOLE:
            state.update(current=entry, candidate=None, previous=[current, *(row for row in state["previous"] if row["version"] != version)][:20])
            return dict(save(root, state, "promote", reason), warnings=warnings)
        state.update(candidate=dict(entry, share=share))
        return dict(save(root, state, "rollout", reason), warnings=warnings)


def rollback(store, platform, name, reason, to=None):
    """Take back the version being rolled out, or else the current one. Players change back at their next start."""
    with opened(store) as root:
        state = channel(root, platform, name)
        candidate = state["candidate"]
        if candidate and not to:
            state.update(candidate=None, withdrawn=[*state["withdrawn"], candidate["version"]])
            return save(root, state, "rollback", reason, withdrawn=candidate["version"])
        known = [row["version"] for row in state["previous"] if row["version"] not in state["withdrawn"]]
        target = to or next(iter(known), None)
        if not target or target not in known:
            fail("CONTENT_NO_PREVIOUS", target or name, "没有可以退回的版本。" + (f"可选：{'、'.join(known)}" if known else ""))
        entry, bad = whole(root, platform, target), [state["current"]["version"], *([candidate["version"]] if candidate else [])]
        index = next(i for i, row in enumerate(state["previous"]) if row["version"] == target)
        state.update(current=entry, candidate=None, previous=state["previous"][index + 1:], withdrawn=list(dict.fromkeys([*state["withdrawn"], *bad])))
        return save(root, state, "rollback", reason, withdrawn=bad[0])


def status(store, *, verify=False):
    """Every channel with its version, share and last changes, and the stored versions."""
    with opened(store) as root:
        channels, releases, broken = [], [], []
        for place in sorted((root / "channels").glob("*/*.json")):
            state = channel(root, place.parent.name, place.stem)
            log = root / "history" / place.parent.name / f"{place.stem}.jsonl"
            rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []
            channels.append(dict(state, history=rows[-10:]))
        for place in sorted((root / "releases").glob("*/*.json")):
            value = release(root, place.parent.name, place.stem)
            row = {key: value[key] for key in ("platform", "version", "createdUtc", "minBuild", "maxBuild", "bytes")}
            if verify:
                row["damaged"] = damaged(root, value["platform"], value)[:LIMIT]
                broken += row["damaged"]
            releases.append(dict(row, files=len(value["files"])))
        return dict(channels=channels, releases=releases, verified=verify, ok=not broken)
