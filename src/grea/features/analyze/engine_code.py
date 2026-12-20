"""Engine and version as the scripts and the configuration of a mini-game package state them.

A published mini game often keeps its engine inside game.js, or takes it from a plugin of the platform, and leaves its
data on a server. File names then say nothing, but the engine's own code and the plugin declaration do. Only literals
that the engine or its exporter writes are read. A placeholder such as "0.0.0" or "2.0.0 alpha" is not a version.
"""

import json
import re
from dataclasses import dataclass, field

from .unity_files import brotli_data

# The names under which the engines' build tools declare their plugin in the mini-game configuration.
PLUGINS = {"cocos": "cocos", "layaplugin": "laya"}
CONFIGS = ("game.json", "app-config.json")
BINARY = 256 * 1024 * 1024
NATIVE = re.compile(r"libcocos2d(lua|cpp|x)\w*\.so")
COCOS2DX = re.compile(rb"cocos2d-x[- ]v?(\d+\.\d+(?:\.\d+)?)")
OPEN_DATA = "subcontext.js"  # the script WeChat builds from the open data context, a small program of its own
UNITY_NUMBER = r"\d+\.\d+\.\d+[abfpt]\d+(?:c\d+)?"
NUMBER = r"\d+\.\d+\.\d+"
QUOTE = r"[\"'`]"

# What only the engine's own code, or code compiled for it, contains.
MARKERS = {
    "unity": re.compile(r"\bunityNamespace\b|\bwebgl\.wasm\.framework\.unityweb\b"),
    "cocos": re.compile(r"\bcc\.ENGINE_VERSION\s*=|\bcc\._RF\.push\("),
    "laya": re.compile(r"\bLaya(?:3D)?\.init\(|\bLaya\.stage\.addChild\(|\bisWXOpenDataContext\s*=\s*!1\s*,\s*\w+\.isWXPosMsg\b"),
    "egret": re.compile(r"\.runEgret\s*=\s*function|\begret\.runEgret\("),
}
VERSIONS = {
    # The exporter writes the editor's version, which may go on after a line break ("2022.3.62t7\n2").
    "unity": (re.compile(rf"\bunityVersion[\"']?\s*[:=]\s*{QUOTE}({UNITY_NUMBER})(?=\s|\\[nr]|{QUOTE})"),),
    "cocos": (re.compile(rf"\b(?:cc\.ENGINE_VERSION|CocosEngine)\s*=\s*{QUOTE}([23]\.\d+\.\d+){QUOTE}"),),
    # Minified code renames the Laya class; the static fields beside the version stay.
    "laya": (re.compile(rf"\bLaya(?:Env)?\.version\s*=\s*{QUOTE}({NUMBER}){QUOTE}"),
             re.compile(rf"\b([\w$]+)\.loader\s*=\s*null\s*[,;]\s*\1\.version\s*=\s*{QUOTE}(?P<version>{NUMBER}){QUOTE}")),
    "egret": (re.compile(rf"\bCapabilities\.engineVersion\s*=\s*{QUOTE}({NUMBER}){QUOTE}"),
              re.compile(rf"\bengineVersion\s*=\s*{QUOTE}({NUMBER}){QUOTE}\s*[,;]\s*[\w$.]+\.renderMode\b")),
}


@dataclass
class Declared:
    """What a package states about one engine. ``evidence``: (location, kind, detail) of the rows that decided."""

    version: str = None
    source: str = None                 # "plugin", "code" or "open-data"
    conflict: list = field(default_factory=list)
    evidence: list = field(default_factory=list)


def plugins(raw, name):
    """[(engine, version or None, location)] of the engine plugins one game.json or app-config.json declares."""
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return []
    if not isinstance(value, dict):
        return []
    packages = value.get("subpackages") or value.get("subPackages") or []
    rows = []
    for owner in [value, *(packages if isinstance(packages, list) else [])]:
        for key in ("plugins", "gamePlugins") if isinstance(owner, dict) else ():
            for plugin, row in (owner[key].items() if isinstance(owner.get(key), dict) else ()):
                engine = PLUGINS.get(str(plugin).lower()) if isinstance(row, dict) else None
                if engine:
                    version = str(row.get("version") or "")
                    rows.append((engine, version if re.fullmatch(NUMBER, version) else None, f"{name}#{key}.{plugin}"))
    return rows


def native_cocos(members):
    """(version or None, whether it runs Lua, location) of Cocos2d-x in a WebAssembly module or a native library, or None.

    The engine names its version in its own code; a Creator package carries other file names and is told apart before."""
    for member in members:
        name = member.name.lower()
        if member.size > BINARY or not (name.endswith((".wasm", ".wasm.br")) or NATIVE.fullmatch(name)):
            continue
        raw = member.read()
        if name.endswith(".br"):
            raw = brotli_data(raw, BINARY, (b"\0asm",)) or b""
        if b"cocos2d-x" in raw:
            versions = {match[1].decode() for match in COCOS2DX.finditer(raw)}
            return versions.pop() if len(versions) == 1 else None, re.search(rb"\bLua 5\.\d", raw) is not None, member.location
    return None


def _open_data(location):
    return location.rsplit("!", 1)[-1].rsplit("/", 1)[-1].lower() == OPEN_DATA


def declared(members, texts):
    """{engine: Declared} of a package. ``texts``: [(location, text)] of its script files.

    A plugin declaration decides before the code, because the platform then runs that version. The open data context
    comes last: it is built on its own and may carry an older engine.
    """
    found = {}                         # engine -> {source: {version or None: [(location, kind, detail)]}}
    marked = set()

    def add(engine, source, version, row):
        found.setdefault(engine, {}).setdefault(source, {}).setdefault(version, []).append(row)

    for member in members:
        if member.name in CONFIGS:
            for engine, version, location in plugins(member.read(), member.location):
                add(engine, "plugin", version, (location, "engine-plugin", version))
    for location, text in texts:
        source = "open-data" if _open_data(location) else "code"
        for engine, marker in MARKERS.items():
            versions = {match.groupdict().get("version") or match[1]
                        for pattern in VERSIONS[engine] for match in pattern.finditer(text)} - {"0.0.0"}
            for version in sorted(versions):
                add(engine, source, version, (location, "engine-code-version", version))
            if match := marker.search(text):
                marked.add(engine)
                if not versions:
                    add(engine, source, None, (location, "engine-code", match[0]))
    if "unity" not in marked:
        found.pop("unity", None)  # any script may name a Unity version; only the exporter's own code makes it a Unity game
    return {engine: _decide(engine, sources) for engine, sources in found.items()}


def _decide(engine, sources):
    for source in ("plugin", "code", "open-data"):
        versions = sorted(version for version in sources.get(source, {}) if version)
        if source == "open-data" and engine == "laya":
            break  # Laya's open data template ships a fixed 2.0.0, whatever version the game uses
        if len(versions) > 1:
            return Declared(conflict=versions, evidence=[row for version in versions for row in sources[source][version][:1]])
        if versions:
            return Declared(version=versions[0], source=source, evidence=sources[source][versions[0]][:3])
    return Declared(evidence=[row for rows in sources.values() for items in rows.values() for row in items][:3])
