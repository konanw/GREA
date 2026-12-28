"""Read-only identification of an original package before a conversion flow starts.

The Creator version comes from the same evidence rules and selector as the converter, so a flow never starts a
conversion that would skip structured recovery for lack of a version. Nothing is guessed: evidence that does not
single out one answer stops the flow with the reason and the command to continue with.

This module stays outside ``grea.recovery.sources``: every file there is part of the checkpoint signatures.
"""

import hashlib
import json
import os
import re
import struct
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

from grea.features.analyze import engine_code
from grea.recovery.sources.compiled import ParseError
from grea.recovery.sources.containers import entries
from grea.recovery.sources.creator_versions import VERSION, select
from grea.recovery.sources.engine_facts import inspect as engine_facts

HEAD = 32 * 1024 * 1024
UNITY_MAGIC = (b"UnityFS\0", b"UnityWeb\0", b"UnityRaw\0", b"UnityWebData1.0")
UNITY_VERSION = re.compile(rb"unityVersion[\"']?\s*[:=]\s*[\"'](\d+\.\d+\.\d+[a-z]\d+(?:c\d+)?)[\"']")
UNITY_WEB = re.compile(r"\.unityweb(\.|$)")
CREATOR_2 = ("cocos2d-js-min.js", "cocos2d-js.js", "libcocos2djs.so")
LAYA_FILES = ("laya.core.js", "laya.core.min.js")
LAYA_CONTENT = (".lmat", ".lani", ".lh")  # an unpacked game without its code
OTHER_ENGINES = (("Egret", ("egret.js", "egret.min.js", "egret.web.min.js")),)
ASSUMED_2 = "cocos-2.4-bundle"
PLUGIN = "creator-engine-plugin"  # the version of the engine plugin the mini game runs on


class Stop(Exception):
    """The source cannot be converted as given; ``next`` is the command that resolves it, when one exists."""

    def __init__(self, code, message, *, evidence=(), next=None):
        super().__init__(message)
        self.code, self.message, self.evidence, self.next = code, message, list(evidence), next


def _wxapkg_names(source):
    """Names declared by a plain wxapkg index; the converter's own reader validates the payloads."""
    with source.open("rb") as stream:
        header = stream.read(18)
        if len(header) != 18 or header[0] != 0xBE or header[13] != 0xED:
            return None
        names = []
        for _ in range(min(struct.unpack_from(">I", header, 14)[0], 50000)):
            size = stream.read(4)
            length = struct.unpack(">I", size)[0] if len(size) == 4 else 0
            if not 0 < length <= 4096:
                return names
            names.append(stream.read(length).decode("utf-8", errors="replace").lstrip("/"))
            stream.seek(8, 1)
        return names


def _directory_names(source):
    names = []
    for folder, _, files in os.walk(source):
        base = Path(folder).relative_to(source)
        names.extend((base / name).as_posix() for name in files)
        if len(names) > 50000:
            break
    return sorted(names)


def package_folder(source):
    """The mini-game packages of a folder that holds nothing else: the main package and its subpackages."""
    if not source.is_dir():
        return []
    files = [path for path in sorted(source.rglob("*")) if path.is_file() and path.name != ".DS_Store"]
    return files if files and all(path.suffix.lower() == ".wxapkg" for path in files) else []


def contents(source):
    """(name, bytes) of every file of a source; the packages of a folder are read as the one game they are."""
    packages = package_folder(source)
    if not packages:
        yield from entries(source)
        return
    seen = set()
    for package in packages:
        for name, raw in entries(package):
            if name not in seen:
                seen.add(name)
                yield name, raw


def _unity_evidence(source, names):
    found = [name for name in names if "assets/bin/Data/" in "/" + name or UNITY_WEB.search(name.lower())
             or name.endswith(("libil2cpp.so", "libunity.so", "global-metadata.dat"))]
    if not found and source.is_dir():
        for name in names:
            if Path(name).suffix.lower() in ("", ".bundle", ".unity3d", ".ab", ".assets"):
                if not (source / name).is_file():
                    continue  # inside a package of the folder
                with (source / name).open("rb") as stream:
                    if stream.read(16).startswith(UNITY_MAGIC):
                        found.append(name)
                        break
    return found[:5]


