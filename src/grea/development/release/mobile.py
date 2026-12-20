"""Android packages and Xcode projects: the settings a build gets, what the package holds, and the symbols kept beside it."""

import shutil
import struct
import zipfile

from grea.host.acquisition import home
from grea.kernel.errors import fail
from grea.kernel.io import sha
from grea.kernel.output_limits import BUILD_FILE_BYTES, digest_file

from .artifact import GUID

NAME = "game"
XCODE = "xcode"
SYMBOLS = "symbols"
BOOT, APP_GUID = "assets/bin/Data/boot.config", "assets/bin/Data/unity_app_guid"
# Without the functions of these two a native crash of a game cannot be read.
NEEDED = ("libil2cpp.so", "libunity.so")


def android_home():
    """Gradle's downloads and the test signing key, kept in GREA's folder instead of the user's home."""
    folder = home() / "android"
    places = dict(GRADLE_USER_HOME=folder / "gradle", ANDROID_USER_HOME=folder / "user")
    for place in places.values():
        place.mkdir(parents=True, exist_ok=True)
    return {name: str(place) for name, place in places.items()}


def download_failure(log):
    """The first line that proves Gradle could not fetch a dependency."""
    lines = [line.strip() for line in log.splitlines()]
    return next((line[:400] for line in lines if line.startswith(("> Could not resolve", "Could not resolve", "> Could not GET", "Could not GET"))), None)


def parameters(config, platform, package, version, build_number):
    common = dict(package=XCODE if platform == "ios" else package, applicationId=config.get("applicationId"), version=version,
                  buildNumber=build_number)
    if platform == "android":
        common["architectures"] = sorted(config.get("androidArchitectures", ["arm64-v8a"]))
    return common


def job(player, chosen, guid):
    name = XCODE if chosen["package"] == XCODE else f"{NAME}.{chosen['package']}"
    return dict(output=str(player / name), package=chosen["package"], applicationId=chosen["applicationId"] or "", buildGuid=guid,
                version=chosen["version"] or "", buildNumber=chosen["buildNumber"] or 0, architectures=chosen.get("architectures", []))


def build_id(raw):
    """The GNU build ID of an ELF library: the one value a stripped library and its symbols share."""
    try:
        if raw[:4] != b"\x7fELF" or raw[5] != 1:
            return None
        wide = raw[4] == 2
        table = struct.unpack_from("<Q" if wide else "<I", raw, 0x28 if wide else 0x20)[0]
        size, count = struct.unpack_from("<HH", raw, 0x3A if wide else 0x2E)
        for index in range(count):
            section = table + index * size
            if struct.unpack_from("<I", raw, section + 4)[0] != 7:  # SHT_NOTE
                continue
            place, length = struct.unpack_from("<QQ", raw, section + 0x18) if wide else struct.unpack_from("<II", raw, section + 0x10)
            end = place + length
            while place + 12 <= end:
                name, body, kind = struct.unpack_from("<III", raw, place)
                place += 12
                owner, value = raw[place:place + name], place + (name + 3) // 4 * 4
                if kind == 3 and owner == b"GNU\0":
                    return raw[value:value + body].hex()
                place = value + (body + 3) // 4 * 4
    except (struct.error, IndexError):
        pass
    return None


def inside(name, package):
    """An entry's path without the bundle module it belongs to."""
    return name.partition("/")[2] if package.suffix == ".aab" else name


def library(name):
    """(architecture, file) of a native library entry, or None."""
    parts = name.split("/")
    return (parts[-2], parts[-1]) if len(parts) >= 3 and parts[-3] == "lib" and parts[-1].endswith(".so") else None


def match_symbols(package, symbols):
    """Every native library of the package, and whether the archive holds the symbols of exactly that library."""
    with zipfile.ZipFile(symbols) as archive:
        known = {build_id(archive.read(row)) for row in archive.infolist() if not row.is_dir()} - {None}
    rows = []
    with zipfile.ZipFile(package) as archive:
        for name in sorted(archive.namelist()):
            if found := library(name):
                value = build_id(archive.read(name))
                rows.append(dict(name="/".join(found), buildId=value, symbols=value in known))
    return rows


def collect(output, player, chosen, report, guid):
    """Check the Editor's result, move what must not be shipped beside it, and describe both."""
    app = dict(id=report["applicationId"], version=report["version"], buildNumber=report["buildNumber"])
    package = player / (XCODE if chosen["package"] == XCODE else f"{NAME}.{chosen['package']}")
    # Unity puts its symbols, the C++ sources and compiler notes beside the result. None of them is delivered.
    kept = output / SYMBOLS
    kept.mkdir()
    for extra in sorted(player.iterdir()):
        if extra != package:
            shutil.move(extra, kept / extra.name)
    if chosen["package"] == XCODE:
        return _collect_xcode(package, guid), dict(app=app)
    if not package.is_file() or not zipfile.is_zipfile(package):
        fail("RELEASE_ARTIFACT_FAILED", player, "Unity 报告成功，但没有生成安装包。")
    archives = sorted(kept.glob("*.symbols.zip"))
    if len(archives) != 1:
        fail("RELEASE_SYMBOLS", kept, f"应有且只有一个符号文件，实际有 {len(archives)} 个。没有符号，线上崩溃的堆栈无法还原。")
    rows = match_symbols(package, archives[0])
    missing = [row["name"] for row in rows if row["name"].endswith(NEEDED) and not row["symbols"]]
    if missing or not any(row["name"].endswith(NEEDED[0]) for row in rows):
        fail("RELEASE_SYMBOLS", archives[0], "符号和安装包里的代码对不上：" + ("、".join(missing) or "安装包里没有 libil2cpp.so"))
    symbols = dict(path=archives[0].relative_to(output).as_posix(), bytes=archives[0].stat().st_size,
                   sha256=digest_file(archives[0], max_bytes=BUILD_FILE_BYTES), libraries=rows)
    with zipfile.ZipFile(package) as archive:
        normalized = [dict(path=package.name, entry=name, field="build-guid" if name.endswith(BOOT) else "app-guid")
                      for name in sorted(archive.namelist())
                      if name.endswith(BOOT) and GUID.findall(archive.read(name)) == [guid.encode()]
                      or name.endswith(APP_GUID) and archive.read(name).replace(b"-", b"") == guid.encode()]
    return normalized, dict(app=app, symbols=symbols)


def _collect_xcode(root, guid):
    if not any(root.glob("*.xcodeproj/project.pbxproj")) or not (root / "Data").is_dir():
        fail("RELEASE_ARTIFACT_FAILED", root, "Unity 报告成功，但没有生成 Xcode 工程。")
    path = root / "Data/boot.config"
    raw = path.read_bytes() if path.is_file() else b""
    if len(GUID.findall(raw)) != 1:
        return []
    path.write_bytes(GUID.sub(b"build-guid=" + guid.encode(), raw))
    return [dict(path=f"{XCODE}/Data/boot.config", entry="boot.config", field="build-guid")]


def role(name):
    """What an entry of an Android package is for."""
    if name.startswith("lib/"):
        return "code"
    if name.endswith(".dex"):
        return "java"
    if name.startswith("assets/"):
        return "data" if name.startswith("assets/bin/Data/") else "streaming"
    return "resources"


def xcode_role(name):
    if name.startswith("Data/"):
        return "streaming" if name.startswith("Data/Raw/") else "data"
    return "project"


def contents(package):
    """Every file inside an Android package with its raw and stored bytes."""
    with zipfile.ZipFile(package) as archive:
        return [dict(path=row.filename, bytes=row.file_size, compressedBytes=row.compress_size) for row in archive.infolist() if not row.is_dir()]


def sizes(player, files):
    packages = [player / row["path"] for row in files if row["path"] in (f"{NAME}.apk", f"{NAME}.aab")]
    if packages:
        rows, total = contents(packages[0]), files[0]["bytes"]
        named = [(role(inside(row["path"], packages[0])), row) for row in rows]
        total = dict(bytes=total, compressedBytes=total)
    else:
        # The source tree of an app: its size says nothing about the app that Xcode makes from it.
        rows = [dict(path=row["path"], bytes=row["bytes"], compressedBytes=None) for row in files]
        named = [(xcode_role(row["path"].partition("/")[2]), row) for row in rows]
        total = dict(bytes=sum(row["bytes"] for row in rows), compressedBytes=None)
    roles = {}
    for name, row in named:
        item = roles.setdefault(name, dict(bytes=0, compressedBytes=0))
        item["bytes"] += row["bytes"]
        item["compressedBytes"] = None if row["compressedBytes"] is None else item["compressedBytes"] + row["compressedBytes"]
    largest = sorted(rows, key=lambda row: (-row["bytes"], row["path"]))
    data = [row for name, row in named if name == "data"]
    return dict(total=total, roles=roles,
                data=[dict(name=row["path"], bytes=row["bytes"]) for row in sorted(data, key=lambda row: (-row["bytes"], row["path"]))],
                largest=[dict(path=row["path"], bytes=row["bytes"]) for row in largest[:20]])


def entry_digests(package):
    """SHA-256 of every file inside a package, for telling two packages apart."""
    with zipfile.ZipFile(package) as archive:
        return {row.filename: sha(archive.read(row)) for row in archive.infolist() if not row.is_dir()}
