"""Identify the technology stack, platform facts and scale of an original game package, without unpacking it.

Every conclusion names its evidence. A value that cannot be read is reported as unknown with a reason, never as 0.
Protections are only reported as present; nothing is decrypted or bypassed.
"""

import base64
import bisect
import fnmatch
import gzip
import json
import re
import struct
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from grea import __version__
from grea.contracts.analysis import CONTRACT
from grea.kernel.asset_census import Census, LABELS, kind_of

from . import android, cocos_files, engine_code, game_code, js_values, laya_files, unity_files, unity_remote
from .package_reader import Blocked, Package, sha256_file
from .remote import RemoteFiles, bundle_configs, bundle_server

RULES = Path(__file__).with_name("stack-rules.json")
TEXT_FILE, TEXT_TOTAL = 32 * 1024 ** 2, 512 * 1024 ** 2
SERIALIZED_READ = 512 * 1024 ** 2
WEB_DATA_BYTES = 1024 ** 3
BUNDLE_SUFFIXES = (".unity3d", ".ab", ".assetbundle", ".bundle", ".assets", ".unityweb", ".data", ".bytes", "")
UNITY_HEADS = (b"UnityFS\0", *unity_files.WEB_DATA)
NOT_SERIALIZED = (".json", ".config", ".ress", ".resource", ".txt", ".xml", ".dll", ".dat", ".so", ".manifest")
BUILTIN = ("unity default resources", "unity_default_resources", "unity_builtin_extra")
LEVEL = re.compile(r"(^|/)level\d+$")
SPLIT = re.compile(r"\.split(\d+)$")
LOCALE = re.compile(r"^(?:[a-z]{2}|[a-z]{2}[-_][A-Za-z]{2,4})$")
LOCALE_FOLDER = re.compile(r"(^|/)(i18n|lang|langs|language|languages|locale|locales|localization|l10n)/", re.I)
SERIALIZERS = ("network.protobuf-csharp", "network.protobuf-net", "network.protobufjs", "network.messagepack", "network.grpc")
PROTOCOL_NAME = re.compile(r"^[A-Z][A-Za-z0-9_]*?(Req|Request|Rsp|Resp|Response|Ack|Ntf|Notify|Push)$")
UNITY_PLATFORMS = {13: "Android", 20: "WebGL", 9: "iOS", 2: "macOS", 19: "Windows"}
COCOS2_NAMES = ("cocos2d-js-min.js", "cocos2d-js.js", "cocos2d-jsb.js", "libcocos2djs.so")
COCOS3_NAMES = ("libcocos.so", "cc.js")
LAYA_NAMES = ("laya.core.js", "laya.core.min.js", "laya.js")
EGRET_NAMES = ("egret.js", "egret.min.js", "egret.web.js", "egret.web.min.js")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def issue(code, message, **extra):
    return dict(code=code, message=message, **{key: value for key, value in extra.items() if value is not None})


# Creator parts every build carries; they are reported with the engine, not as findings of the game.
COCOS_DEFAULTS = ("language.typescript", "resource-loading.cocos-bundle", "animation.particle-cocos", "language.javascript",
                  "packing.cocos-bundle", "network.websocket")
FORMATS = {"json": "JSON", "text": "文本", "protobuf-descriptor": "protobuf 描述", "encoded": "编码过"}
MINIGAME_RULES = ("sdk.ads.wechat", "sdk.payment.wechat-minigame", "sdk.login.wechat-minigame", "sdk.ads.bytedance-minigame")
# What to give so that an uncovered item is covered next time.
NEEDS = {"COCOS_BUNDLES_REMOTE": "用 --remote 给出远程资源缓存（微信 gamecaches 目录、URL 索引文件）或 CDN 镜像目录",
         "COCOS_BUNDLES_NOT_COVERED": "用 --remote 给出含这些资源包配置的缓存或 CDN 镜像",
         "REMOTE_BUNDLE_MISSING": "用 --remote 给出含这个资源包配置的缓存或 CDN 镜像",
         "UNITY_SERIALIZED_UNREAD": "主数据和资源包在服务器上时，用 --remote 给出微信的下载缓存（__GAME_FILE_CACHE 目录）或 CDN 镜像",
         "COCOS_BUNDLES_MISSING": "给出含资源包配置（config.json）的完整包或远程资源",
         "TEXT_NEEDS_IMPORTS": "给出含 Prefab import 文件的 CDN 镜像（--remote）",
         "PROTOCOL_NOT_FOUND": "给出协议定义、抓包记录或带消息号的游戏代码",
         "UNITY_OBJECT_CONTENT_NOT_READ": "运行 grea analyze gameplay-evidence，它读取界面文字并关联到 Prefab 和场景",
         "ENGINE_IDENTIFY_ONLY": "这个引擎的资源计数尚未实现",
         "LAYA_CONTENT_NOT_GIVEN": "用 --remote 给出游戏的下载缓存（微信 gamecaches 目录、URL 索引文件）或 CDN 镜像目录；游戏自己的打包文件要先拆开",
         "MINIGAME_FIELD_MISSING": "从小游戏发布平台核对",
         "PACKAGES_ENCRYPTED": "用 grea source decrypt-v1mmwx-wxapkg 解密后重新分析",
         "SUBPACKAGES_MISSING": "把主包和分包放进同一个目录再分析"}


