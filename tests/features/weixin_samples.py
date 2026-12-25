"""Self-made mini-game packages. Every AppID here is a row of zeros or ones."""

import json
import os
import struct
import sys

import brotli

from tests.features.analyze import samples

FAKE_ID = "wx" + "0" * 16
OTHER_FAKE_ID = "wx" + "1" * 16
URP = "Unity.RenderPipelines.Universal.Runtime"
EXPOSURE = ("URPExposureSettings", "UnityEngine.Rendering.Universal", URP)
FALLOFF = ("URPLightFalloffSettings", "UnityEngine.Rendering.Universal", URP)
FRAMEWORK = "function start(options) { var name = options && options.name; try { return name } catch { return null } }\nexport default start;\n"


def _leb(value):
    out = bytearray()
    while True:
        value, byte = value >> 7, value & 127
        out.append(byte | (128 if value else 0))
        if not value:
            return bytes(out)


def wasm(exports=("memory", "main"), size=6 * 1024**2):
    """A module that only has an export section, and a custom section to give it its size."""
    rows = b"".join(_leb(len(name)) + name.encode() + b"\0" + _leb(index) for index, name in enumerate(exports))
    body = _leb(len(exports)) + rows
    filler = b"\4fill" + bytes(size)
    return b"\0asm\1\0\0\0" + b"\7" + _leb(len(body)) + body + b"\0" + _leb(len(filler)) + filler


def _text(value):
    return struct.pack("<i", len(value)) + value.encode() + bytes(-len(value) % 4)


def references(*rows, before=b"\0\0\0\0name"):
    """A settings object whose managed references are ``rows`` [(type, data)], as Unity 6000.7 writes them."""
    names = b"".join(_text(text) for kind, _ in rows for text in kind)
    table = b"".join(struct.pack("<qii", 5_000_000_000_000 + index, index, len(data)) for index, (_, data) in enumerate(rows))
    count = struct.pack("<i", len(rows))
    return before + count + names + count + table + b"".join(data for _, data in rows) + bytes(8)


def settings_file(exposure):
    """``exposure``: True, False, or None for a pipeline that has no such setting."""
    rows = [(FALLOFF, struct.pack("<ii", 0, 1))]
    if exposure is not None:
        rows.append((EXPOSURE, struct.pack("<ii", 1, int(exposure))))
    # The script object of the class names it a first time, without a value.
    script = b"".join(_text(text) for text in EXPOSURE) if exposure is not None else b""
    return bytes(64) + script + bytes(12) + references(*rows)


def data(*, exposure=False, assemblies=("Game", "UnityEngine.UI"), names=("Game", "Shop"), texts=b"", boot=b"build-guid=0\n", settings=None):
    settings = settings_file(exposure) if settings is None else settings
    return samples.web_data({
        "data.unity3d": samples.unityfs([("globalgamemanagers", b"\0" * 32, 4), ("globalgamemanagers.assets", settings, 4)], at_end=True),
        "ScriptingAssemblies.json": json.dumps(dict(names=[f"{name}.dll" for name in assemblies])).encode(),
        "boot.config": boot,
        "Il2CppData/Metadata/global-metadata.dat": samples.metadata_counted([f"{assemblies[0]}.dll", *names], version=112) + texts})


def package(root, *, program=None, engine_data=None, framework=FRAMEWORK, app_id=FAKE_ID, files=None, code_name="1.wasm.br"):
    """A Unity mini-game package with a program and a data subpackage. ``files`` {path: text} adds or replaces files."""
    texts = {
        "game.js": "import './framework';\n", "framework.js": framework,
        "game.json": json.dumps(dict(deviceOrientation="portrait", subpackages=[
            dict(name="wasmcode", root="wasmcode/"), dict(name="data-package", root="data-package/")])),
        "project.config.json": json.dumps(dict(appid=app_id, setting=dict(es6=True, babelSetting=dict(ignore=["framework.js"])))),
        "wasmcode/game.js": "", "data-package/game.js": "", **(files or {})}
    for path, text in texts.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    (root / "wasmcode" / code_name).write_bytes(brotli.compress(wasm() if program is None else program, quality=1))
    (root / "data-package/1.data.bin").write_bytes(brotli.compress(data() if engine_data is None else engine_data, quality=1))
    return root


# Stands in for the command line of the WeChat DevTools: like the real one it ends with 0 when a transfer failed, reports
# the sizes it "received", and rewrites scripts. What it sends is decided by mode.txt beside it.
FAKE_TOOL = '''
import json, os, sys
from pathlib import Path
here, words = Path(__file__).parent, sys.argv[1:]
with (here / "calls.jsonl").open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(words, ensure_ascii=False) + "\\n")
mode = (here / "mode.txt").read_text() if (here / "mode.txt").is_file() else "good"
if words[0] in ("close", "cache"):
    sys.exit(0)
assert words[0] in ("preview", "upload") and "GREA_WEIXIN_APPID" not in os.environ
def option(name):
    return words[words.index(name) + 1]
project = Path(option("--project"))
appid = json.loads((project / "project.config.json").read_text())["appid"]
print("- using AppID:", appid)
if mode == "refuse":
    print("[error] code: 10 message: Unexpected token for " + appid)
    sys.exit(0)
sent = Path((here / "old.txt").read_text()) if mode == "stale" else project
total = lambda folder: sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
parts = {row["root"]: total(sent / row["root"]) + 13 for row in json.loads((sent / "game.json").read_text())["subpackages"]}
packages = [dict(name="main", size=total(sent) * 2)] + [dict(name="/" + root, size=size) for root, size in parts.items()]
if mode == "lost":
    packages.pop()
packages.insert(0, dict(name="TOTAL", size=sum(row["size"] for row in packages)))
Path(option("--info-output")).write_text(json.dumps(dict(size=dict(total=1, packages=packages))))
if words[0] == "preview":
    Path(option("--qr-output")).write_bytes(b"picture")
if mode == "changing":
    (project / "game.js").write_text("changed")
print("upload ok")
'''


def tool(folder, mode="good", old=None):
    folder.mkdir()
    (folder / "tool.py").write_text(FAKE_TOOL, encoding="utf-8")
    (folder / "mode.txt").write_text(mode)
    if old:
        (folder / "old.txt").write_text(str(old))
    if os.name == "nt":
        path = folder / "cli.cmd"
        path.write_text(f'@"{sys.executable}" "{folder / "tool.py"}" %*\n')
    else:
        path = folder / "cli"
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "tool.py"}" "$@"\n')
        path.chmod(0o755)
    return path


def calls(path):
    log = path.parent / "calls.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []
