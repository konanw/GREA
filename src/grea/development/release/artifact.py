"""The built files of a web Player: roles, sizes, the data container and the content identity."""

import re
import struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import encoded, sha
from grea.kernel.output_limits import BUILD_FILE_BYTES, digest_file

MAGIC = b"UnityWebData1.0\0"
GUID = re.compile(rb"(?m)^build-guid=([0-9a-f]{32})$")
# Files a platform delivers Brotli-compressed. Content bundles are already compressed.
COMPRESSED = ("code", "data", "script")


def role(path):
    if path.startswith("Build/"):
        return {".wasm": "code", ".data": "data", ".js": "script"}.get(path[path.rfind("."):], "other")
    return "streaming" if path.startswith("StreamingAssets/") else "page"


def data_entries(path):
    """(name, offset, size) of every file inside ``*.data``, or None when it is not the plain container."""
    with path.open("rb") as stream:
        head = stream.read(len(MAGIC) + 4)
        if len(head) < len(MAGIC) + 4 or head[:len(MAGIC)] != MAGIC:
            return None
        end, size = struct.unpack("<I", head[len(MAGIC):])[0], path.stat().st_size
        if not len(head) <= end <= min(size, 16 * 1024**2):
            return None
        raw, position, rows = stream.read(end - len(head)), 0, []
    try:
        while position < len(raw):
            offset, length, name = struct.unpack_from("<III", raw, position)
            position += 12 + name
            if position > len(raw) or offset + length > size:
                return None
            rows.append((raw[position - name:position].decode("utf-8"), offset, length))
    except (struct.error, UnicodeDecodeError):
        return None
    return rows


def pin_build_guid(root, value):
    """Replace the random GUID Unity gives every build; without this no two builds are ever equal."""
    changed = []
    for path in sorted(root.glob("Build/*.data")):
        for name, offset, size in data_entries(path) or ():
            if name != "boot.config":
                continue
            with path.open("r+b") as stream:
                stream.seek(offset)
                raw = stream.read(size)
                if len(GUID.findall(raw)) != 1:
                    continue
                stream.seek(offset)
                stream.write(GUID.sub(b"build-guid=" + value.encode(), raw))
            changed.append(dict(path=path.relative_to(root).as_posix(), entry=name, field="build-guid"))
    return changed


def inventory(root):
    rows = []
    for path in sorted(root.rglob("*"), key=lambda path: path.relative_to(root).as_posix()):
        if path.is_symlink():
            fail("RELEASE_ARTIFACT_LINK", path, "构建产物里不应有符号链接。")
        if path.is_file():
            rows.append(dict(path=path.relative_to(root).as_posix(), bytes=path.stat().st_size,
                             sha256=digest_file(path, max_bytes=BUILD_FILE_BYTES)))
    return rows


def content_sha256(rows):
    return sha(encoded(sorted(rows, key=lambda row: row["path"])))


def compressor():
    """The Brotli module, a base dependency: every manifest gives delivered sizes."""
    try:
        import brotli
    except ImportError:
        fail("RELEASE_COMPRESSOR", "brotli", "GREA 的运行环境缺少 brotli，算不出压缩后体积。请重新安装插件，或在源码目录运行 uv sync --frozen。")
    return brotli


def compressed_size(path):
    total, encoder = 0, compressor().Compressor(quality=11, lgwin=22)
    with path.open("rb") as stream:
        while chunk := stream.read(1024**2):
            total += len(encoder.process(chunk))
    return total + len(encoder.finish())


def sizes(root, rows):
    """Bytes by role, raw and as delivered, and what the data file consists of."""
    chosen = [row["path"] for row in rows if role(row["path"]) in COMPRESSED]
    with ThreadPoolExecutor() as pool:
        small = dict(zip(chosen, pool.map(lambda name: compressed_size(root / name), chosen)))
    roles = {}
    for row in rows:
        item = roles.setdefault(role(row["path"]), dict(bytes=0, compressedBytes=0))
        item["bytes"] += row["bytes"]
        item["compressedBytes"] += small.get(row["path"], row["bytes"])
    data = [dict(name=name, bytes=size) for path in sorted(root.glob("Build/*.data")) for name, _, size in data_entries(path) or ()]
    return dict(
        total=dict(bytes=sum(row["bytes"] for row in rows),
                   compressedBytes=sum(item["compressedBytes"] for item in roles.values())),
        roles=roles, data=sorted(data, key=lambda row: -row["bytes"]),
        largest=[dict(path=row["path"], bytes=row["bytes"]) for row in sorted(rows, key=lambda row: -row["bytes"])[:20]],
        compressed=[dict(path=name, compressedBytes=small[name]) for name in sorted(small)])


def platform_of(build):
    """What a build says it is, for choosing the tools before the build itself is checked."""
    import json

    try:
        return json.loads((Path(build) / "release-manifest.json").read_text(encoding="utf-8"))["parameters"]["platform"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_manifest(build, platforms=None):
    """Load a build's manifest and prove the files still are the ones it describes."""
    from jsonschema import Draft202012Validator

    from grea.contracts.release import MANIFEST_DOCUMENT
    from grea.kernel.io import load, read, safe

    build = safe(build)
    path = build / "release-manifest.json"
    if not path.is_file():
        fail("RELEASE_BUILD", build, "这里没有构建结果（缺 release-manifest.json）。请给出 release-build 的输出目录。")
    manifest = load(read(path, max_bytes=256 * 1024**2), max_nodes=8_000_000)
    if error := next(Draft202012Validator(MANIFEST_DOCUMENT).iter_errors(manifest), None):
        fail("RELEASE_MANIFEST", path, error.message[:500])
    if platforms and manifest["parameters"]["platform"] not in platforms:
        fail("RELEASE_PLATFORM", manifest["parameters"]["platform"], f"这一步只支持 {'、'.join(platforms)} 的构建。")
    root = build / manifest["artifact"]["root"]
    if content_sha256(inventory(root)) != manifest["artifact"]["contentSha256"]:
        fail("RELEASE_ARTIFACT_CHANGED", root, "产物在构建后被改动，和清单对不上。请重新构建。")
    return manifest, root