def _unity(evidence):
    return Stop("SOURCE_UNITY_NOT_SUPPORTED", "这是 Unity 来源，但里面没有微信小游戏的主数据或 WebAssembly（*.unityweb）。"
                "小游戏请给出主包和全部分包所在的目录；安装包和单独的资源包请按 Unity 来源的步骤手动转换。", evidence=evidence, next=["commands", "source", "convert"])


def _minigame(source, evidence):
    """Identity of a Unity or Tuanjie mini game: its packages hold WebGL data or WebAssembly, or the code that loads them."""
    version, facts = _inventory(source, UNITY_VERSION)
    return dict(engine="unity", engineVersion=version, sourceProfile=None, basis="evidence", evidence=evidence[:5], **facts)


def _laya(source, version, evidence):
    """Identity of a LayaAir 2.x game."""
    if version and not version.startswith(("1.", "2.")):
        raise Stop("SOURCE_ENGINE_NOT_SUPPORTED", f"这是 LayaAir {version} 来源，流程命令只支持 LayaAir 2.x。", evidence=evidence[:5],
                   next=["commands", "source", "convert-laya-game"])
    return dict(engine="laya", engineVersion=version, sourceProfile=None, basis="evidence", evidence=evidence[:5], **_inventory(source)[1])


def _inventory(source, pattern=None):
    """(the first version that a script names, content identity) of a source."""
    inventory, version, count, size = hashlib.sha256(), None, 0, 0
    for name, raw in contents(source):
        count, size = count + 1, size + len(raw)
        inventory.update(_line(name, raw))
        if pattern and version is None and name.endswith(".js") and (match := pattern.search(raw)):
            version = match[1].decode()
    return version, dict(files=count, bytes=size, sha256=inventory.hexdigest())


def _not_supported(engine, evidence):
    return Stop("SOURCE_ENGINE_NOT_SUPPORTED", f"这是 {engine} 来源，流程命令暂时不支持。",
                evidence=evidence, next=["commands", "source", "convert"])


def _other_engine(source, remote, only=None):
    """Stop with the engine's name when only the code of the package tells it.

    A Unity mini game may keep all its data on a server: with its downloads given, its identity is returned."""
    files = [(name, raw) for name, raw in contents(source) if name.endswith((".js", *engine_code.CONFIGS))]
    members = [SimpleNamespace(name=Path(name).name, location=name, read=lambda raw=raw: raw) for name, raw in files]
    found = engine_code.declared(members, [(name, raw.decode("utf-8", errors="replace")) for name, raw in files if name.endswith(".js")])
    for engine, label in (("unity", "Unity"), ("laya", "LayaAir"), ("egret", "Egret")):
        if engine in found and only in (None, engine):
            evidence = [location for location, _, _ in found[engine].evidence]
            if engine == "laya":
                return _laya(source, found[engine].version, evidence)
            if engine != "unity":
                raise _not_supported(label, evidence)
            if remote:
                return _minigame(source, evidence)
            raise Stop("SOURCE_UNITY_NOT_SUPPORTED", "这是 Unity 小游戏，但包里只有代码，主数据在服务器上。用 --remote 给出下载缓存再转换。",
                       evidence=evidence, next=["workflow", "to-project", "--source", str(source), "--remote", "下载缓存", "--output", "目录"])
    return None


def _encrypted(package):
    return Stop("SOURCE_ENCRYPTED", "这是微信加密包。确认有权处理后，用它的 AppID 解密，再以解密后的包作为来源。",
                evidence=["V1MMWX", package.name], next=["source", "decrypt-v1mmwx-wxapkg", "APPID", str(package),
                                                         str(package.with_name(package.stem + "-plain.wxapkg"))])