class Scan:
    def __init__(self, package, remote=None):
        self.package = package
        self.remote = remote or RemoteFiles()
        self.bundles, self.regions = [], {}
        self.evidence, self._evidence = [], {}
        self.tokens = {}          # class-like names -> first location
        self.texts = []           # (location, text) of script files
        self.stack, self.metrics, self.follow, self.limitations, self.media = [], [], [], [], []
        self.platform = {}
        self.census = Census()
        self.facts = {}
        self.declared = {}        # engine -> engine_code.Declared, from the scripts and the mini-game configuration

    # -- evidence --------------------------------------------------------------------------------------------------

    def cite(self, location, kind, detail=None):
        key = (location, kind, detail)
        if key not in self._evidence:
            row = dict(id=f"e{len(self.evidence) + 1}", location=location, kind=kind)
            if detail:
                row["detail"] = str(detail)[:500]
            self.evidence.append(row)
            self._evidence[key] = row["id"]
        return self._evidence[key]

    def token(self, name, location):
        if name and len(name) < 512:
            self.tokens.setdefault(name, location)

    def finding(self, category, name, *, basis, confidence, evidence=(), value=None, version=None, rule=None,
                reason=None, id=None, origin=None):
        row = dict(id=id or f"{category}.{len(self.stack) + 1}", category=category, name=name, basis=basis,
                   confidence=confidence, evidence=list(evidence))
        for key, item in (("value", value), ("version", version), ("rule", rule), ("reason", reason), ("origin", origin)):
            if item is not None:
                row[key] = item
        return row

    def metric(self, id, category, label, *, count=None, bytes=None, files=None, basis, confidence, method,
               evidence=(), reason=None, breakdown=None):
        if basis == "unknown":
            count = None
        row = dict(id=id, category=category, label=label, count=count, bytes=bytes, files=files, basis=basis,
                   confidence=confidence, method=method, evidence=list(evidence))
        if reason:
            row["reason"] = reason
        if breakdown:
            row["breakdown"] = breakdown
        self.metrics.append(row)
        return row

    def unknown(self, id, category, label, code, message, method="—", **extra):
        return self.metric(id, category, label, basis="unknown", confidence="low", method=method,
                           reason=issue(code, message), **extra)

    # -- passes ----------------------------------------------------------------------------------------------------

    def inventory(self):
        members = self.package.members
        self.names = {PurePosixPath(m.path).name.lower() for m in members}
        self.abis, self.libraries = {}, []
        for member in members:
            head = b""
            name = member.name.lower()
            if "." not in name or PurePosixPath(name).suffix in (".bytes", ".data", ".bundle", ".ab", ".unity3d"):
                try:
                    head = member.read(16) if member.size else b""
                except (OSError, ValueError):
                    head = b""
            elif member.size > 32 and kind_of(member.path) in ("other", "text", "archive"):
                # Mini games store bundles under names such as ui.bin or ui.txt, because servers refuse other types.
                try:
                    head = member.read(18)
                except (OSError, ValueError):
                    head = b""
                head = head if head.startswith(UNITY_HEADS) else b""
            member.head = head
            if not member.container and member.path in self.package.packages:
                continue  # its members are counted instead
            self.census.add_file(member.path, member.size, head, member.location)
            parts = member.path.split("/")
            if len(parts) == 3 and parts[0] == "lib" and name.endswith(".so"):
                self.abis.setdefault(parts[1], []).append(member)
                self.libraries.append(member)
        return self

    def android(self):
        manifests = [m for m in self.package.members if m.path == "AndroidManifest.xml"]
        if not manifests:
            return
        base = None
        for member in manifests:
            try:
                facts = android.manifest_facts(member.read())
            except (ValueError, struct.error, IndexError) as error:
                self.follow.append(issue("MANIFEST_UNREADABLE", f"{member.location} 读不出：{error}"))
                continue
            for component in facts["components"]:
                self.token(component["name"], member.location)
                self.facts.setdefault("components", []).append((component["name"], member.location))
            for name in facts["metaData"]:
                self.facts.setdefault("meta", []).append((name, member.location))
            for name in facts["permissions"]:
                self.facts.setdefault("permissions", []).append((name, member.location))
            if not facts.get("split") and base is None:
                base = (member, facts)
        if base is None:
            return
        member, facts = base
        where = member.location

        def fact(field, value, attribute):
            if value is None:
                self.platform[field] = self.finding("platform", field, basis="unknown", confidence="low", reason=issue(
                    "MANIFEST_FIELD_MISSING", f"AndroidManifest 里没有 {attribute}。"))
            else:
                self.platform[field] = self.finding("platform", field, basis="fact", confidence="high", value=value,
                                                    evidence=[self.cite(f"{where}#{attribute}", "android-manifest", value)])
        fact("packageName", facts["package"], "package")
        fact("versionName", facts["versionName"], "versionName")
        fact("versionCode", facts["versionCode"], "versionCode")
        fact("minSdk", facts["minSdk"], "uses-sdk/minSdkVersion")
        fact("targetSdk", facts["targetSdk"], "uses-sdk/targetSdkVersion")
        permissions = sorted({name for name, _ in self.facts.get("permissions", [])})
        self.platform["permissions"] = self.finding("platform", "permissions", basis="fact", confidence="high",
                                                    value=permissions, evidence=[self.cite(f"{where}#uses-permission", "android-manifest", f"{len(permissions)} 项")])
        if facts["orientations"]:
            self.platform["orientation"] = self.finding("platform", "orientation", basis="fact", confidence="high",
                                                        value=sorted(set(facts["orientations"])),
                                                        evidence=[self.cite(f"{where}#activity/screenOrientation", "android-manifest")])
        label = facts["label"]
        if isinstance(label, str) and not label.startswith("@"):
            self.platform["label"] = self.finding("platform", "label", basis="fact", confidence="high", value=label,
                                                  evidence=[self.cite(f"{where}#application/label", "android-manifest")])
        self.signatures()
        self.resources()
        self.dex()
        self.icon()

    def signatures(self):
        rows, evidence, errors = [], [], []
        for container in self.package.apks:
            name = container or self.package.source.name
            for member in self.package.members:
                if member.container == container and re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC)", member.path):
                    try:
                        for certificate in android.pkcs7_certificates(member.read()):
                            rows.append(dict(apk=name, scheme="v1", sha256=android.fingerprint(certificate)))
                            evidence.append(self.cite(member.location, "signature-v1"))
                    except (ValueError, IndexError) as error:
                        errors.append(f"{member.location}: {error}")
            with self.package.apk_stream(container) as stream:
                if stream is None:
                    continue
                try:
                    for scheme, certificates in android.signing_block(stream).items():
                        for certificate in certificates:
                            rows.append(dict(apk=name, scheme=scheme, sha256=android.fingerprint(certificate)))
                        evidence.append(self.cite(f"{container + '!' if container else ''}APK Signing Block", "signature-" + scheme))
                except (ValueError, struct.error) as error:
                    errors.append(f"{name}: {error}")
        unique = {(row["apk"], row["scheme"], row["sha256"]): row for row in rows}
        if unique:
            self.platform["signatures"] = self.finding("platform", "signatures", basis="fact", confidence="high",
                                                       value=list(unique.values()), evidence=evidence)
        else:
            self.platform["signatures"] = self.finding("platform", "signatures", basis="unknown", confidence="low",
                                                       reason=issue("SIGNATURE_NOT_FOUND", "没有找到 v1 证书或 v2/v3 签名块。" + "；".join(errors)[:400]))

    def resources(self):
        tables = [m for m in self.package.members if m.path == "resources.arsc"]
        found, evidence = set(), []
        for member in tables:
            try:
                found.update(android.locales(member.read()))
                evidence.append(self.cite(member.location, "android-resources"))
            except (ValueError, struct.error, IndexError):
                continue
        game = self.game_languages()
        if found or game:
            value = dict(androidResources=sorted(found), gameFiles=sorted(game))
            self.platform["languages"] = self.finding(
                "platform", "languages", basis="inference", confidence="medium", value=value,
                evidence=evidence + [self.cite(location, "locale-file") for location in list(game.values())[:5]],
                reason=issue("LANGUAGES_INDIRECT", "Android 资源的语言包含依赖库自带的翻译；游戏文字的语言按语言文件名推断，未读文字内容。"))

    def game_languages(self):
        found = {}
        for member in self.package.members:
            if LOCALE_FOLDER.search(member.path):
                stem = PurePosixPath(member.path).name.split(".")[0]
                if LOCALE.fullmatch(stem):
                    found.setdefault(stem.replace("_", "-"), member.location)
        return found

    def dex(self):
        defined, files, size = 0, 0, 0
        app = (self.platform.get("packageName") or {}).get("value") or ""
        short = total = 0
        for member in self.package.members:
            if not re.fullmatch(r"classes\d*\.dex", member.path):
                continue
            try:
                data = member.read()
                names = android.dex_classes(data)
                defined += android.dex_defined(data)
            except (ValueError, struct.error, IndexError):
                continue
            files, size = files + 1, size + member.size
            for name in names:
                self.token(name, member.location)
                if app and name.startswith(app + ".") and "$" not in name:
                    total += 1
                    short += len(name.rsplit(".", 1)[-1]) <= 2
        if files:
            self.metric("code.dex", "code", "Android 层 Java/Kotlin 类", count=defined, bytes=size, files=files,
                        basis="exact", confidence="high", method="DEX 文件头的类定义数",
                        evidence=[self.cite("classes*.dex", "dex", f"{files} 个文件")])
        if total >= 20 and short / total > 0.3:
            self.stack.append(self.finding("protection.obfuscation", "Android 代码混淆（R8/ProGuard 一类）",
                                           basis="inference", confidence="medium", value=f"{short}/{total} 个类名不超过 2 个字符",
                                           evidence=[self.cite("classes*.dex", "dex-names", f"{short}/{total}")]))

    def icon(self):
        candidates = [m for m in self.package.members if m.path.startswith("res/") and m.path.endswith(".png")
                      and re.search(r"(app_icon|ic_launcher)", m.path) and m.size <= 256 * 1024]
        if candidates:
            member = max(candidates, key=lambda m: m.size)
            self.media.append(dict(id="icon", kind="icon", mime="image/png",
                                   data=base64.b64encode(member.read()).decode(),
                                   evidence=[self.cite(member.location, "icon", "按文件名推断的应用图标")]))

    # -- engines ---------------------------------------------------------------------------------------------------

    def unity_marked(self):
        return any(m.path.startswith(("assets/bin/Data/", "Data/")) or m.name.lower() in ("libunity.so", "libil2cpp.so")
                   or ".unityweb" in m.name.lower() or getattr(m, "head", b"").startswith((b"UnityFS", b"UnityWeb", b"TuanjieWeb"))
                   for m in self.package.members) or "unity" in self.declared

    def unity(self):
        downloaded, self.unity_pictures, files, size = unity_remote.members(self.remote)
        self.package.members.extend(downloaded)
        self.facts["unityRemote"] = dict(files=files, bytes=size, unity=len(downloaded))
        self.webdata()
        self.unity_state = dict(classes=Counter(), bytes=Counter(), scripts={}, behaviours=Counter(), files={},
                                bundlePaths=[], bundlePrefabs={}, resources=[], versions=Counter(), builtinVersions=Counter(), platforms=Counter(), failures=[],
                                levels=0, read=0, streams=Counter(), bundles=0, cabs=set(), compression=Counter(), resourceSizes={})
        files = self.serialized_members()
        for location, data_or_member, joined in files:
            self.read_serialized(location, data_or_member)
        for member in self.package.members:
            if member.head.startswith(b"UnityFS") or (member.name.lower().endswith(BUNDLE_SUFFIXES[:-1]) and member.size > 32
                                                      and member.read(8).startswith(b"UnityFS")):
                self.read_bundle(member)
        self.leave_out_unity_packages()
        self.il2cpp()
        self.managed()

    def leave_out_unity_packages(self):
        """Unity 6.7 ships Resources of its own packages in every Player, such as payment logos; they are not the game's."""
        state = self.unity_state
        own = {(file, target) for path, file, target, _ in state["resources"] if path.startswith("com.unity.")}
        for file, target in own:
            class_id = state["files"].get(file, {}).get(target)
            if class_id is not None:
                state["classes"][class_id] -= 1
                state["bytes"][class_id] -= state["resourceSizes"].get(target, 0) if file == "resources.assets" else 0
        state["resources"] = [row for row in state["resources"] if not row[0].startswith("com.unity.")]

    def webdata(self):
        """Members of WebGL data files (UnityWebData1.0 or TuanjieWebData1.0), plain or gzip; brotli is left as a follow-up."""
        from .package_reader import Member
        added = []
        rows = [m for m in self.package.members if ".data" in m.name.lower() and m.size <= WEB_DATA_BYTES
                or "unityweb" in m.name.lower() and not unity_files.WEB_CODE.search(m.name) and m.size <= WEB_DATA_BYTES]
        for member in unity_remote.unique_data(rows):
            lower = member.name.lower()
            head = member.read(18)
            data = None
            if head.startswith(unity_files.WEB_DATA):
                data = member.read()
            elif head.startswith(b"\x1f\x8b"):
                try:
                    data = gzip.decompress(member.read())
                except OSError:
                    data = None
            elif not head.startswith(b"UnityFS") and (lower.endswith(".br") or "webgl.data" in lower or ".data.unityweb" in lower):
                data = unity_files.brotli_data(member.read(), WEB_DATA_BYTES)
                if data is None:
                    self.follow.append(issue("UNITY_WEBDATA_COMPRESSED", f"{member.location} 是压缩过的 WebGL 数据，格式没有认出，"
                                                                           "其中的对象没有计数。"))
                    continue
            try:
                files = unity_files.web_data(data) if data else None
            except struct.error:
                self.follow.append(issue("UNITY_WEBDATA_DAMAGED", f"{member.location} 的文件表不完整，其中的对象没有计数。"))
                continue
            for name, blob in files or ():
                row = Member(name, len(blob), member.location, lambda limit, blob=blob: blob if limit is None else blob[:limit])
                row.head = blob[:16]
                added.append(row)
        self.package.members.extend(added)

    def serialized_members(self):
        """(location, bytes or member) of every serialized file outside bundles; split files are joined."""
        members = self.package.members
        splits, rows = {}, []
        for member in members:
            lower = member.name.lower()
            match = SPLIT.search(member.path)
            if match:
                splits.setdefault((member.container, member.path[:match.start()]), []).append((int(match[1]), member))
                continue
            if lower.endswith(NOT_SERIALIZED) or member.head.startswith(b"UnityFS") or member.size < 48:
                continue
            if not (member.path.startswith(("assets/bin/Data/", "Data/")) or member.container.endswith((".data", ".unityweb"))
                    or "data" in member.container.lower()):
                continue
            head = member.read(48)
            if _serialized_head(head, member.size):
                rows.append((member.location, member, False))
        for (container, path), parts in splits.items():
            parts.sort(key=lambda item: item[0])
            if sum(part.size for _, part in parts) > SERIALIZED_READ:
                self.unity_state["failures"].append(dict(location=path, reason="拆分文件过大，没有合并读取"))
                continue
            data = b"".join(part.read() for _, part in parts)
            if _serialized_head(data[:48], len(data)):
                rows.append(((container + "!" if container else "") + path, data, True))
        return rows

    def read_serialized(self, location, source, reader=None):
        state = self.unity_state
        name = location.rsplit("!", 1)[-1].rsplit("/", 1)[-1]
        try:
            if isinstance(source, (bytes, bytearray)):
                data = source
            else:
                head = source.read(48)
                end, _ = unity_files.serialized_size(head)
                data = source.read(end if source.size > SERIALIZED_READ else None)
            info = unity_files.serialized(data)
        except (ValueError, struct.error, IndexError, OSError) as error:
            state["failures"].append(dict(location=location, reason=str(error)[:200]))
            return
        state["read"] += 1
        builtin = any(part in location for part in BUILTIN)
        if info.unity and info.unity not in ("0.0.0",):
            # The engine's own resource files are older than the engine that ships them.
            state["builtinVersions" if builtin else "versions"][info.unity] += 1
        state["platforms"][info.platform] += 1
        objects, container = {}, []
        for path_id, class_id, start, size, script in info.objects:
            objects[path_id] = class_id
            if builtin:
                continue
            state["classes"][class_id] += 1
            state["bytes"][class_id] += size
            blob = data[start:start + size] if start + size <= len(data) else None
            if class_id == 115 and blob is not None:
                try:
                    state["scripts"][(name, path_id)] = unity_files.mono_script(blob)
                except (ValueError, struct.error, IndexError):
                    pass
            elif class_id == 114 and 0 <= script < len(info.scripts):
                index, script_id = info.scripts[script]
                target = name if index == 0 else (info.externals[index - 1].rsplit("/", 1)[-1] if index - 1 < len(info.externals) else "?")
                state["behaviours"][(target, script_id)] += 1
            elif class_id == 142 and blob is not None:
                try:
                    container = unity_files.asset_bundle_paths(blob)
                    state["bundlePaths"].extend((path, location) for path, _, _ in container)
                except (ValueError, struct.error, IndexError):
                    pass
            elif class_id == 147 and blob is not None:
                try:
                    for path, index, target in unity_files.resource_paths(blob):
                        external = name if index == 0 else (info.externals[index - 1].rsplit("/", 1)[-1] if 0 < index <= len(info.externals) else "?")
                        state["resources"].append((path, external, target, location))
                except (ValueError, struct.error, IndexError):
                    pass
        state["files"][name] = objects
        # Prefabs in the bundle's own list: by extension, or, when the addresses were shortened, by the object they name.
        for path, index, target in container:
            if path.endswith(".prefab") or (not PurePosixPath(path).suffix and index == 0 and objects.get(target) == 1):
                state["bundlePrefabs"][(location, target if index == 0 else path)] = path
        if name == "resources.assets" and not builtin:
            state["resourceSizes"].update({path_id: size for path_id, _, _, size, _ in info.objects})
        if LEVEL.search(location.rsplit("!", 1)[-1]):
            state["levels"] += 1
        if not builtin:
            self.cite(location, "unity-serialized", f"格式 {info.format}，{len(info.objects)} 个对象")

    def read_bundle(self, member):
        state = self.unity_state
        try:
            with member.open() as stream:
                def read(offset, size):
                    stream.seek(offset)
                    return stream.read(size)
                if stated := unity_files.bundle_version(read(0, 256)):
                    state["versions"][stated] += 0  # known even when the contents cannot be read
                container = unity_files.bundle(read)
                cabs = {node.path for node in container.nodes if node.flags & 4 and node.path.startswith("CAB-")}
                if cabs and cabs <= state["cabs"]:  # the name comes from the bundle's, so this is another version of one read
                    member.superseded = True
                    return
                state["cabs"] |= cabs
                state["bundles"] += 1
                state["compression"][container.compression] += 1
                for node in container.nodes:
                    lower = node.path.lower()
                    if lower.endswith(".ress"):
                        state["streams"]["image"] += node.size
                        continue
                    if lower.endswith(".resource"):
                        state["streams"]["audio"] += node.size
                        continue
                    if not node.flags & 4:
                        continue
                    end, _ = unity_files.serialized_size(container.node_bytes(node, 48))
                    meta = unity_files.serialized(container.node_bytes(node, end))
                    wanted = max((start + size for _, class_id, start, size, _ in meta.objects if class_id in (115, 142, 147)), default=end)
                    data = container.node_bytes(node, max(end, wanted))
                    self.read_serialized(f"{member.location}!{node.path}", data)
        except (ValueError, struct.error, IndexError, OSError, EOFError) as error:
            state["failures"].append(dict(location=member.location, reason=str(error)[:200]))

    def il2cpp(self):
        for member in self.package.members:
            if member.name != "global-metadata.dat":
                continue
            location = member.location
            try:
                info = unity_files.il2cpp_metadata(member.read())
            except (ValueError, struct.error) as error:
                self.stack.append(self.finding("protection.encryption", "IL2CPP 元数据不是标准格式", basis="inference",
                                               confidence="medium", value=str(error), evidence=[self.cite(location, "il2cpp-metadata")]))
                self.facts["il2cppUnreadable"] = location
                continue
            for name in info["names"]:
                self.token(name, location)
            self.facts["il2cpp"] = (info, location)

    def managed(self):
        rows = []
        for member in self.package.members:
            if "/Managed/" not in "/" + member.path or not member.name.endswith(".dll"):
                continue
            try:
                types, methods, names = unity_files.dotnet_tables(member.read())
            except (ValueError, struct.error, IndexError, AttributeError, TypeError):
                continue
            rows.append((member, types, methods))
            for name in names:
                self.token(name, member.location)
            self.token(member.name, member.location)
        self.facts["managed"] = rows

    def scripts(self):
        """Script sources for the string rules and the code metrics; contents are only searched, never run."""
        budget, js, lua = TEXT_TOTAL, [], []
        for member in self.package.members:
            lower = member.name.lower()
            if lower.endswith((".js", ".mjs")):
                if member.size <= TEXT_FILE and budget >= member.size:
                    text = member.read().decode("utf-8", errors="replace")
                    budget -= member.size
                    self.texts.append((member.location, text))
                    js.append((member, text.count("\n") + 1, len(text)))
                else:
                    js.append((member, None, None))
            elif lower.endswith((".lua", ".luac", ".lua.txt", ".lua.bytes")):
                head = member.read(4)
                lua.append((member, head.startswith((b"\x1bLua", b"\x1bLJ")) or not lower.endswith((".luac", ".bytes"))))
        self.facts["js"], self.facts["lua"] = js, lua
        self.declared = engine_code.declared(self.package.members, self.texts)
        # String rules look at module pieces, so a hit can tell engine code from the game's own code.
        self.pieces = []
        for location, text in self.texts:
            for piece, kind, _, start, end in game_code.regions(location, text):
                self.regions[piece] = kind
                self.pieces.append((piece, text, start, end))

    def game(self):
        """The game's own code: classes, systems, network, platform SDK and libraries."""
        facts = game_code.analyse(self.texts)
        if not facts:
            return
        self.facts["game"] = facts
        where = [self.cite(location, "game-code") for location, kind in list(self.regions.items()) if kind == "game"][:3]
        self.metric("code.game", "code", "游戏代码（类）", count=facts["classes"], bytes=facts["bytes"], basis="exact",
                    confidence="high", method="代码里注册的 Creator 类（_RF.push），不含引擎、适配层和第三方库",
                    evidence=where, breakdown=dict(lines=facts["lines"], statements=facts["statements"],
                                                   bytesByKind=facts["bytesByKind"]))
        self.metric("systems", "code", "系统", count=len(facts["systems"]), basis="estimate", confidence="medium",
                    method="按类名里的英文词归类；对不出含义的类按前缀原样列出", evidence=where,
                    breakdown=dict(systems={row["name"]: row["classes"] for row in facts["systems"]},
                                   unclassified=sum(row["classes"] for row in facts["unclassified"])))
        network = facts["network"]
        for row in network["transports"]:
            if row["code"] == "engine":
                continue
            detail = "，".join(filter(None, ["二进制帧" if row["binary"] else "", "自定义封包" if row["customPacking"] else ""]))
            self.stack.append(self.finding("network", row["kind"] + (f"（{detail}）" if detail else ""), basis="inference",
                                           confidence="high", value=row["module"], origin=row["code"],
                                           evidence=[self.cite(row["module"], "network-module")]))
        for name in network["serialization"]:
            self.stack.append(self.finding("network", "消息格式：" + name, basis="inference", confidence="medium",
                                           origin="game", evidence=where[:1]))
        categories = {"登录": "sdk.login", "支付": "sdk.payment", "广告": "sdk.ads", "统计上报": "sdk.analytics"}
        for kind, apis in facts["platform"]["apis"].items():
            self.stack.append(self.finding(categories.get(kind, "sdk.other"), "小游戏平台" + kind, basis="inference",
                                           confidence="high", value=apis, origin="game", evidence=where[:1]))
        if facts["platform"]["sdkModules"]:
            self.stack.append(self.finding("sdk.other", "发行方 SDK 与桥接", basis="inference", confidence="medium",
                                           value=facts["platform"]["sdkModules"], origin="sdk",
                                           evidence=[self.cite(name, "sdk-module") for name in facts["platform"]["sdkModules"][:3]]))
        if facts["platform"]["wrappers"]:
            self.stack.append(self.finding("sdk.other", "平台封装类", basis="inference", confidence="medium",
                                           value=dict(classes=facts["platform"]["wrappers"], capabilities=facts["platform"]["capabilities"]),
                                           origin="game", evidence=where[:1]))
        for row in facts["libraries"]["found"]:
            self.stack.append(self.finding("library", row["name"], basis="inference", confidence="medium",
                                           value=dict(modules=row["modules"], gameUses=row["gameUses"]), origin="library",
                                           evidence=[self.cite(name, "library-module") for name in row["modules"][:2]] or where[:1]))

    def cocos(self):
        from grea.features.workflow.source_identity import _entry_evidence
        from grea.recovery.sources.compiled import ParseError
        from grea.recovery.sources.creator_versions import select

        evidence = []
        with tempfile.TemporaryDirectory(prefix="grea-analysis-") as temporary:
            for member in self.package.members:
                lower = member.name.lower()
                wanted = (lower.startswith("settings") or lower in ("project.json", "package.json") or lower in COCOS2_NAMES
                          or lower in COCOS3_NAMES or cocos_files.CONFIG.search(member.path) or "/cocos-js/" in "/" + member.path)
                if not wanted or member.size > TEXT_FILE or not lower.endswith((".js", ".json")):
                    continue
                try:
                    found = _entry_evidence(member.path, member.read(), Path(temporary).resolve())
                except (ValueError, OSError, RuntimeError, ParseError):
                    continue
                for row in found:
                    row = dict(row, path=member.location)
                    evidence.append(row)
        version = None
        try:
            route = select(evidence) if evidence else None
            version = route and route["sourceVersion"]
        except (ParseError, ValueError) as error:
            self.follow.append(issue("COCOS_VERSION_CONFLICT", f"版本声明互相矛盾：{error}"))
        exact = [row for row in evidence if row.get("version") not in (None, "unknown")]
        stated = self.declared.get("cocos")
        if stated and not exact:
            # The engine is part of game.js or a plugin of the platform, so no engine file carries the version.
            version = stated.version
        self.facts["cocosVersion"] = (version, exact or evidence)
        self.facts["cocos"] = cocos_files.census(self.package.members)
        self.cocos_settings()
        self.collect_bundles(version)

    def script_settings(self):
        """[(location, settings)] of Creator 2.x, whose build settings are an object in a script."""
        found = []
        for location, text in self.texts:
            for match in re.finditer(r"\b_CCSettings\s*=\s*(?=\{)", text):
                try:
                    value = js_values.literal(text, match.end())
                except (ValueError, RecursionError):
                    continue
                if "subcontext" not in str(value.get("platform")):  # the open data context is a game of its own
                    found.append((location, value))
        return found

    def cocos_settings(self):
        """Build settings of a published Creator package: platform, design size and where the bundles live."""
        found = []
        rows = [m for m in self.package.members if m.name.startswith("settings") and m.name.endswith(".json") and m.size < TEXT_FILE]
        for member in sorted(rows, key=lambda m: m.location.count("/")):
            try:
                value = json.loads(member.read())
            except (ValueError, UnicodeError, RecursionError):
                continue
            if isinstance(value, dict) and "CocosEngine" in value:
                found.append((member.location, value))
        for where, value in found or self.script_settings():
            assets = value.get("assets") if isinstance(value.get("assets"), dict) else value
            if isinstance(value.get("platform"), str):
                self.platform["buildPlatform"] = self.finding("platform", "buildPlatform", basis="fact", confidence="high",
                                                              value=value["platform"], evidence=[self.cite(where + "#platform", "creator-settings")])
            size = value.get("designResolution") or (value.get("screen") or {}).get("designResolution")
            if isinstance(size, dict) and {"width", "height"} <= set(size):
                self.platform["designResolution"] = self.finding(
                    "platform", "designResolution", basis="fact", confidence="high", value=f"{size['width']}x{size['height']}",
                    evidence=[self.cite(where + "#designResolution", "creator-settings")])
            server = assets.get("server")
            remote = [str(name) for name in assets.get("remoteBundles") or []]
            if remote and not server:
                server = bundle_server(self.remote, remote)
            self.facts["remoteBundles"] = (remote, server, where)
            self.facts["bundleVers"] = assets.get("bundleVers") if isinstance(assets.get("bundleVers"), dict) else {}
            if isinstance(server, str) and server:
                match = re.search(r"/v(?:ersions?)?/?(\d+(?:\.\d+){1,3})/?$", server)
                if match:
                    self.platform["resourceVersion"] = self.finding(
                        "platform", "resourceVersion", basis="inference", confidence="medium", value=match[1],
                        evidence=[self.cite(where + "#server", "creator-settings", server)],
                        reason=issue("VERSION_FROM_URL", "取自远程资源地址里的版本段，不是包的版本号。"))
            if remote:
                self.stack.append(self.finding("resource-loading", f"远程资源包 {len(remote)} 个", basis="fact", confidence="high",
                                               value=dict(bundles=remote, server=server), origin="game",
                                               evidence=[self.cite(where + "#remoteBundles", "creator-settings", ", ".join(remote))]))
            return

    def collect_bundles(self, version):
        """Every Creator bundle the package has or names: in the package, in the remote files given, or missing."""
        cocos = self.facts.get("cocos") or dict(bundles=[])
        members = {m.location: m for m in self.package.members}
        rows = []
        for bundle in cocos["bundles"]:
            member = members.get(bundle["location"])
            tables = cocos_files.config_tables(member.read(), version) if member else dict(error="config missing")
            if bundle["kinds"] and "types" in tables:
                # The import files of a bundle in the package name every asset, also those without a path.
                tables["types"] = dict(bundle["kinds"])
            rows.append(dict(name=bundle["name"], where="package", config=bundle["location"], **tables))
        remote, server, _ = self.facts.get("remoteBundles", ([], None, None))
        local = {row["name"] for row in rows}
        names = [name for name in remote if name not in local]
        found = bundle_configs(self.remote, server, names, self.facts.get("bundleVers")) if names else {}
        for name in names:
            info = found.get(name) or {}
            if info.get("current"):
                url, path = info["current"]
                tables = cocos_files.config_tables(path.read_bytes(), version)
                rows.append(dict(name=name, where="remote", config=url, base=url.rsplit("/", 1)[0] + "/", history=info["history"], **tables))
                self.cite(url, "remote-bundle-config", str(path))
            else:
                rows.append(dict(name=name, where="missing", config=info.get("url"), history=info.get("history", [])))
        other = [name for name in names if (found.get(name) or {}).get("other")]
        if other:
            self.follow.append(issue("REMOTE_BUNDLE_OTHER_VERSION", "这些资源包在给出的材料里没有包声明的版本，用的是其中最新的另一个版本，"
                                     "数量可能和包对应的版本不同。", count=len(other), details=dict(bundles=other)))
        known = {row["name"] for row in rows if row["where"] != "missing"}
        for name, (url, path) in sorted(self.remote.mirrored_bundles().items()):
            if name not in known:
                rows = [row for row in rows if row["name"] != name]
                rows.append(dict(name=name, where="remote", config=url, base=url.rsplit("/", 1)[0] + "/", history=[],
                                 **cocos_files.config_tables(path.read_bytes(), version)))
                self.cite(url, "remote-bundle-config", str(path))
        if server or any(row.get("base") for row in rows):
            for row in rows:
                files = self.remote.under(row.get("base") or (server.rstrip("/") + f"/remote/{row['name']}/" if server else "\0"))
                row["cachedFiles"], row["cachedBytes"] = len(files), sum(size or 0 for _, _, size in files)
                kinds = Counter()
                for url, _, size in files:
                    kinds[kind_of(url.split("?", 1)[0])] += size or 0
                row["cachedKinds"] = dict(kinds)
        for row in rows:
            if "types" in row:
                counts, _ = cocos_files.kind_counts(row["types"])
                counts["image"] = cocos_files.images(counts)
                row["counts"] = dict(counts)
            for item in row.get("data", []):
                self.locate_data(row, item)
        self.bundles = rows

    def locate_data(self, bundle, item):
        """Size and format of one data asset (JsonAsset, TextAsset, BufferAsset) where its file can be found."""
        found = None
        if bundle["where"] == "package":
            found = next((m for m in self.package.members if item["uuid"] in m.path and "/native/" in "/" + m.path), None)
            raw = found.read() if found else None
        else:
            _, server, _ = self.facts.get("remoteBundles", ([], None, None))
            prefix = (bundle.get("base") or (server or "").rstrip("/") + f"/remote/{bundle['name']}/") + "native/"
            urls = sorted((url for url in self.remote.files if item["uuid"] in url and "/native/" in url),
                          key=lambda url: not url.startswith(prefix))
            path = self.remote.files[urls[0]][0] if urls else next(
                (path for url, path, _ in self.remote.under(prefix + item["uuid"][:2] + "/") if item["uuid"] in url), None)
            raw = path.read_bytes() if path else None
        if raw is not None:
            item.update(bytes=len(raw), format=cocos_files.sniff(raw))
        elif item["type"] in ("cc.JsonAsset", "cc.TextAsset"):
            item["format"] = "json" if item["type"] == "cc.JsonAsset" else "text"  # kept inside the import file

    # -- conclusions -----------------------------------------------------------------------------------------------

    def engine(self):
        names = self.names
        if self.unity_marked():
            state = self.unity_state if hasattr(self, "unity_state") else {}
            stated = self.declared.get("unity") or engine_code.Declared()
            versions = state.get("versions") or state.get("builtinVersions") or {}
            # The exporter names the editor that built the game; a bundle beside it may be older.
            version = stated.version or (max(versions, key=lambda key: versions[key]) if versions else None)
            exact = bool(version and (stated.version or state["versions"]))
            marker = next((m.location for m in self.package.members if m.name in ("libunity.so", "global-metadata.dat")
                           or m.path.startswith(("assets/bin/Data/", "Data/"))), None)
            evidence = [self.cite(*row) for row in stated.evidence]
            if marker or not evidence:
                evidence.insert(0, self.cite(marker or "Unity 文件", "unity-marker"))
            serialized = next((row["location"] for row in self.evidence if row["kind"] == "unity-serialized"), None)
            if version and serialized and not stated.version:
                evidence.append(self.cite(serialized + "#unityVersion", "unity-version", version))
            # Tuanjie, Unity's edition for China, writes versions such as 2022.3.61t9.
            name = "团结引擎（Unity）" if version and re.search(r"\dt\d+$", version) else "Unity"
            return self.finding("engine", name, id="engine", basis="fact" if exact else "inference",
                                confidence="high" if exact or not version else "medium", value="unity", version=version, evidence=evidence,
                                reason=None if exact else issue("UNITY_VERSION_INDIRECT", "版本取自引擎自带的资源文件，可能比实际版本旧。")
                                if version else self.version_reason(stated, "UNITY_VERSION_UNKNOWN", "找到了 Unity 的特征，但没有读出版本。"))
        version, rows = self.facts.get("cocosVersion", (None, []))
        cocos2 = any(name in names for name in COCOS2_NAMES) or any("legacy-creator-settings" == row["kind"] for row in rows)
        cocos3 = any(name in names for name in COCOS3_NAMES) or any(row["kind"] == "creator-published-settings" and
                                                                     str(row.get("version", "")).startswith("3.") for row in rows)
        stated = self.declared.get("cocos")
        if version or cocos2 or cocos3 or rows or stated:
            major = version.split(".")[0] if version else ("3" if cocos3 and not cocos2 else "2" if cocos2 else None)
            used = stated if stated and not any(row.get("version") == version for row in rows if version) else None
            evidence = [self.cite(*row) for row in (used.evidence if used else ())]
            evidence += [self.cite(row["path"], row["kind"], row.get("version")) for row in (rows[:5])]
            marker = [m.location for m in self.package.members if m.name.lower() in COCOS2_NAMES + COCOS3_NAMES][:3]
            evidence += [self.cite(location, "cocos-engine-file") for location in marker]
            from_code = bool(used and used.version)
            exact = bool(version) and (used.source != "open-data" if from_code else any(row.get("version") == version for row in rows))
            return self.finding("engine", "Cocos Creator" + (f" {major}.x" if major and not version else ""), id="engine",
                                value="cocos3" if major == "3" else "cocos2" if major == "2" else "unknown",
                                version=version, basis="fact" if exact else "inference",
                                confidence="high" if exact else "medium", evidence=evidence,
                                reason=self.version_reason(used, "COCOS_VERSION_UNKNOWN", "是 Cocos 包，但没有版本声明。") if not version
                                else None if exact or not from_code else issue(
                                    "COCOS_VERSION_FROM_OPEN_DATA", "版本取自开放数据域的代码，主程序里没有写明；两者通常由同一版本构建。"))
        for engine, markers, pattern in (("laya", LAYA_NAMES, r"(?:LayaAir|Laya)[^\n]{0,60}?(\d+\.\d+\.\d+)"),
                                         ("egret", EGRET_NAMES, r"egret[^\n]{0,60}?(\d+\.\d+\.\d+)")):
            found = [m for m in self.package.members if m.name.lower() in markers]
            stated = self.declared.get(engine)
            if found or stated:
                version = stated and stated.version
                for location, text in self.texts:
                    if not version and not (stated and stated.conflict) and any(location.endswith(m.path) for m in found):
                        match = re.search(pattern, text[:2 * 1024 * 1024], re.I)
                        version = match and match[1]
                name = "LayaAir" if engine == "laya" else "Egret"
                reason = None if engine == "laya" else issue("ENGINE_IDENTIFY_ONLY", "这个引擎目前只做识别，量级按文件扩展名估计。")
                if not version:
                    reason = self.version_reason(stated, "ENGINE_VERSION_UNKNOWN", f"是 {name} 的包，但没有读出版本。")
                return self.finding("engine", name, id="engine", value=engine, version=version,
                                    basis="fact" if stated and stated.version else "inference", confidence="high",
                                    evidence=[self.cite(*row) for row in (stated.evidence if stated else ())]
                                    + [self.cite(m.location, "engine-file") for m in found[:3]], reason=reason)
        if native := engine_code.native_cocos(self.package.members):
            version, lua, location = native
            evidence = [self.cite(location, "engine-binary", version)]
            if lua:
                self.stack.append(self.finding("language", "Lua", basis="fact", confidence="high", evidence=evidence))
            return self.finding("engine", "Cocos2d-x", id="engine", value="cocos2dx", version=version, basis="fact" if version else "inference",
                                confidence="high", evidence=evidence, reason=issue("ENGINE_IDENTIFY_ONLY", "这个引擎目前只做识别，量级按文件扩展名估计。")
                                if version else issue("ENGINE_VERSION_UNKNOWN", "是 Cocos2d-x 的包，但没有读出版本。"))
        return self.finding("engine", "未识别", id="engine", value="unknown", basis="unknown", confidence="low",
                            reason=issue("ENGINE_UNKNOWN", "没有找到 Unity、Cocos、LayaAir 或 Egret 的特征。"))

    @staticmethod
    def version_reason(stated, code, message):
        if stated and stated.conflict:
            return issue("ENGINE_VERSION_CONFLICT", f"代码里有互相矛盾的引擎版本：{'、'.join(stated.conflict)}，没有采用。")
        return issue(code, message)

    def rules(self):
        document = json.loads(RULES.read_text(encoding="utf-8"))
        tokens = sorted(self.tokens)
        paths = [(m.path, m.location) for m in self.package.members]
        files = [(m.name, m.location) for m in self.package.members]
        sources = dict(path=paths, file=files, **{
            "manifest-component": self.facts.get("components", []), "manifest-meta": self.facts.get("meta", []),
            "permission": self.facts.get("permissions", []),
            "native-lib": [(m.name, m.location) for m in self.libraries]})
        for rule in document["rules"]:
            matchers = rule.get("any") or rule.get("all")
            hits = [self.match(matcher, tokens, sources) for matcher in matchers]
            ok = all(hits) if "all" in rule else any(hits)
            if not ok:
                continue
            detail = [hit for hit in hits if hit]
            evidence = [self.cite(location, matcher["in"], text) for hit, matcher in zip(hits, matchers) if hit
                        for text, location in hit[:3]][:5]
            count = sum(len(hit) for hit in detail)
            kinds = {self.regions.get(location, "package") for hit in detail for _, location in hit}
            origin = "engine" if kinds == {"engine"} else "game" if "game" in kinds else next(iter(sorted(kinds - {"engine"})), "package")
            self.stack.append(self.finding(rule["category"], rule["name"], id=rule["id"], rule=rule["id"],
                                           basis=rule["basis"], confidence=rule["confidence"], evidence=evidence, origin=origin,
                                           value=f"{count} 处命中", reason=issue("RULE_NOTE", rule["note"]) if "note" in rule else None))

    def match(self, matcher, tokens, sources):
        where = matcher["in"]
        op, pattern = next((key, value) for key, value in matcher.items() if key != "in")
        hits = []
        if where == "class":
            if op == "equals":
                return [(pattern, self.tokens[pattern])] if pattern in self.tokens else []
            if op == "prefix":
                at = bisect.bisect_left(tokens, pattern)
                while at < len(tokens) and tokens[at].startswith(pattern) and len(hits) < 50:
                    hits.append((tokens[at], self.tokens[tokens[at]]))
                    at += 1
                return hits
            rows = [(token, self.tokens[token]) for token in tokens]
        elif where == "string":
            compiled = re.compile(pattern) if op == "regex" else None
            for location, text, start, end in self.pieces:
                if (text.find(pattern, start, end) >= 0) if compiled is None else compiled.search(text, start, end):
                    hits.append((pattern, location))
                if len(hits) >= 20:
                    break
            return hits
        else:
            rows = sources.get(where, [])
        for value, location in rows:
            lower, test = value.lower(), pattern.lower()
            if (op == "equals" and lower == test) or (op == "prefix" and lower.startswith(test)) or (
                    op == "suffix" and lower.endswith(test)) or (op == "glob" and fnmatch.fnmatchcase(lower, test)) or (
                    op == "regex" and re.search(pattern, value)):
                hits.append((value, location))
                if len(hits) >= 50:
                    break
        return hits

    def derived_stack(self, engine):
        """Stack items that need structure, not a rule: languages, scripting backend, packing, render pipeline."""
        add = self.stack.append
        if engine["value"] == "unity":
            il2cpp = [m for m in self.libraries if m.name == "libil2cpp.so"] or [m for m in self.package.members if m.name == "global-metadata.dat"]
            managed = self.facts.get("managed", [])
            add(self.finding("language", "C#", basis="fact", confidence="high",
                             evidence=[self.cite((il2cpp or [m for m, _, _ in managed] or [None])[0].location
                                                 if (il2cpp or managed) else "Unity", "unity-code")]))
            if il2cpp:
                add(self.finding("scripting-backend", "IL2CPP", basis="fact", confidence="high",
                                 evidence=[self.cite(m.location, "il2cpp") for m in il2cpp[:3]]))
            elif managed:
                add(self.finding("scripting-backend", "Mono", basis="fact", confidence="high",
                                 evidence=[self.cite(m.location, "managed-dll") for m, _, _ in managed[:3]]))
            else:
                add(self.finding("scripting-backend", "未知", basis="unknown", confidence="low",
                                 reason=issue("BACKEND_UNKNOWN", "没有找到 libil2cpp.so、global-metadata.dat 或托管 DLL。")))
            state = self.unity_state
            if state["compression"]:
                add(self.finding("packing", "AssetBundle（UnityFS）", basis="fact", confidence="high",
                                 value=dict(state["compression"]),
                                 evidence=[self.cite(row["location"], row["kind"]) for row in self.evidence if row["kind"] == "unity-serialized" and "!" in row["location"]][:3]))
            if not any(item["category"] == "render-pipeline" for item in self.stack):
                add(self.finding("render-pipeline", "内置渲染管线", basis="inference", confidence="low",
                                 reason=issue("PIPELINE_BY_ABSENCE", "没有找到 URP 或 HDRP 的类型名，按缺少推断。")))
        elif engine["value"] in ("cocos2", "cocos3", "unknown", "laya", "egret", "cocos2dx") and self.facts.get("js"):
            js = self.facts["js"]
            add(self.finding("language", "JavaScript", id="language.javascript", basis="fact", confidence="high",
                             evidence=[self.cite(m.location, "script") for m, _, _ in js[:3]]))
        if self.facts.get("lua") and not any(item["id"] == "language.lua" for item in self.stack):
            add(self.finding("language", "Lua", basis="fact", confidence="high",
                             evidence=[self.cite(m.location, "lua") for m, _ in self.facts["lua"][:3]]))
        encrypted = [m for m, plain in self.facts.get("lua", []) if not plain]
        if encrypted:
            add(self.finding("protection.encryption", "Lua 脚本加密或自定义格式", basis="inference", confidence="medium",
                             value=f"{len(encrypted)} 个文件没有标准 Lua 字节码头",
                             evidence=[self.cite(m.location, "lua") for m in encrypted[:3]]))
        cocos = self.facts.get("cocos")
        if cocos and cocos["bundles"]:
            add(self.finding("packing", "Cocos Asset Bundle", id="packing.cocos-bundle", basis="fact", confidence="high",
                             value=[row["name"] for row in cocos["bundles"]],
                             evidence=[self.cite(row["location"], "cocos-bundle-config") for row in cocos["bundles"][:5]]))
            if cocos["packed"]:
                add(self.finding("packing", "合并的 import 文件（pack）", basis="fact", confidence="high",
                                 value=f"{cocos['packed']} 个资源在合并文件中",
                                 evidence=[self.cite(row["location"], "cocos-bundle-config") for row in cocos["bundles"][:1]]))
        textures = Counter(PurePosixPath(m.path).suffix.lower() for m in self.package.members
                           if PurePosixPath(m.path).suffix.lower() in (".astc", ".pkm", ".pvr", ".ktx", ".ktx2", ".webp"))
        if textures:
            add(self.finding("packing", "纹理压缩格式", basis="fact", confidence="high", value=dict(textures),
                             evidence=[self.cite(next(m.location for m in self.package.members if m.path.lower().endswith(ext)), "texture-file")
                                       for ext in list(textures)[:3]]))

    def minigame(self):
        configs = [m for m in self.package.members if m.name in ("game.json", "app-config.json")]
        config = min(configs, key=lambda m: (m.location.count("/") + m.location.count("!"), m.name != "game.json"), default=None)
        if config is None:
            return
        try:
            value = json.loads(config.read())
        except (ValueError, UnicodeError):
            return
        summary = {key: value[key] for key in ("deviceOrientation", "networkTimeout", "openDataContext", "plugins",
                                               "workers", "showStatusBar") if key in value}
        subpackages = value.get("subpackages") or value.get("subPackages") or []
        summary["subpackages"] = len(subpackages) if isinstance(subpackages, list) else 0
        evidence = [self.cite(config.location, "minigame-config")]
        roots = [str(row.get("root", "")).strip("/") for row in subpackages if isinstance(row, dict)] if isinstance(subpackages, list) else []
        missing = [root for root in roots if root and not any(m.path == root or m.path.startswith(root + "/") for m in self.package.members)]
        if missing:
            self.facts["missingSubpackages"] = missing
            self.follow.append(issue("SUBPACKAGES_MISSING", "小游戏配置声明的这些分包不在来源里，其中的代码和资源没有分析。"
                                     "请把主包和分包放进同一个目录，再分析这个目录。", count=len(missing),
                                     details=dict(roots=missing)))
        self.platform["minigame"] = self.finding("platform", "minigame", basis="fact", confidence="high",
                                                 value=summary, evidence=evidence)
        if "deviceOrientation" in value:
            self.platform["orientation"] = self.finding("platform", "orientation", basis="fact", confidence="high",
                                                        value=[value["deviceOrientation"]], evidence=evidence)
        for field, message in (("packageName", "小游戏包里没有 AppID，包名需要从发布平台核对。"),
                               ("versionName", "小游戏包里没有版本号。"), ("minSdk", "小游戏包里没有最低基础库版本。")):
            self.platform.setdefault(field, self.finding("platform", field, basis="unknown", confidence="low",
                                                         reason=issue("MINIGAME_FIELD_MISSING", message)))
        game = self.game_languages()
        if game and "languages" not in self.platform:
            self.platform["languages"] = self.finding("platform", "languages", basis="inference", confidence="medium",
                                                      value=dict(gameFiles=sorted(game)),
                                                      evidence=[self.cite(location, "locale-file") for location in list(game.values())[:5]])

    # -- scale -----------------------------------------------------------------------------------------------------

    def scale(self, engine):
        kind = engine["value"]
        self.facts["configs"] = self.configs()
        self.code_metrics()
        self.protocols()
        if kind == "unity":
            self.unity_scale()
        elif kind in ("cocos2", "cocos3") or (kind == "unknown" and self.facts.get("cocos", {}).get("bundles")):
            self.cocos_scale()
        elif kind == "laya":
            self.laya_scale()
        else:
            self.file_scale(kind)
        self.config_metric()

    def config_metric(self):
        """One config line that counts what the code declares and what the bundles keep as data."""
        summary = self.facts.get("configs")
        if not summary:
            return
        old = next((row for row in self.metrics if row["id"] == "config"), None)
        if old:
            self.metrics.remove(old)
        exact = not summary["declared"] or summary["obtained"] == summary["declared"]
        evidence = [self.cite(row["module"], "config-declaration") for row in summary["groups"][:3]]
        self.metric("config", "config", "配置", count=summary["total"], bytes=summary["obtainedBytes"] or None,
                    basis="exact" if summary["declared"] else "estimate", confidence="high" if exact else "medium",
                    method=self.config_sentence(summary), evidence=evidence,
                    breakdown={key: value for key, value in summary.items() if key != "obtainedFiles"})

    def code_metrics(self):
        if "il2cpp" in self.facts and self.facts["il2cpp"][0]["types"] is None:
            info, location = self.facts["il2cpp"]
            self.unknown("code.il2cpp", "code", "IL2CPP 托管代码（类型数）", "IL2CPP_METADATA_VERSION",
                         f"global-metadata.dat 是第 {info['version']} 版，GREA 还不认识它的表，类型和方法数没有统计。",
                         evidence=[self.cite(location, "il2cpp-metadata")])
        elif "il2cpp" in self.facts:
            info, location = self.facts["il2cpp"]
            native = {abi: next((m.size for m in rows if m.name == "libil2cpp.so"), None) for abi, rows in self.abis.items()}
            exact = info["exact"]["types"] and info["exact"]["methods"]
            self.metric("code.il2cpp", "code", "IL2CPP 托管代码（类型数）", count=info["types"], bytes=info["bytes"],
                        files=1, basis="exact" if exact else "estimate", confidence="high" if exact else "medium",
                        method=f"global-metadata.dat 第 {info['version']} 版的表头", evidence=[self.cite(location, "il2cpp-metadata")],
                        breakdown=dict(methods=info["methods"], stringLiterals=info["stringLiterals"],
                                       assemblies=info["assemblies"], metadataVersion=info["version"],
                                       libil2cppBytes={abi: size for abi, size in native.items() if size}))
        elif "il2cppUnreadable" in self.facts:
            self.unknown("code.il2cpp", "code", "IL2CPP 托管代码（类型数）", "IL2CPP_METADATA_UNREADABLE",
                         "global-metadata.dat 不是标准格式，类型和方法数读不出。", evidence=[self.cite(self.facts["il2cppUnreadable"], "il2cpp-metadata")])
        managed = self.facts.get("managed", [])
        if managed:
            game = [row for row in managed if not row[0].name.startswith(("System", "Mono.", "mscorlib", "UnityEngine", "Unity.", "netstandard"))]
            self.metric("code.managed", "code", "托管 DLL（类型数）", count=sum(t for _, t, _ in managed),
                        bytes=sum(m.size for m, _, _ in managed), files=len(managed), basis="exact", confidence="high",
                        method="ECMA-335 元数据表行数", evidence=[self.cite(m.location, "managed-dll") for m, _, _ in managed[:3]],
                        breakdown=dict(methods=sum(n for _, _, n in managed), gameAssemblies={m.name: t for m, t, _ in game}))
        hot = [m for m in self.package.members if m.name.lower().endswith(".dll.bytes")]
        if hot:
            self.metric("code.hotupdate", "code", "热更新程序集（.dll.bytes）", count=len(hot), bytes=sum(m.size for m in hot),
                        files=len(hot), basis="exact", confidence="high", method="文件名",
                        evidence=[self.cite(m.location, "hot-update-dll") for m in hot[:3]])
        js = self.facts.get("js", [])
        if js:
            known = [row for row in js if row[1] is not None]
            lines = sum(row[1] for row in known)
            minified = sum(1 for _, count, chars in known if count and chars / count > 500)
            self.metric("code.js", "code", "JavaScript（行）", count=lines if len(known) == len(js) else None,
                        bytes=sum(m.size for m, _, _ in js), files=len(js),
                        basis="exact" if len(known) == len(js) else "estimate", confidence="high" if not minified else "medium",
                        method="换行数；压缩过的代码行数不代表代码量，以字节为准", evidence=[self.cite(m.location, "script") for m, _, _ in js[:3]],
                        breakdown=dict(minifiedFiles=minified, unreadFiles=len(js) - len(known)))
        jsc = [m for m in self.package.members if m.name.lower().endswith(".jsc")]
        if jsc:
            self.metric("code.jsc", "code", "加密的 JavaScript（.jsc）", count=None, bytes=sum(m.size for m in jsc),
                        files=len(jsc), basis="estimate", confidence="medium", method="只计文件和字节；内容加密，不读取",
                        evidence=[self.cite(m.location, "jsc") for m in jsc[:3]])
        lua = self.facts.get("lua", [])
        if lua:
            self.metric("code.lua", "code", "Lua 脚本（文件）", count=len(lua), bytes=sum(m.size for m, _ in lua), files=len(lua),
                        basis="exact", confidence="high", method="文件名与字节码头",
                        breakdown=dict(nonStandard=sum(1 for _, plain in lua if not plain)),
                        evidence=[self.cite(m.location, "lua") for m, _ in lua[:3]])
        if self.libraries:
            self.metric("code.native", "code", "原生库（.so）", count=len(self.libraries), bytes=sum(m.size for m in self.libraries),
                        files=len(self.libraries), basis="exact", confidence="high", method="lib/<ABI>/ 下的文件",
                        breakdown={abi: dict(files=len(rows), bytes=sum(m.size for m in rows)) for abi, rows in self.abis.items()},
                        evidence=[self.cite(m.location, "native-lib") for m in self.libraries[:3]])
            self.platform["abis"] = self.finding("platform", "abis", basis="fact", confidence="high", value=sorted(self.abis),
                                                 evidence=[self.cite(f"lib/{abi}/", "native-lib") for abi in sorted(self.abis)])
        elif "AndroidManifest.xml" in {m.path for m in self.package.members}:
            self.platform["abis"] = self.finding("platform", "abis", basis="fact", confidence="high", value=[],
                                                 evidence=[self.cite("lib/", "native-lib", "没有原生库")],
                                                 reason=issue("NO_NATIVE_LIBS", "包里没有 lib/<ABI>/ 原生库，可能只含 Java 代码或在拆分包里。"))

    def protocols(self):
        sources = []
        protos = [m for m in self.package.members if m.name.lower().endswith(".proto")]
        if protos:
            count = sum(len(re.findall(rb"^\s*message\s+\w+", m.read(), re.M)) for m in protos)
            sources.append((count, "high", ".proto 文件中的 message 声明", [m.location for m in protos[:3]]))
        descriptors = 0
        for member in self.package.members:
            if member.name.lower().endswith(".json") and member.size < 16 * 1024 ** 2:
                head = member.read(4096)
                if b'"nested"' in head and b'"fields"' in head:
                    descriptors += len(re.findall(rb'"fields"\s*:', member.read()))
                    sources.append((descriptors, "high", "protobuf.js JSON 描述中的消息", [member.location]))
        encoders = [(location, len(re.findall(r"\.encode\s*=\s*function\s+encode\s*\(\s*message", text))) for location, text in self.texts]
        encoders = [row for row in encoders if row[1]]
        if encoders:
            sources.append((sum(n for _, n in encoders), "medium", "protobuf.js 静态代码中的 encode 函数", [location for location, _ in encoders[:3]]))
        definitions = (self.facts.get("configs") or {}).get("protocolFiles") or []
        messages = ((self.facts.get("game") or {}).get("network") or {}).get("messages") or {}
        if messages.get("count"):
            functions = "、".join(messages["functions"]) or "处理函数名"
            note = "；另有协议定义文件 " + "、".join(f"{row['path']}（{FORMATS.get(row.get('format'), '未取得')}）" for row in definitions) if definitions else ""
            sources.append((messages["count"], "medium", f"游戏代码里按消息号收发的调用（{functions}）{note}",
                            [location for location, kind in self.regions.items() if kind == "game"][:1]))
        names = sorted({token for token in self.tokens if PROTOCOL_NAME.fullmatch(token)})
        serializer = [item["name"] for item in self.stack if item["id"] in SERIALIZERS]
        if names and serializer:
            sources.append((len(names), "medium", f"类型名后缀（Req/Resp/Ntf/Push 等），已识别 {serializer[0]}",
                            [self.tokens[name] for name in names[:3]]))
        if not sources:
            self.unknown("protocols", "network", "通信协议（消息数）", "PROTOCOL_NOT_FOUND",
                         "没有找到协议描述、消息编码代码，也没有识别出序列化库；可能使用无类型的 JSON 协议，需要抓包或读代码确认。"
                         + (f"另有 {len(names)} 个类型名带 Req/Resp 等后缀，可能来自引擎和第三方库，没有计入。" if names else ""),
                         breakdown=dict(suffixNames=len(names), examples=names[:10]) if names else None)
            return
        count, confidence, method, locations = max(sources, key=lambda row: ({"high": 2, "medium": 1, "low": 0}[row[1]], row[0]))
        self.metric("protocols", "network", "通信协议（消息数）", count=count, basis="estimate", confidence=confidence,
                    method=method, evidence=[self.cite(location, "protocol") for location in locations],
                    breakdown={row[2]: row[0] for row in sources} | ({"examples": names[:10]} if names else {})
                    | ({"sent": messages.get("sent"), "registered": messages.get("registered"), "range": messages.get("range")}
                       if messages.get("count") else {})
                    | ({"definitionFiles": definitions} if definitions else {}))

    def unity_scale(self):
        first = len(self.metrics)
        self.unity_metrics()
        failed = len(self.unity_state["failures"])
        notes = []
        if self.facts.get("unityRemote", {}).get("unity"):
            notes.append("资源在服务器上，只含给出的已下载部分，实际数量更多")
        if failed:
            notes.append(f"有 {failed} 个 Unity 文件没有读出，实际数量更多")
        if not notes:
            return
        # What was counted is right, but files are missing from it: the numbers are a lower bound.
        for row in self.metrics[first:]:
            if failed and row["count"] == 0:
                row.update(count=None, bytes=None, basis="unknown", confidence="low", method="—", reason=issue(
                    "UNITY_FILES_UNREAD", f"读到的文件里没有；有 {failed} 个 Unity 文件没有读出，不能说明游戏里没有。"))
            elif row["basis"] == "exact" and row["id"] != "text.literals":
                row.update(basis="estimate", confidence="medium", method="；".join([row["method"], *notes]))

    def unity_metrics(self):
        state = self.unity_state
        evidence = [row["id"] for row in self.evidence if row["kind"] == "unity-serialized"][:3]
        if state["failures"]:
            reasons = Counter(row["reason"].split(":")[0] for row in state["failures"])
            self.follow.append(issue("UNITY_FILES_UNREAD", "这些 Unity 文件没有读出对象表，相关数量偏少。", count=len(state["failures"]),
                                     details=dict(reasons.most_common(5)) | {"examples": [row["location"] for row in state["failures"][:5]]},
                                     command=["grea", "source", "inspect-unity", "--source", "<文件>", "--out", "<新目录>"]))
        if not state["read"]:
            reason = state["failures"][0]["reason"] if state["failures"] else "没有找到 Unity 序列化文件"
            for id, label, category in (("prefab", "Prefab", "prefab"), ("scene", "场景", "scene"), ("image", "图片纹理", "image"),
                                        ("audio", "声音", "audio"), ("material", "材质", "material"), ("shader", "Shader", "shader"),
                                        ("animation", "动画", "animation"), ("effect", "特效", "effect"), ("video", "视频", "video"),
                                        ("model", "模型", "model"), ("spine", "Spine", "spine"), ("config", "配置文件", "config"),
                                        ("font", "字体", "font")):
                self.unknown(id, category, label, "UNITY_SERIALIZED_UNREAD", f"没有读出任何 Unity 对象表：{reason}")
            self.unknown("text", "text", "文本条数", "UNITY_SERIALIZED_UNREAD", "没有读出任何 Unity 对象表。")
            return
        classes, sizes = state["classes"], state["bytes"]
        scripts = state["scripts"]
        behaviours = Counter()
        for (file, path_id), count in state["behaviours"].items():
            names = scripts.get((file, path_id))
            behaviours[(names[1] + "." if names and names[1] else "") + (names[0] if names else "<未解析脚本>")] += count
        for name in behaviours:
            self.token(name.rsplit(".", 1)[-1], "MonoScript")
            if "." in name:
                self.token(name.rsplit(".", 1)[0], "MonoScript")
        method = "序列化文件对象表按类型计数（不含引擎内置资源）"

        def by_class(id, category, label, ids, stream=None, breakdown=None):
            count = sum(classes[i] for i in ids)
            size = sum(sizes[i] for i in ids) + (state["streams"][stream] if stream else 0)
            self.metric(id, category, label, count=count, bytes=size, basis="exact", confidence="high", method=method,
                        evidence=evidence, breakdown=breakdown or {unity_files.CLASSES.get(i, str(i)): classes[i] for i in ids if classes[i]})
        # Prefabs exist as assets only where they can be loaded by name: in bundles and in Resources.
        bundle_prefabs = list(state["bundlePrefabs"].values())
        resource_prefabs = [path for path, file, target, _ in state["resources"] if state["files"].get(file, {}).get(target) == 1]
        self.metric("prefab", "prefab", "Prefab（可按名加载的）", count=len(bundle_prefabs) + len(resource_prefabs),
                    basis="exact", confidence="high", method="AssetBundle 容器路径与 Resources 清单；场景里直接引用的 Prefab 构建时已展开，不在此数中",
                    evidence=evidence, breakdown=dict(bundles=len(bundle_prefabs), resources=len(resource_prefabs),
                                                      examples=(bundle_prefabs + resource_prefabs)[:10]))
        bundle_scenes = [path for path, _ in state["bundlePaths"] if path.endswith(".unity")]
        self.metric("scene", "scene", "场景", count=state["levels"] + len(bundle_scenes), basis="exact", confidence="high",
                    method="Player 数据的 levelN 文件与资源包里的场景路径", evidence=evidence,
                    breakdown=dict(player=state["levels"], bundles=len(bundle_scenes)))
        by_class("image", "image", "图片纹理", (28, 213, 687078895, 89, 187, 117, 84), "image")
        by_class("audio", "audio", "声音", (83, 241), "audio")
        by_class("material", "material", "材质", (21,))
        by_class("shader", "shader", "Shader", (48,))
        by_class("animation", "animation", "动画", (74, 91, 221, 90))
        by_class("effect", "effect", "特效（粒子系统）", (198,))
        by_class("video", "video", "视频", (328, 152))
        by_class("model", "model", "模型（网格）", (43, 137))
        spine = sum(count for name, count in behaviours.items() if name.endswith("SkeletonDataAsset"))
        dragon = sum(count for name, count in behaviours.items() if name.endswith("UnityDragonBonesData"))
        live2d = sum(count for name, count in behaviours.items() if name.endswith("CubismModel"))
        unresolved = sum(count for name, count in behaviours.items() if name.endswith("<未解析脚本>"))
        self.metric("spine", "spine", "Spine 骨骼数据", count=spine, basis="exact" if not unresolved else "estimate",
                    confidence="high" if not unresolved else "medium", method="脚本为 SkeletonDataAsset 的对象",
                    evidence=evidence, breakdown=dict(dragonBones=dragon, live2d=live2d, unresolvedBehaviours=unresolved))
        by_class("config", "config", "配置文件（TextAsset）", (49,))
        fonts = classes[128] + sum(count for name, count in behaviours.items() if name.endswith("TMP_FontAsset"))
        self.metric("font", "font", "字体", count=fonts, bytes=sizes[128], basis="exact", confidence="high",
                    method="Font 对象与 TMP_FontAsset", evidence=evidence,
                    breakdown=dict(font=classes[128], textMeshPro=fonts - classes[128]))
        self.unknown("text", "text", "文本条数", "UNITY_OBJECT_CONTENT_NOT_READ",
                     "本命令只读对象表；界面文字由 grea analyze gameplay-evidence 读取。", method="—")
        if "il2cpp" in self.facts:
            info, location = self.facts["il2cpp"]
            self.metric("text.literals", "text", "代码字符串常量", count=info["stringLiterals"], basis="exact" if info["exact"]["stringLiterals"] else "estimate",
                        confidence="medium", method="IL2CPP 元数据的字符串常量表；包含日志和键名，不等于界面文字",
                        evidence=[self.cite(location, "il2cpp-metadata")])
        top = dict(Counter({name: count for name, count in behaviours.items()}).most_common(15))
        self.metric("unity.scripts", "code", "挂脚本的对象（MonoBehaviour）", count=classes[114], bytes=sizes[114],
                    basis="exact", confidence="high", method=method, evidence=evidence, breakdown=dict(top=top))

    def cocos_scale(self):
        cocos = self.facts["cocos"]
        rows = self.bundles
        covered = [row for row in rows if "counts" in row]
        missing = [row for row in rows if "counts" not in row]
        remote_missing = [row["name"] for row in missing if row["where"] == "missing"]
        if remote_missing:
            self.follow.append(issue("REMOTE_BUNDLES_NOT_COUNTED", "这些资源包在远程服务器上，给出的材料里没有它们的配置，里面的资源没有统计。",
                                     count=len(remote_missing), details=dict(bundles=remote_missing,
                                                                             server=self.facts.get("remoteBundles", ([], None, None))[1])))
        for row in missing:
            if row.get("error"):
                self.follow.append(issue("BUNDLE_CONFIG_UNREADABLE", f"资源包 {row['name']} 的配置读不出：{row['error']}"))
        if not covered:
            names = "、".join(remote_missing[:8])
            reason = (issue("COCOS_BUNDLES_REMOTE", f"资源包（{names}）都在远程服务器上，没有给出远程资源，资源对象没有计数。")
                      if remote_missing else issue("COCOS_BUNDLES_MISSING", "包内没有找到 Creator 资源包配置（config.json），资源对象没有计数。"))
            return self.file_scale("cocos", reason)
        exact = not missing
        basis, confidence = ("exact", "high") if exact else ("estimate", "medium")
        method = (f"{len(covered)} 个资源包配置的 paths 与 types" + ("" if exact else f"；另有 {len(missing)} 个资源包没有覆盖"))
        evidence = [self.cite(row["config"], "cocos-bundle-config") for row in covered[:5] if row.get("config")]

        def total(kind):
            return sum(row["counts"].get(kind, 0) for row in covered), {row["name"]: row["counts"][kind] for row in covered
                                                                         if row["counts"].get(kind)}
        nothing = f"读到的 {len(covered)} 个资源包里没有；另有 {len(missing)} 个资源包没有覆盖，不能说明游戏里没有。"
        native = {kind: self.census.get(kind) for kind in ("image", "audio", "video", "font", "model", "spine")}
        for id, label, kind in (("prefab", "Prefab", "prefab"), ("image", "图片", "image"), ("sprite", "SpriteFrame", "sprite"),
                                ("atlas", "图集", "atlas"), ("spine", "Spine 骨骼数据", "spine"),
                                ("dragonbones", "DragonBones", "dragonbones"), ("audio", "音频", "audio"), ("font", "字体", "font"),
                                ("material", "材质", "material"), ("shader", "Effect（Shader）", "shader"),
                                ("animation", "动画剪辑", "animation"), ("effect", "粒子特效", "effect"), ("video", "视频", "video"),
                                ("model", "模型", "model"), ("config", "JSON 与文本配置", "config")):
            count, by_bundle = total(kind)
            if not count and missing:
                self.unknown(id, kind, label, "COCOS_BUNDLES_NOT_COVERED", nothing)
                continue
            files = native.get(kind)
            self.metric(id, kind, label, count=count, bytes=(files["bytes"] or None) if files and all(row["where"] == "package" for row in covered) else None,
                        basis=basis, confidence=confidence, method=method, evidence=evidence,
                        breakdown=dict(bundles=by_bundle) if by_bundle else None)
        scenes = sum(row.get("scenes", 0) for row in covered)
        if not scenes and missing:
            self.unknown("scene", "scene", "场景", "COCOS_BUNDLES_NOT_COVERED", nothing)
        else:
            self.metric("scene", "scene", "场景", count=scenes, basis=basis, confidence=confidence,
                        method="资源包配置的 scenes 列表", evidence=evidence,
                        breakdown=dict(bundles={row["name"]: row["scenes"] for row in covered if row.get("scenes")}) or None)
        texts, read = cocos["texts"], cocos["textFiles"]
        # Files of a bundle without its config stay out: a cache keeps the packs of several builds, and only the config
        # tells which of them belong together.
        folders = {row["base"] + "import/" for row in rows if row.get("base")}
        files = {path: url for folder in sorted(folders) for url, path, _ in self.remote.under(folder)
                 if "/import/" in url and url.split("?", 1)[0].endswith(".json")}
        if files:
            remote_texts, remote_read, _ = cocos_files.import_texts((url, path.read_bytes()) for path, url in files.items())
            texts, read = texts + remote_texts, read + remote_read
        prefabs = sum(row["counts"].get("prefab", 0) + row.get("scenes", 0) for row in covered)
        if read and missing and not texts:
            self.unknown("text", "text", "界面文本条数", "COCOS_BUNDLES_NOT_COVERED", nothing)
        elif read:
            whole = exact and read >= prefabs
            self.metric("text", "text", "界面文本条数（Prefab 和场景里的文字）", count=texts, basis="exact" if whole else "estimate",
                        confidence="high" if whole else "medium", evidence=evidence,
                        method=f"读到的 {read} 个 Prefab 和场景（资源包配置写明 {prefabs} 个）里有文字的 Label/RichText/EditBox；不含配置表和代码里的文字",
                        breakdown=dict(read=read, total=prefabs))
        else:
            self.unknown("text", "text", "界面文本条数", "TEXT_NEEDS_IMPORTS",
                         "界面文字在 Prefab 的 import 文件里；给出的材料里没有这些文件。")

    def laya_rows(self):
        """(name, location, size, read) of the files of the package and of the downloads, each path once."""
        for member in self.package.members:
            if not member.superseded:
                yield member.path, member.location, member.size, member.read
        seen, given = set(), {path for path, _ in self.remote.files.values()}
        for url, (path, size) in sorted(self.remote.files.items()):
            name = url.split("?", 1)[0]
            if name not in seen:
                seen.add(name)
                yield name, url, size, path.read_bytes
        for root in self.remote.mirrors:
            for path in sorted(root.rglob("*")):
                if path.is_file() and not path.is_symlink() and path not in given:
                    yield path.relative_to(root).as_posix(), str(path), path.stat().st_size, path.read_bytes

    def laya_scale(self):
        files = Census()

        def rows():
            for name, location, size, read in self.laya_rows():
                files.add_file(name, size, b"", location)
                yield name, location, size, read

        found = laya_files.census(rows())
        reason = issue("LAYA_CONTENT_NOT_GIVEN", "包里没有 LayaAir 或 FairyGUI 的内容文件。它们多半在服务器上，或装在游戏自己的打包文件里。")
        if not any(found.counts[kind] for kind in ("prefab", "scene", "material", "model", "animation", "atlas")):
            return self.file_scale("laya", reason)
        self.facts["laya"] = found
        remote = bool(self.remote.files or self.remote.mirrors)
        where = "包和给出的下载" if remote else "包"
        method = f"逐个读取{where}里的文件；只在服务器上的内容不在其中"
        for id, label in (("prefab", "Prefab"), ("scene", "三维场景"), ("material", "材质"), ("model", "三维网格"), ("animation", "动画"), ("effect", "含粒子的文件"),
                          ("image", "图片"), ("sprite", "图集里的小图"), ("atlas", "图集"), ("text", "界面文本条数")):
            if not found.counts[id]:
                self.unknown(id, id, label, "LAYA_CONTENT_NOT_GIVEN", f"读到的{where}里没有，不能说明游戏里没有。")
                continue
            self.metric(id, id, label, count=found.counts[id], bytes=found.bytes[id] or None, basis="estimate", confidence="high" if remote else "medium", method=method,
                        evidence=[self.cite(location, "laya-file") for location in found.examples[id]], breakdown=dict(parts=found.share(id)))
        if own := found.own_materials():
            self.metric("shader", "shader", "游戏自己的材质类型", count=len(own), basis="estimate", confidence="medium", method="材质文件里引擎没有的类型，每种对应一个自定义 Shader", breakdown=dict(types=own[:40]))
        for kind in ("audio", "video", "font", "spine", "dragonbones", "config"):
            row = files.get(kind)
            self.metric(kind, kind, LABELS[kind], count=row["files"], bytes=row["bytes"], files=row["files"], basis="estimate", confidence="medium", method=f"按文件扩展名统计{where}里的文件",
                        evidence=[self.cite(location, "file") for location in row["examples"][:3]])
        if found.newer:
            self.follow.append(issue("LAYA_NEWER_FILES", "这些是 LayaAir 3.x 格式的文件，没有统计。", count=found.newer))
        if found.unreadable:
            self.follow.append(issue("LAYA_FILES_UNREADABLE", "这些 LayaAir 或 FairyGUI 文件读不出来，没有统计。", count=found.unreadable))

    def file_scale(self, engine, reason=None):
        reason = reason or issue("ENGINE_IDENTIFY_ONLY", "这个引擎目前只做识别，Prefab、场景等资源对象没有计数。")
        for id, label in (("prefab", "Prefab"), ("scene", "场景"), ("text", "文本条数"), ("material", "材质"),
                          ("shader", "Shader"), ("animation", "动画"), ("effect", "特效")):
            self.metric(id, id, label, basis="unknown", confidence="low", method="—", reason=reason)
        for kind in ("image", "audio", "video", "font", "spine", "dragonbones", "model", "config"):
            row = self.census.get(kind)
            self.metric(kind, kind, LABELS[kind], count=row["files"], bytes=row["bytes"], files=row["files"],
                        basis="estimate", confidence="medium", method="按文件扩展名统计包内文件；图集和合并文件只算一个",
                        evidence=[self.cite(location, "file") for location in row["examples"][:3]])

    # -- document --------------------------------------------------------------------------------------------------

    def document(self, status=None):
        with_engine = self.engine()
        self.derived_stack(with_engine)
        self.rules()
        self.scale(with_engine)
        if with_engine["value"] in ("egret", "cocos2dx") or with_engine["value"] == "laya" and "laya" not in self.facts:
            with_engine["coverage"] = "identify"
        elif with_engine["value"] != "unknown":
            with_engine["coverage"] = "full"
        for field in ("packageName", "versionName", "versionCode", "minSdk", "targetSdk", "abis", "permissions",
                      "signatures", "languages", "orientation"):
            self.platform.setdefault(field, self.finding("platform", field, basis="unknown", confidence="low",
                                                         reason=issue("PLATFORM_FIELD_NOT_FOUND", "包里没有这项信息。")))
        unknown = [row for row in self.metrics if row["basis"] == "unknown"]
        if unknown:
            self.follow.append(issue("METRICS_UNKNOWN", "这些量级没有读出，原因见量级表。", count=len(unknown),
                                     details={row["id"]: row["reason"]["code"] for row in unknown}))
        if status is None:
            content = [row for row in self.census.as_rows() if row["kind"] not in ("other", "text", "config", "archive")]
            if (with_engine["value"] == "unknown" and not content and not self.stack
                    and not any(row["basis"] == "fact" for row in self.platform.values())):
                status = "not_checked"
            elif with_engine["value"] == "unity" and not self.unity_state["read"]:
                status = "partial"
            elif with_engine["value"] == "unknown" and self.facts.get("missingSubpackages"):
                status = "partial"  # the engine is most likely in a subpackage that was not given
            else:
                status = "ok"
        self.mark_engine_parts(with_engine)
        for problem in self.remote.problems:
            self.follow.append(issue("REMOTE_INPUT_UNUSED", f"远程资源材料没有用上：{problem['path']}（{problem['reason']}）"))
        source = self.package.source
        stack = sorted(self.stack, key=lambda row: (row["category"], row["name"]))
        seen, unique = set(), []
        for row in stack:
            if (row["category"], row["name"]) not in seen:
                seen.add((row["category"], row["name"]))
                unique.append(row)
        return dict(contract=CONTRACT, greaVersion=__version__, status=status, generatedUtc=now(),
                    source=dict(name=source.name, kind=self.package.kind,
                                bytes=source.stat().st_size if source.is_file() else sum(m.size for m in self.package.members if not m.container),
                                sha256=self.source_sha, files=sum(not unity_remote.is_remote(m) for m in self.package.members), members=[apk for apk in self.package.apks if apk]),
                    engine=with_engine, platform=self.platform, stack=unique, scale=self.metrics,
                    volumes=[dict(row, label=LABELS.get(row["kind"], row["kind"])) for row in self.census.as_rows()],
                    evidence=self.evidence, followUps=self.follow, media=self.media,
                    bundles=self.bundles, sizes=self.sizes(source), game=self.facts.get("game"), configs=self.facts.get("configs"),
                    coverage=self.not_covered(), overview=self.overview(with_engine, source),
                    limitations=["只读原包里的文件和声明，不运行游戏；运行后下载的内容不在统计内。",
                                 "技术栈按类名、文件名和字符串识别，存在只说明包里带着它，不说明游戏实际使用。",
                                 "保护和加密只报告痕迹，没有解密或绕过。",
                                 *(f"跳过的条目：{', '.join(self.package.skipped[:5])}" for _ in [0] if self.package.skipped)],
                    sections=dict(captures=dict(status="not_run"), gameplay=dict(status="not_run")))


    def configs(self):
        """Every config of the game: declared in its code and loaded at run time, or kept as data in a bundle."""
        declared = ((self.facts.get("game") or {}).get("configs") or {})
        names = declared.get("declared") or []
        _, server, _ = self.facts.get("remoteBundles", ([], None, None))
        obtained, formats, size = [], Counter(), 0
        templates = declared.get("urls") or []
        for name in names:
            for template in templates or [dict(folder="", extension="")]:
                suffix = f"/{template['folder']}{name}{template['extension']}"
                urls = [url for url in self.remote.files if url.split("?", 1)[0].endswith(suffix)]
                if not urls:
                    continue
                url = sorted(urls, key=lambda url: not (server and url.startswith(server)))[0]
                path, known = self.remote.files[url]
                raw = path.read_bytes()
                obtained.append(dict(name=name, url=url, bytes=len(raw), format=cocos_files.sniff(raw)))
                formats[obtained[-1]["format"]] += 1
                size += len(raw)
                break
        data = [dict(item, bundle=bundle["name"]) for bundle in self.bundles for item in bundle.get("data", [])]
        configs = [item for item in data if item["role"] == "config"]
        protocols = [item for item in data if item["role"] == "protocol"]
        stems = {item["path"].rsplit("/", 1)[-1] for item in configs + protocols}
        same = sorted(stems & set(names))
        if not names and not data:
            return None
        total = len(set(names) | {item["path"] for item in configs if item["path"].rsplit("/", 1)[-1] not in names})
        summary = dict(total=total, declared=len(names), groups=declared.get("groups", []), templates=templates,
                       bundleFolders=declared.get("bundleFolders", []), obtained=len(obtained), obtainedBytes=size,
                       formats=dict(formats), obtainedFiles=obtained[:200],
                       bundleData=dict(json=sum(1 for item in configs if item["type"] != "cc.BufferAsset"),
                                       binary=sum(1 for item in data if item["type"] == "cc.BufferAsset"),
                                       protocols=len(protocols), sameAsDeclared=same, other=sum(1 for item in data if item["role"] == "other")),
                       protocolFiles=[dict(path=item["path"], bundle=item["bundle"], bytes=item.get("bytes"), format=item.get("format"))
                                      for item in protocols],
                       encoded=sum(1 for item in obtained if item["format"] == "encoded"),
                       dataEncoded=sum(1 for item in data if item.get("format") == "encoded"))
        return summary

    def config_sentence(self, summary):
        parts = [f"配置共 {summary['total']} 个"]
        if summary["declared"]:
            where = "、".join(f"{row['folder']}<名字>{row['extension']}" for row in summary["templates"]) or "运行时加载"
            formats = summary["formats"]
            if summary["obtained"] and formats.get("encoded") == summary["obtained"]:
                kinds = "全部编码过，无法直接读取"
            else:
                kinds = "、".join(f"{FORMATS.get(k, k)} {v}" for k, v in formats.items())
            parts.append(f"配置 {summary['declared']} 个由代码声明，运行时从 CDN 下载（{where}）；给出的材料里取得 {summary['obtained']} 个"
                         + (f"（{_mb(summary['obtainedBytes'])}，{kinds}）" if summary["obtained"] else ""))
        data = summary["bundleData"]
        extra = []
        if data["json"]:
            extra.append(f"JSON 与文本 {data['json']} 个")
        if data["binary"]:
            notes = []
            if data["protocols"]:
                notes.append(f"其中 {data['protocols']} 个是协议定义")
            if data["sameAsDeclared"]:
                notes.append(f"{len(data['sameAsDeclared'])} 个与代码声明的配置同名")
            extra.append(f"二进制 {data['binary']} 个" + (f"（{'，'.join(notes)}）" if notes else ""))
        if extra:
            parts.append("另有资源包里 " + "、".join(extra))
        if summary["encoded"] and summary["encoded"] != summary["obtained"]:
            parts.append(f"取得的运行时配置中 {summary['encoded']} 个编码过，无法直接读取")
        if summary["dataEncoded"]:
            parts.append(f"资源包里的 {summary['dataEncoded']} 个二进制文件编码过，无法直接读取")
        return "：".join(parts[:2]) + ("；" + "；".join(parts[2:]) if len(parts) > 2 else "") + "。"

    # -- summaries for the report -----------------------------------------------------------------------------------

    def mark_engine_parts(self, engine):
        """Findings that every build of this engine carries are listed with the engine, not as findings of the game."""
        spine = next((row["count"] for row in self.metrics if row["id"] == "spine" and row["count"]), 0)
        game_network = any(row["category"] == "network" and row.get("rule") is None and row.get("origin") != "engine"
                           for row in self.stack)
        includes = []
        for row in self.stack:
            if engine["value"] in ("cocos2", "cocos3") and row["id"] in COCOS_DEFAULTS:
                if row["id"] != "network.websocket" or game_network or row.get("origin") == "engine":
                    row["origin"] = "engine"
            if row["id"] == "animation.spine":
                row["origin"] = "game" if spine else "engine"
                if spine:
                    row["value"] = f"{spine} 个骨骼数据"
            if row.get("origin") == "engine":
                includes.append(row["name"])
        if includes:
            engine["includes"] = sorted(set(includes))
        if (self.facts.get("game") or {}).get("platform", {}).get("apis"):
            # The game code's own calls name these more precisely than the string rules.
            self.stack = [row for row in self.stack if row["id"] not in MINIGAME_RULES]

    def first_package(self, source):
        """Bytes of the package a mini game starts with, when it can be told."""
        configs = [m for m in self.package.members if m.name in ("game.json", "app-config.json")]
        if not configs:
            return None
        config = min(configs, key=lambda m: (m.location.count("/") + m.location.count("!"), m.name != "game.json"))
        if self.package.kind == "wxapkg":
            return source.stat().st_size
        if config.container:
            member = self.package.find(config.container, "")
            return member.size if member else None
        folder = config.path.rsplit("/", 1)[0] + "/" if "/" in config.path else ""
        return sum(m.size for m in self.package.members if not m.container and m.path.startswith(folder)) if folder else None

    def sizes(self, source):
        package = source.stat().st_size if source.is_file() else sum(m.size for m in self.package.members if not m.container)
        _, server, _ = self.facts.get("remoteBundles", ([], None, None))
        remote = None
        if (got := self.facts.get("unityRemote")) and got["files"]:
            bundles = self.unity_state["bundles"]
            remote = dict(files=got["files"], bytes=got["bytes"], declaredNativeFiles=0, bundles=bundles, covered=bundles,
                          sources=self.remote.sources)
        elif server:
            files = self.remote.under(server.rstrip("/") + "/")
            declared = sum(row.get("natives", 0) for row in self.bundles if row["where"] != "package")
            remote = dict(files=len(files), bytes=sum(size or 0 for _, _, size in files), declaredNativeFiles=declared,
                          bundles=len([row for row in self.bundles if row["where"] != "package"]),
                          covered=len([row for row in self.bundles if row["where"] == "remote"]),
                          sources=self.remote.sources)
        return dict(package=package, firstPackage=self.first_package(source), remote=remote)

    def not_covered(self):
        rows = []
        for metric in self.metrics:
            if metric["basis"] == "unknown":
                code = metric["reason"]["code"]
                rows.append(dict(item=metric["label"], reason=metric["reason"]["message"], need=NEEDS.get(code, "")))
        for bundle in self.bundles:
            if "counts" not in bundle:
                rows.append(dict(item=f"资源包 {bundle['name']}", reason=bundle.get("error") or "给出的材料里没有它的配置",
                                 need=NEEDS["REMOTE_BUNDLE_MISSING"]))
        for row in self.follow:
            if row["code"] in ("PACKAGES_ENCRYPTED", "SUBPACKAGES_MISSING"):
                rows.append(dict(item="；".join(map(str, (row.get("details") or {}).get("packages")
                                                      or (row.get("details") or {}).get("roots") or [])) or row["code"],
                                 reason=row["message"], need=NEEDS[row["code"]]))
        configs = self.facts.get("configs") or {}
        if configs.get("declared") and configs["obtained"] < configs["declared"]:
            rows.append(dict(item=f"运行时配置 {configs['declared'] - configs['obtained']} 个",
                             reason=f"代码声明了 {configs['declared']} 个，给出的材料里只有 {configs['obtained']} 个",
                             need="用 --remote 给出含这些配置文件的缓存、索引或 CDN 镜像"))
        if configs.get("encoded") or configs.get("dataEncoded"):
            rows.append(dict(item=f"配置内容（{configs['encoded'] + configs['dataEncoded']} 个文件）", reason="文件编码过，无法直接读取",
                             need="解码方式因游戏而异，以后由项目通过 GREA_CODE_EXTENSIONS 扩展"))
        for item in configs.get("protocolFiles") or []:
            if item.get("format") in (None, "encoded"):
                rows.append(dict(item=f"协议定义 {item['path']}", reason="文件编码过，看不出格式" if item.get("format") else "给出的材料里没有这个文件",
                                 need="解码方式以后由项目通过 GREA_CODE_EXTENSIONS 扩展；消息数暂取代码里的统计"))
        minigame = "minigame" in self.platform
        for field, label in (("packageName", "包名或 AppID"), ("versionName", "版本号")):
            if self.platform.get(field, {}).get("basis") == "unknown" and minigame:
                rows.append(dict(item=label, reason=self.platform[field]["reason"]["message"], need=NEEDS["MINIGAME_FIELD_MISSING"]))
        return rows

    def overview(self, engine, source):
        """A few lines that say what the game is made of."""
        value = lambda field: (self.platform.get(field) or {}).get("value") if (self.platform.get(field) or {}).get("basis") != "unknown" else None
        metric = {row["id"]: row for row in self.metrics if row["basis"] != "unknown"}
        lines = []
        platform = value("buildPlatform") or ("Android" if self.package.apks else None)
        first = [f"{engine['name']} {engine.get('version') or ''}".strip()]
        if platform:
            first.append({"wechatgame": "微信小游戏", "bytedance": "抖音小游戏"}.get(platform, platform))
        if value("orientation"):
            first.append({"portrait": "竖屏", "landscape": "横屏"}.get(value("orientation")[0], value("orientation")[0]))
        if value("designResolution"):
            first.append("设计分辨率 " + value("designResolution").replace("x", "×"))
        if value("resourceVersion"):
            first.append("资源版本 " + value("resourceVersion"))
        if value("packageName"):
            first.append("包名 " + value("packageName"))
        lines.append("，".join(first) + "。")
        sizes = self.sizes(source)
        size = [f"包体 {_mb(sizes['package'])}"]
        if sizes["firstPackage"]:
            size.append(f"首包 {_mb(sizes['firstPackage'])}")
        if sizes["remote"]:
            remote = sizes["remote"]
            size.append(f"已下载的资源 {remote['files']:,} 个文件 {_mb(remote['bytes'])}，读到资源包 {remote['bundles']} 个"
                        if engine["value"] == "unity" else f"远程资源包 {remote['bundles']} 个（覆盖 {remote['covered']} 个，声明原生文件 {remote['declaredNativeFiles']:,} 个"
                        + (f"，已取得 {remote['files']:,} 个文件 {_mb(remote['bytes'])}" if remote["files"] else "") + "）")
        lines.append("，".join(size) + "。")
        game = self.facts.get("game")
        if game:
            messages = game["network"]["messages"]
            code = f"游戏代码 {_mb(game['bytes'])}，{game['classes']:,} 个游戏类"
            if messages["count"]:
                transport = next((row for row in game["network"]["transports"] if row["kind"] == "WebSocket" and row["code"] != "engine"), None)
                code += f"；通信 {messages['count']:,} 个消息号" + (f"，经 {transport['module'].rsplit('/', 1)[-1]} 的 WebSocket" if transport else "")
            lines.append(code + "。")
        counts = [(label, metric[id]["count"]) for id, label in (("prefab", "Prefab"), ("scene", "场景"), ("spine", "Spine"),
                                                                ("audio", "音频"), ("atlas", "图集"), ("sprite", "SpriteFrame"),
                                                                ("image", "图片"), ("font", "字体"))
                  if id in metric and metric[id]["count"]]
        if counts:
            lines.append("资源：" + "、".join(f"{label} {count:,}" for label, count in counts) + "。")
        if self.facts.get("configs"):
            lines.append(self.config_sentence(self.facts["configs"]))
        if game and game["systems"]:
            main = [row for row in game["systems"] if row["name"] != game_code.FRAMEWORK][:8]
            lines.append("主要系统：" + "、".join(f"{row['name']}（{row['classes']} 个类）" for row in main) + "。")
        return lines


