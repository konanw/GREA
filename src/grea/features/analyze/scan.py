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
from grea.kernel.asset_census import Census, LABELS

from . import android, cocos_files, unity_files
from .package_reader import Blocked, Package, sha256_file

RULES = Path(__file__).with_name("stack-rules.json")
TEXT_FILE, TEXT_TOTAL = 32 * 1024 ** 2, 512 * 1024 ** 2
SERIALIZED_READ = 512 * 1024 ** 2
BUNDLE_SUFFIXES = (".unity3d", ".ab", ".assetbundle", ".bundle", ".assets", ".unityweb", ".data", ".bytes", "")
NOT_SERIALIZED = (".json", ".config", ".ress", ".resource", ".txt", ".xml", ".dll", ".dat", ".so", ".manifest")
BUILTIN = ("unity default resources", "unity_builtin_extra")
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


class Scan:
    def __init__(self, package):
        self.package = package
        self.evidence, self._evidence = [], {}
        self.tokens = {}          # class-like names -> first location
        self.texts = []           # (location, text) of script files
        self.stack, self.metrics, self.follow, self.limitations, self.media = [], [], [], [], []
        self.platform = {}
        self.census = Census()
        self.facts = {}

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
                reason=None, id=None):
        row = dict(id=id or f"{category}.{len(self.stack) + 1}", category=category, name=name, basis=basis,
                   confidence=confidence, evidence=list(evidence))
        for key, item in (("value", value), ("version", version), ("rule", rule), ("reason", reason)):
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
                   or ".unityweb" in m.name.lower() or getattr(m, "head", b"").startswith((b"UnityFS", b"UnityWeb"))
                   for m in self.package.members)

    def unity(self):
        self.webdata()
        self.unity_state = dict(classes=Counter(), bytes=Counter(), scripts={}, behaviours=Counter(), files={},
                                bundlePaths=[], resources=[], versions=Counter(), platforms=Counter(), failures=[],
                                levels=0, read=0, streams=Counter(), bundles=0, compression=Counter())
        files = self.serialized_members()
        for location, data_or_member, joined in files:
            self.read_serialized(location, data_or_member)
        for member in self.package.members:
            if member.head.startswith(b"UnityFS") or (member.name.lower().endswith(BUNDLE_SUFFIXES[:-1]) and member.size > 32
                                                      and member.read(8).startswith(b"UnityFS")):
                self.read_bundle(member)
        self.il2cpp()
        self.managed()

    def webdata(self):
        """Members of WebGL data files (UnityWebData1.0), plain or gzip; brotli is left as a follow-up."""
        from .package_reader import Member
        added = []
        for member in list(self.package.members):
            lower = member.name.lower()
            if not (".data" in lower or "unityweb" in lower) or member.size > 1024 ** 3:
                continue
            head = member.read(16)
            data = None
            if head.startswith(b"UnityWebData1.0"):
                data = member.read()
            elif head.startswith(b"\x1f\x8b"):
                try:
                    data = gzip.decompress(member.read())
                except OSError:
                    data = None
            elif lower.endswith(".br"):
                self.follow.append(issue("UNITY_WEBDATA_BROTLI", f"{member.location} 是 brotli 压缩的 WebGL 数据，当前没有解压，"
                                                                   "其中的对象没有计数。"))
                continue
            if not data or not data.startswith(b"UnityWebData1.0"):
                continue
            header = struct.unpack_from("<I", data, 16)[0]
            at = 20
            while at < header:
                offset, size, length = struct.unpack_from("<III", data, at)
                name = data[at + 12:at + 12 + length].decode("utf-8", errors="replace")
                at += 12 + length
                blob = data[offset:offset + size]
                row = Member(name, size, member.location, lambda limit, blob=blob: blob if limit is None else blob[:limit])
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
        if info.unity and info.unity not in ("0.0.0",):
            state["versions"][info.unity] += 1
        state["platforms"][info.platform] += 1
        builtin = any(part in location for part in BUILTIN)
        objects = {}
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
                    state["bundlePaths"].extend((path, location) for path, _, _ in unity_files.asset_bundle_paths(blob))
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
                container = unity_files.bundle(read)
                state["bundles"] += 1
                state["compression"][container.compression] += 1
                if container.unity:
                    state["versions"][container.unity] += 0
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
        self.facts["cocosVersion"] = (version, exact or evidence)
        self.facts["cocos"] = cocos_files.census(self.package.members)
        self.cocos_settings()

    def cocos_settings(self):
        """Build settings of a published Creator package: platform, design size and where the bundles live."""
        rows = [m for m in self.package.members if m.name.startswith("settings") and m.name.endswith(".json") and m.size < TEXT_FILE]
        for member in sorted(rows, key=lambda m: m.location.count("/")):
            try:
                value = json.loads(member.read())
            except (ValueError, UnicodeError, RecursionError):
                continue
            if not isinstance(value, dict) or "CocosEngine" not in value:
                continue
            assets = value.get("assets") if isinstance(value.get("assets"), dict) else value
            where = member.location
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
            self.facts["remoteBundles"] = (remote, server, where)
            if isinstance(server, str) and server:
                match = re.search(r"/v(?:ersions?)?/?(\d+(?:\.\d+){1,3})/?$", server)
                if match:
                    self.platform["resourceVersion"] = self.finding(
                        "platform", "resourceVersion", basis="inference", confidence="medium", value=match[1],
                        evidence=[self.cite(where + "#server", "creator-settings", server)],
                        reason=issue("VERSION_FROM_URL", "取自远程资源地址里的版本段，不是包的版本号。"))
            if remote:
                self.stack.append(self.finding("resource-loading", "远程 Asset Bundle", basis="fact", confidence="high",
                                               value=dict(bundles=remote, server=server),
                                               evidence=[self.cite(where + "#remoteBundles", "creator-settings", ", ".join(remote))]))
            return

    # -- conclusions -----------------------------------------------------------------------------------------------

    def engine(self):
        names = self.names
        if self.unity_marked():
            versions = self.unity_state["versions"] if hasattr(self, "unity_state") else Counter()
            version = max(versions, key=lambda key: versions[key]) if versions else None
            marker = next((m.location for m in self.package.members if m.name in ("libunity.so", "global-metadata.dat")
                           or m.path.startswith(("assets/bin/Data/", "Data/"))), None) or "Unity 文件"
            evidence = [self.cite(marker, "unity-marker")]
            serialized = next((row["location"] for row in self.evidence if row["kind"] == "unity-serialized"), None)
            if version and serialized:
                evidence.append(self.cite(serialized + "#unityVersion", "unity-version", version))
            return self.finding("engine", "Unity", id="engine", basis="fact" if version else "inference",
                                confidence="high", value="unity", version=version, evidence=evidence,
                                reason=None if version else issue("UNITY_VERSION_UNKNOWN", "找到了 Unity 文件，但没有读出版本。"))
        version, rows = self.facts.get("cocosVersion", (None, []))
        cocos2 = any(name in names for name in COCOS2_NAMES) or any("legacy-creator-settings" == row["kind"] for row in rows)
        cocos3 = any(name in names for name in COCOS3_NAMES) or any(row["kind"] == "creator-published-settings" and
                                                                     str(row.get("version", "")).startswith("3.") for row in rows)
        if version or cocos2 or cocos3 or rows:
            major = version.split(".")[0] if version else ("3" if cocos3 and not cocos2 else "2" if cocos2 else None)
            evidence = [self.cite(row["path"], row["kind"], row.get("version")) for row in (rows[:5])]
            marker = [m.location for m in self.package.members if m.name.lower() in COCOS2_NAMES + COCOS3_NAMES][:3]
            evidence += [self.cite(location, "cocos-engine-file") for location in marker]
            exact = any(row.get("version") == version for row in rows) if version else False
            return self.finding("engine", "Cocos Creator" + (f" {major}.x" if major else ""), id="engine",
                                value="cocos3" if major == "3" else "cocos2" if major == "2" else "unknown",
                                version=version, basis="fact" if exact else "inference",
                                confidence="high" if exact else "medium", evidence=evidence,
                                reason=None if version else issue("COCOS_VERSION_UNKNOWN", "是 Cocos 包，但没有版本声明。"))
        for engine, markers, pattern in (("laya", LAYA_NAMES, r"(?:LayaAir|Laya)[^\n]{0,60}?(\d+\.\d+\.\d+)"),
                                         ("egret", EGRET_NAMES, r"egret[^\n]{0,60}?(\d+\.\d+\.\d+)")):
            found = [m for m in self.package.members if m.name.lower() in markers]
            if found:
                version = None
                for location, text in self.texts:
                    if any(location.endswith(m.path) for m in found):
                        match = re.search(pattern, text[:2 * 1024 * 1024], re.I)
                        version = version or (match and match[1])
                return self.finding("engine", "LayaAir" if engine == "laya" else "Egret", id="engine", value=engine,
                                    version=version, basis="inference", confidence="high",
                                    evidence=[self.cite(m.location, "engine-file") for m in found[:3]],
                                    reason=issue("ENGINE_IDENTIFY_ONLY", "这个引擎目前只做识别，量级按文件扩展名估计。"))
        return self.finding("engine", "未识别", id="engine", value="unknown", basis="unknown", confidence="low",
                            reason=issue("ENGINE_UNKNOWN", "没有找到 Unity、Cocos、Laya 或 Egret 的特征。"))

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
            self.stack.append(self.finding(rule["category"], rule["name"], id=rule["id"], rule=rule["id"],
                                           basis=rule["basis"], confidence=rule["confidence"], evidence=evidence,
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
            for location, text in self.texts:
                if op == "contains" and pattern in text:
                    hits.append((pattern, location))
                elif op == "regex" and re.search(pattern, text):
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
        elif engine["value"] in ("cocos2", "cocos3", "unknown", "laya", "egret") and self.facts.get("js"):
            js = self.facts["js"]
            add(self.finding("language", "JavaScript", basis="fact", confidence="high",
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
            add(self.finding("packing", "Cocos Asset Bundle", basis="fact", confidence="high",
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
        missing = [root for root in roots if root and not any(m.path.startswith(root + "/") for m in self.package.members)]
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
        self.code_metrics()
        self.protocols()
        if kind == "unity":
            self.unity_scale()
        elif kind in ("cocos2", "cocos3") or (kind == "unknown" and self.facts.get("cocos", {}).get("bundles")):
            self.cocos_scale()
        else:
            self.file_scale(kind)

    def code_metrics(self):
        if "il2cpp" in self.facts:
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
                    breakdown={row[2]: row[0] for row in sources} | ({"examples": names[:10]} if names else {}))

    def unity_scale(self):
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
        bundle_prefabs = [path for path, _ in state["bundlePaths"] if path.endswith(".prefab")]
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
                     "Unity 文字在对象内容里，本期只读对象表，没有读内容。", method="—")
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
        remote, server, where = self.facts.get("remoteBundles", ([], None, None))
        local = {row["name"] for row in cocos["bundles"]}
        missing = [name for name in remote if name not in local]
        if missing:
            self.follow.append(issue("REMOTE_BUNDLES_NOT_COUNTED", "这些资源包在远程服务器上，不在包内，里面的 Prefab、场景、图片等没有统计。",
                                     count=len(missing), details=dict(bundles=missing, server=server)))
        if not cocos["bundles"]:
            if missing:
                return self.file_scale("cocos", issue("COCOS_BUNDLES_REMOTE", f"包内没有资源包配置；{len(missing)} 个资源包（"
                                                      + "、".join(missing[:8]) + "）在远程服务器上，没有统计。"))
            return self.file_scale("cocos", issue("COCOS_BUNDLES_MISSING", "包内没有找到 Creator 资源包配置（config.json），资源对象没有计数。"))
        counts, classes = cocos_files.kind_counts(cocos["kinds"])
        evidence = [self.cite(row["location"], "cocos-bundle-config") for row in cocos["bundles"][:3]]
        partial = bool(cocos["unread"])
        basis, confidence = ("estimate", "medium") if partial else ("exact", "high")
        method = "bundle 的 import 文件按根对象类型计数" + (f"；{len(cocos['unread'])} 个文件读不出" if partial else "")
        if partial:
            self.follow.append(issue("COCOS_IMPORTS_UNREAD", "这些 import 文件没有解析出来，相关数量偏少。",
                                     count=len(cocos["unread"]), details=dict(examples=[row["location"] for row in cocos["unread"][:5]])))

        def files_of(kind):
            row = self.census.get(kind)
            return row["files"], row["bytes"]

        for id, label, kinds, census_kind in (
                ("prefab", "Prefab", ("prefab",), None), ("image", "图片纹理", ("image", "sprite", "atlas"), "image"),
                ("audio", "声音", ("audio",), "audio"), ("material", "材质", ("material",), None),
                ("shader", "Shader（Effect）", ("shader",), None), ("animation", "动画", ("animation",), None),
                ("effect", "特效（粒子）", ("effect",), None), ("video", "视频", ("video",), "video"),
                ("model", "模型", ("model",), "model"), ("config", "配置文件", ("config",), None),
                ("font", "字体", ("font",), "font")):
            files, size = files_of(census_kind) if census_kind else (None, None)
            self.metric(id, id, label, count=sum(counts.get(kind, 0) for kind in kinds), bytes=size, files=files,
                        basis=basis, confidence=confidence, method=method + ("；体积为原生文件" if census_kind else ""),
                        evidence=evidence, breakdown={name: n for kind in kinds for name, n in classes.get(kind, {}).items()})
        scenes = cocos["scenes"] or counts.get("scene", 0)
        self.metric("scene", "scene", "场景", count=scenes, basis=basis, confidence=confidence,
                    method="bundle 配置的 scenes 列表", evidence=evidence)
        spine_files = self.census.get("spine")
        self.metric("spine", "spine", "Spine 骨骼数据", count=counts.get("spine", 0), bytes=spine_files["bytes"] or None,
                    files=spine_files["files"] or None, basis=basis, confidence=confidence, method=method, evidence=evidence,
                    breakdown=dict(dragonBones=counts.get("dragonbones", 0)))
        self.metric("text", "text", "界面文本条数", count=cocos["texts"], basis=basis, confidence=confidence,
                    method=f"{cocos['textFiles']} 个 Prefab 和场景里有文字的 Label/RichText/EditBox；不含配置表和代码里的文字",
                    evidence=evidence)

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
        if with_engine["value"] in ("laya", "egret"):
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
                                sha256=self.source_sha, files=len(self.package.members), members=[apk for apk in self.package.apks if apk]),
                    engine=with_engine, platform=self.platform, stack=unique, scale=self.metrics,
                    volumes=[dict(row, label=LABELS.get(row["kind"], row["kind"])) for row in self.census.as_rows()],
                    evidence=self.evidence, followUps=self.follow, media=self.media,
                    limitations=["只读原包里的文件和声明，不运行游戏；运行后下载的内容不在统计内。",
                                 "技术栈按类名、文件名和字符串识别，存在只说明包里带着它，不说明游戏实际使用。",
                                 "保护和加密只报告痕迹，没有解密或绕过。",
                                 *(f"跳过的条目：{', '.join(self.package.skipped[:5])}" for _ in [0] if self.package.skipped)],
                    sections=dict(captures=dict(status="not_run"), gameplay=dict(status="not_run")))


def _serialized_head(head, size):
    if len(head) < 48:
        return False
    try:
        version = struct.unpack_from(">I", head, 8)[0]
        if not 9 <= version <= 23:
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


def analyse(source):
    """The analysis document of one package, or raise Blocked."""
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise Blocked("SOURCE_MISSING", "来源不存在。")
    with Package(source) as package:
        scan = Scan(package)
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
        scan.minigame()
        return scan.document()