def _container(source):
    """Names inside the source, after stopping on everything that is not a Creator input."""
    if source.is_dir():
        if (source / "ProjectSettings/ProjectVersion.txt").is_file():
            raise Stop("SOURCE_IS_UNITY_PROJECT", "这已经是 Unity 工程，不需要转换。",
                       evidence=["ProjectSettings/ProjectVersion.txt"],
                       next=["project", "inspect", "--project", str(source)])
        if folder := package_folder(source):
            names = []
            for package in folder:
                with package.open("rb") as stream:
                    encrypted = stream.read(6) == b"V1MMWX"
                if encrypted:
                    raise _encrypted(package)
                found = _wxapkg_names(package)
                if found is None:
                    raise Stop("SOURCE_UNKNOWN", f"无法识别这个文件：{package.name}。", evidence=[package.name],
                               next=["analyze", "inspect-target", "--path", str(package)])
                names += found
            return sorted(set(names))
        names = _directory_names(source)
        packages = [name for name in names if name.lower().endswith((".wxapkg", ".apk"))]
        if packages and len(packages) == len(names):
            raise Stop("SOURCE_IS_PACKAGE_FOLDER", "目录里只有安装包。APK 请直接作为来源；微信小游戏的主包和分包请放在只有 wxapkg 的目录里。",
                       evidence=packages[:5], next=["workflow", "to-project", "--source", packages[0], "--output", "目录"])
        return names
    with source.open("rb") as stream:
        head = stream.read(32)
    if head.startswith(b"V1MMWX"):
        raise _encrypted(source)
    if head.startswith(UNITY_MAGIC):
        raise _unity([source.name])
    if head.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
        inner = [name for name in names if name.lower().endswith(".apk")]
        if inner:
            raise Stop("SOURCE_IS_SPLIT_PACKAGE", "这是含多个 APK 的安装包，请先解包。", evidence=inner[:5],
                       next=["source", "unpack-xapk", str(source), "--output", "目录"])
        suffix = ".apk"
    else:
        names, suffix = _wxapkg_names(source), ".wxapkg"
        if names is None:
            raise Stop("SOURCE_UNKNOWN", "无法识别这个文件。支持 wxapkg、APK 和解包后的目录。", evidence=[head[:16].hex()],
                       next=["analyze", "inspect-target", "--path", str(source)])
    if source.suffix.lower() != suffix:
        raise Stop("SOURCE_SUFFIX", f"内容是 {suffix[1:]} 包，但扩展名不是 {suffix}。请复制一份并改为 {suffix}。",
                   evidence=[source.name])
    return names


def _json(raw):
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _entry_evidence(name, raw, temporary):
    """Creator evidence of one file, under the converter's rules (``recovery.pipeline.package``)."""
    base, found = Path(name).name, []
    if base in engine_code.CONFIGS:
        found.extend(dict(path=name, kind=PLUGIN, version=version) for engine, version, _ in engine_code.plugins(raw, name)
                     if engine == "cocos" and version)
    data = _json(raw) if base.endswith(".json") else None
    if data is not None:
        version = str(data.get("version", ""))
        if base == "project.json" and version.startswith("2.") and VERSION.fullmatch(version):
            found.append(dict(path=name, kind="editable-cocos-project", version=version))
        creator = data.get("creator")
        version = creator.get("version") if base == "package.json" and isinstance(creator, dict) else None
        if isinstance(version, str) and version.startswith("3.") and VERSION.fullmatch(version):
            found.append(dict(path=name, kind="editable-creator3-project", version=version))
        if base.startswith("settings.") and VERSION.fullmatch(str(data.get("CocosEngine", ""))):
            found.append(dict(path=name, kind="creator-published-settings", version=data["CocosEngine"]))
        if isinstance(data.get("uuids"), list) and isinstance(data.get("name"), str):
            found.append(dict(path=name, kind="cocos-bundle-config", version=data.get("engineVersion", "unknown")))
    if b"cc._RF.push" in raw[:HEAD] or b"cc.Class(" in raw[:HEAD]:
        found.append(dict(path=name, kind="cocos-script-marker", version="unknown"))
    if base in CREATOR_2:
        found.append(dict(path=name, kind="cocos-engine-name", version="unknown"))
    legacy = all(key in raw for key in (b"_CCSettings", b"packedAssets", b"md5AssetsMap"))
    if base.endswith(".js") and (legacy or b"ENGINE_VERSION" in raw):
        script = Path(temporary) / "engine.js"
        script.write_bytes(raw)
        try:
            try:
                facts = engine_facts(script, include_settings=legacy)
            except ValueError:
                facts = engine_facts(script) if legacy else None
        except ValueError:
            facts = None  # The converter records the same script as pending evidence.
        for settings in (facts or {}).get("settings", []):
            value = settings["data"]
            if (isinstance(value.get("uuids"), list) and isinstance(value.get("packedAssets"), dict)
                    and isinstance(value.get("md5AssetsMap"), dict)):
                found.append(dict(path=name, kind="legacy-creator-settings"))
        found.extend(dict(path=name, kind="creator-engine-literal", version=fact["version"])
                     for fact in (facts or {}).get("facts", []))
    return found