def _mb(value):
    if value is None:
        return "未知"
    for unit in ("B", "KB", "MB"):
        if value < 1024:
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} GB"


def _serialized_head(head, size):
    if len(head) < 48:
        return False
    try:
        version = struct.unpack_from(">I", head, 8)[0]
        if not 9 <= version <= 23 and version != 26:
            return False
        end, declared = unity_files.serialized_size(head)
        return declared == size and 20 < end <= size
    except struct.error:
        return False


def directory_digest(package):
    import hashlib
    digest = hashlib.sha256()
    for member in sorted(package.members, key=lambda m: m.path):
        inner = hashlib.sha256(member.read()).hexdigest()
        digest.update(f"{member.path}\0{inner}\n".encode())
    return digest.hexdigest()


def analyse(source, remote=()):
    """The analysis document of one package, or raise Blocked. ``remote``: caches, URL indexes or CDN mirrors."""
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise Blocked("SOURCE_MISSING", "来源不存在。")
    with Package(source) as package:
        scan = Scan(package, RemoteFiles(remote))
        scan.source_sha = sha256_file(source) if source.is_file() else directory_digest(package)
        if package.encrypted:
            plain = [m for m in package.members if m.path not in package.encrypted]
            target = source.parent / (source.name + "-plain")
            commands = [["grea", "source", "decrypt-v1mmwx-wxapkg", "APPID", str(source / name), str(target / name)]
                        for name in package.encrypted]
            if not plain:
                raise Blocked("SOURCE_ENCRYPTED", f"目录里的 {len(package.encrypted)} 个微信包都是加密的。确认有权处理后，用 AppID "
                              "逐个解密到一个新目录，再分析那个目录。", commands[0])
            scan.follow.append(issue("PACKAGES_ENCRYPTED", "这些微信包是加密的，没有读取；解密后重新分析才算完整。",
                                     count=len(package.encrypted), details=dict(packages=package.encrypted), command=commands[0]))
        scan.inventory()
        scan.android()
        scan.scripts()
        if scan.unity_marked():
            scan.unity()
        if not scan.unity_marked():
            scan.cocos()
            scan.game()
        scan.minigame()
        return scan.document()