def _line(name, raw):
    return f"{name}\0{hashlib.sha256(raw).hexdigest()}\n".encode()


def digest(source):
    """Content identity of a source, equal to ``identify(source)["sha256"]``."""
    inventory = hashlib.sha256()
    for name, raw in contents(Path(source)):
        inventory.update(_line(name, raw))
    return inventory.hexdigest()


def _creator(source, names, declared, remote):
    evidence, inventory = [], hashlib.sha256()
    count = size = 0
    with tempfile.TemporaryDirectory(prefix="grea-identify-") as temporary:
        temporary = Path(temporary).resolve()
        for name, raw in contents(source):
            count, size = count + 1, size + len(raw)
            inventory.update(_line(name, raw))
            evidence.extend(_entry_evidence(name, raw, temporary))
    if not evidence:
        if found := _other_engine(source, remote):
            return found
        raise Stop("SOURCE_UNKNOWN", "没有找到 Cocos、Unity 等引擎的标记，无法判断来源。", evidence=names[:5],
                   next=["analyze", "inspect-target", "--path", str(source)])
    profile, basis = declared, "declared" if declared else "evidence"
    if plugin := next((row["version"] for row in evidence if row["kind"] == PLUGIN), None):
        # The converter does not read plugin declarations. It is told the version unless it finds one by itself, for
        # example in a script of the open data context: it refuses a declared version that differs from its own.
        own = [row for row in evidence if row["kind"] != PLUGIN]
        if any(row.get("version") not in (None, "unknown") for row in own):
            evidence = own
        else:
            profile = declared or f"cocos-{plugin}-bundle"
    route = select(evidence, profile)
    if route is None:
        if any(Path(name).name in CREATOR_2 for name in names):
            profile, basis = ASSUMED_2, "assumed"
            route = select(evidence, profile)
        else:
            raise Stop("SOURCE_VERSION_UNKNOWN", "是 Cocos 来源，但包里没有引擎版本，也分不清 2.x 还是 3.x。"
                       "确认是 2.x 时，加上 --source-profile cocos-2.4-bundle；3.x 需要补上含 CocosEngine 的 settings 文件。",
                       evidence=[f"{row['kind']}: {row['path']}" for row in evidence[:5]],
                       next=["workflow", "to-project", "--source", str(source), "--output", "目录", "--source-profile", ASSUMED_2])
    version = route["sourceVersion"]
    if route["baselineId"] == "38" and (version is None or all(row.get("version") != version for row in evidence)):
        raise Stop("SOURCE_VERSION_UNKNOWN", "Cocos 3.x 必须有原始版本声明。请补上发布包里含 CocosEngine 的 settings 文件。",
                   evidence=[f"{row['kind']}: {row['path']}" for row in evidence[:5]])
    proof = [row for row in evidence if row.get("version") not in (None, "unknown")] or evidence
    return dict(engine="cocos", engineVersion=version, baseline=route["baseline"], sourceProfile=profile,
                basis=basis, evidence=[f"{row['kind']}: {row['path']}" for row in proof[:5]],
                files=count, bytes=size, sha256=inventory.hexdigest())


def identify(source, source_profile=None, remote=False):
    """Return the identity of a convertible source, or raise ``Stop``. ``remote``: its downloads are given as well."""
    source = Path(source)
    if not source.exists():
        raise Stop("SOURCE_MISSING", "来源不存在。", evidence=[source.name])
    names = _container(source)
    if unity := _unity_evidence(source, names):
        if web := [name for name in names if UNITY_WEB.search(name.lower())]:
            return _minigame(source, web)
        raise _unity(unity)
    lower = {Path(name).name.lower() for name in names}
    for engine, markers in OTHER_ENGINES:
        if found := [name for name in markers if name in lower]:
            raise _not_supported(engine, found)
    if found := [name for name in names if Path(name).name.lower() in LAYA_FILES]:
        return _other_engine(source, remote, "laya") or _laya(source, None, found)
    if found := [name for name in names if name.lower().endswith(LAYA_CONTENT)]:
        return _other_engine(source, remote, "laya") or _laya(source, None, found)
    try:
        return _creator(source, names, source_profile, remote)
    except ParseError as error:
        raise Stop(getattr(error, "code", "SOURCE_INVALID"), str(error)) from error
