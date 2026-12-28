"""Sizes of a web or Android build by partition, where the data file's bytes come from, and the checks against the platform's hard
limits and the project's own targets."""

import re
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.release import ASSETS_DOCUMENT, BUDGETS, SIZE, SIZE_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import load, read, sha, write_json

from . import artifact, mobile
from .build import load_config
from .weixin_package import Package

UNITS = {"KiB": 1024, "MiB": 1024**2, "GiB": 1024**3}
# What the entries of an Android package are. Thousands of small files can take the room without any of them standing out.
KINDS = {"code": "原生代码", "java": "Java 代码", "data": "场景和内置资源", "streaming": "StreamingAssets", "resources": "安卓资源"}
LABELS = {"main": "主包", "package": "包内总量", "startup": "首次下载"}
MIB = 1024**2
# Hard limits of the code package, read 2026-12-18 from the pages below (both last edited 2026-04-09). The first download
# has none. The pages write "M" without saying whether that is 10^6 or 2^20 bytes.
LIMITS = {"weixin": dict(
    values=dict(main=4 * MIB, package=30 * MIB),
    sources=["https://developers.weixin.qq.com/minigame/dev/guide/base-ability/subPackage/useSubPackage.html",
             "https://developers.weixin.qq.com/minigame/dev/guide/base-ability/code-package.html"],
    checked="2026-12-18，页面最后编辑于 2026-04-09",
    unit="页面写作 M，没有说明是 1,000,000 还是 1,048,576 字节，这里按 1,048,576 计算，以开发者工具的结果为准")}
# Google Play, read 2026-12-20 (the page shows no date of its own). It writes MB and GB without a definition; the decimal,
# smaller one is used. AAB sizes are compressed download sizes, an APK counts as the whole file.
PLAY = dict(sources=["https://support.google.com/googleplay/android-developer/answer/9859372"], checked="2026-12-20，页面没有标注更新日期",
            unit="页面写作 MB 和 GB，没有说明进制，这里按较严的 1,000,000 和 1,000,000,000 字节计算，以 Play 管理中心的结果为准")
PLAY_LIMITS = {"aab": dict(main=500 * 10**6, package=4 * 10**9), "apk": dict(package=100 * 10**6)}
NAMES = {"weixin": "微信", "googleplay": "Google Play "}
REASONS = {"scene": "由场景 {} 引用", "resources": "在 Resources 目录里或被那里的资源引用，随整个目录自动打进包",
           "builtin": "是 Unity 内置资源或构建时生成的内容", "other": "由其他资源或工程设置引用，没有场景直接使用它"}
BUILTIN = ("Resources/unity_builtin_extra", "Library/unity default resources", "Library/unity editor resources", "Built-in ")
NO_SOURCE = "(构建生成，没有源文件)"
TOP = 20
ANDROID_NOTES = {
    "apk": ("按安装包文件大小判断。100 MB 是 Google Play 对仍在用 APK 发布的应用的限制，新应用要用 AAB。",
            "其他应用商店的上限没有内置，用 Release/release.json 的 budget.package 写自己的目标。"),
    "aab": ("按 bundletool 估算的下载体积判断，取各机型里最大的一个。主包是 base 模块，包内是首次安装时下载的全部模块。",),
}
PACKAGE_NOTE = "包内是页面、脚本和代码，startupData 为 package 时再加数据文件。StreamingAssets 和 remote 目录按放在服务器上计算。"
WEIXIN_NOTE = "主包和包内按给出的小游戏代码包统计，用文件原来的字节。上传后平台会改写脚本，最终以开发者工具的数字为准。"
MAIN_NOTE = "网页版本身没有主包。用 --weixin-package 给出由它转成的小游戏代码包，才能统计和判定。"
NOTES = (
    "体积按压缩后字节判断：代码、数据和脚本按 Brotli 计算，其余文件按原始字节计算。",
    PACKAGE_NOTE,
    MAIN_NOTE,
    "首次下载是页面、脚本、代码和数据文件，不含 StreamingAssets，也不含游戏启动时自己再下载的内容。平台对它没有硬上限。",
    "资源大小是 Unity 打包时的未压缩字节，和压缩后的文件大小不能直接相加。",
    "本地估算只供参考，平台的包体限制以平台工具给出的结果为准。",
)


def budget_bytes(value):
    if isinstance(value, int):
        return value
    number, unit = re.fullmatch(r"([0-9.]+)(KiB|MiB|GiB)", value).groups()
    return round(float(number) * UNITS[unit])


def mib(count):
    return f"{count / 1024**2:.2f} MiB"


def part(rows):
    rows = sorted(rows, key=lambda row: (-row["compressedBytes"], row["path"]))
    return dict(bytes=sum(row["bytes"] for row in rows), compressedBytes=sum(row["compressedBytes"] for row in rows),
                files=len(rows), largest=rows[:TOP])


def partitions(manifest, root, startup_data="remote"):
    """Package, main package, startup download and remote content, with delivered bytes per file."""
    known = manifest["sizes"].get("compressed")
    if known is None:  # Builds from before the per-file record.
        known = [dict(path=row["path"], compressedBytes=artifact.compressed_size(root / row["path"]))
                 for row in manifest["files"] if artifact.role(row["path"]) in artifact.COMPRESSED]
    delivered = {row["path"]: row["compressedBytes"] for row in known}
    package = [dict(path=row["path"], bytes=row["bytes"], compressedBytes=delivered.get(row["path"], row["bytes"]))
               for row in manifest["files"]]
    served = [dict(path=row["path"], bytes=row["bytes"], compressedBytes=row["bytes"])
              for row in manifest.get("remote", {}).get("files", [])]
    inside = ("page", "script", "code", "other", *(("data",) if startup_data == "package" else ()))
    kept = [row for row in package if artifact.role(row["path"]) in inside]
    remote = [row for row in package if artifact.role(row["path"]) not in inside] + served
    return dict(main=part(kept), package=part(kept),
                startup=part([row for row in package if artifact.role(row["path"]) != "streaming"]), remote=part(remote))


def scene_path(text):
    """Unity names a scene by its build index and path, as in "Scene 0 (Assets/Boot.unity)"; only the path is kept."""
    found = re.search(r"(Assets|Packages)/.+\.unity", text)
    return found.group(0) if found else text


def reason(path, scenes, files=()):
    if scenes:
        return "scene"
    if not path or path == NO_SOURCE or path.startswith(BUILTIN):
        return "builtin"
    # Unity packs the Resources folders, with everything they reference, into resources.assets.
    return "resources" if "/Resources/" in f"/{path}" or "resources.assets" in files else "other"


def sources(document):
    """Source assets by packed bytes, each with the files it went into and why it was included."""
    used = {row["asset"]: sorted({scene_path(text) for text in row["scenes"]}) for row in document["scenes"]}
    merged = {}
    for packed in document["files"]:
        for asset in packed["assets"]:
            path = asset["path"] or NO_SOURCE
            row = merged.setdefault(path, dict(path=path, bytes=0, types=set(), files=set()))
            row["bytes"] += asset["bytes"]
            row["types"].add(asset["type"])
            row["files"].add(packed["file"])
    rows = [dict(row, types=sorted(row["types"]), files=sorted(row["files"]), scenes=used.get(row["path"], []),
                 reason=reason(row["path"], used.get(row["path"]), row["files"])) for row in merged.values()]
    return sorted(rows, key=lambda row: (-row["bytes"], row["path"]))


def packed_files(document):
    rows = [dict(file=packed["file"], bytes=packed["overhead"] + sum(asset["bytes"] for asset in packed["assets"]))
            for packed in document["files"]]
    return sorted(rows, key=lambda row: (-row["bytes"], row["file"]))


def describe(source):
    why = REASONS[source["reason"]].format("、".join(source["scenes"][:5]) + ("等" if len(source["scenes"]) > 5 else ""))
    return f"{source['path']}（{mib(source['bytes'])}，未压缩，{'、'.join(source['types'])}），{why}"


def problem(name, limit, actual, partition, top, what):
    """Which limit, by how much, the largest file and, for the data file, the largest asset and who uses it."""
    largest = partition["largest"][0] if partition["largest"] else None
    data = next((row for row in partition["largest"] if row["path"].endswith(".data")), None)
    inside = next((row for row in partition["largest"] if "assets/bin/Data/" in row["path"]), None)
    message = f"{LABELS[name]} {mib(actual)}（{actual:,} 字节），超出{what} {mib(limit)}，多了 {mib(actual - limit)}。"
    if largest:
        message += f"最大的文件是 {largest['path']}（压缩后 {mib(largest['compressedBytes'])}）。"
    source = top if data or inside else None
    if source and not data:
        message += f"打进包里最大的资源是 {describe(source)}。"
    elif source:
        message += f"数据文件 {data['path']} 压缩后 {mib(data['compressedBytes'])}，其中最大的资源是 {describe(source)}。"
    code = "BUDGET_EXCEEDED" if what.endswith("硬上限") else "BUDGET_TARGET_MISSED"
    return dict(code=code, budget=name, message=message, file=largest["path"] if largest else None, source=source)


def judge(parts, limits, targets, top, platform, notes, main_measured=False):
    """One row per budget item: over the hard limit fails, over the project's target only reminds."""
    checks, problems, warnings = [], [], []
    for name in BUDGETS:
        limit, target = limits.get(name), targets.get(name)
        if target and limit and target >= limit:
            notes.append(f"工程目标 {LABELS[name]} {mib(target)} 不低于{NAMES[platform]}的硬上限 {mib(limit)}，按硬上限判断。")
            target = None
        if not (limit or target):
            continue
        if name not in parts:
            notes.append(f"工程目标 {LABELS[name]} 不适用于这种构建，没有检查。")
            continue
        if name == "main" and not main_measured:
            checks.append(dict(budget=name, state="not_checked", limit=limit, target=target, actual=None, over=0))
            continue
        actual = parts[name]["compressedBytes"]
        state = "exceeded" if limit and actual > limit else "target_missed" if target and actual > target else "within"
        bound = limit if state == "exceeded" else target if state == "target_missed" else None
        checks.append(dict(budget=name, state=state, limit=limit, target=target, actual=actual, over=actual - bound if bound else 0))
        if state == "exceeded":
            problems.append(problem(name, limit, actual, parts[name], top, f"{NAMES[platform]}的硬上限"))
        elif state == "target_missed":
            warnings.append(problem(name, target, actual, parts[name], top, "工程目标"))
    verdict = "exceeded" if problems else "within" if any(row["actual"] is not None and row["limit"] for row in checks) else "not_checked"
    return verdict, checks, problems, warnings


def program(raw):
    """The program of a build or of the package made from it, without compression; None for another file."""
    if raw.startswith(b"\0asm"):
        return raw
    decoder = artifact.compressor()
    try:
        opened = decoder.decompress(raw)
    except decoder.error:
        return None
    return opened if opened.startswith(b"\0asm") else None


def weixin_partitions(folder, manifest, root):
    """Main package and all packages as they are uploaded. The package has to contain the program of this build."""
    package = Package(folder)
    built = {row["sha256"] for row in manifest["files"] if row["path"].endswith(".wasm")}
    programs = (program(package.raw(row["path"])) for row in package.files if row["path"].endswith((".wasm", ".br", ".unityweb")))
    if not any(raw is not None and sha(raw) in built for raw in programs):
        fail("WEIXIN_PACKAGE_OTHER_BUILD", folder, "这个小游戏代码包里的程序不是这次构建的。用同一次构建转成的包。")

    def rows(files):
        return part([dict(path=row["path"], bytes=row["bytes"], compressedBytes=row["bytes"]) for row in files])

    return dict(main=rows(package.main()), package=rows(package.files))


def read_assets(build, manifest):
    entry = manifest.get("assets")
    if not entry:
        return None
    raw = read(Path(build) / entry["path"], max_bytes=512 * 1024**2)
    if sha(raw) != entry["sha256"]:
        fail("RELEASE_ASSETS_CHANGED", Path(build) / entry["path"], "资源清单在构建后被改动，和构建清单对不上。请重新构建。")
    document = load(raw, max_nodes=50_000_000)
    Draft202012Validator(ASSETS_DOCUMENT).validate(document)
    return document


def download_sizes(package, editor):
    """(base module, everything at install time) of an AAB in bytes, the largest over all devices, as Google Play counts them."""
    from .android_tools import Tools

    tools = Tools(editor)
    with tempfile.TemporaryDirectory(prefix="grea-aab-") as folder:
        apks = Path(folder) / "game.apks"
        tools.run(tools.java, "-jar", tools.bundletool, "build-apks", f"--bundle={package}", f"--output={apks}")
        result = []
        for extra in (["--modules=base"], []):
            table = tools.run(tools.java, "-jar", tools.bundletool, "get-size", "total", f"--apks={apks}", *extra)
            found = [line for line in table.splitlines() if re.fullmatch(r"\d+,\d+", line.strip())]
            if not found:
                fail("RELEASE_SIZE_TOOL", package, "bundletool 没有给出体积：" + table[-500:])
            result.append(int(found[-1].split(",")[1]))
        return tuple(result)


def android_partitions(manifest, root, editor):
    package = root / manifest["files"][0]["path"]
    rows = sorted(mobile.contents(package), key=lambda row: (-row["compressedBytes"], row["path"]))
    parts = dict(package=dict(part(rows), compressedBytes=package.stat().st_size))
    if package.suffix == ".aab":
        if not editor:
            fail("EDITOR_MISSING", "--editor-path", "量 AAB 的下载体积要用 Unity 自带的 bundletool，没有找到支持的 Unity。")
        base, total = download_sizes(package, editor)
        parts["package"]["compressedBytes"] = total
        parts["main"] = dict(part([row for row in rows if row["path"].startswith("base/")]), compressedBytes=base)
    return parts


def size(build, config=None, platform=None, editor=None, weixin_package=None):
    manifest, root = artifact.read_manifest(build, ("web", "android"))
    android = manifest["parameters"]["platform"] == "android"
    platform = platform or ("googleplay" if android else "weixin")
    if android != (platform == "googleplay"):
        fail("RELEASE_PLATFORM", platform, f"{NAMES[platform].strip()}的限制不适用于 {manifest['parameters']['platform']} 构建。")
    if weixin_package and platform != "weixin":
        fail("RELEASE_PLATFORM", platform, "--weixin-package 只用于网页版构建。")
    build = Path(build).absolute()
    if config and not Path(config).is_file():
        fail("RELEASE_CONFIG", config, "找不到这个配置文件。")
    settings = Path(config) if config else build / "release-config.json"
    settings = load_config(settings) if settings.is_file() else {}
    targets = {name: budget_bytes(value) for name, value in settings.get("budget", {}).items()}
    if android:
        kind = manifest["parameters"]["package"]
        parts, notes = android_partitions(manifest, root, editor), list(ANDROID_NOTES[kind])
        hard = dict(PLAY, values=PLAY_LIMITS[kind])
        kinds = sorted(manifest["sizes"]["roles"].items(), key=lambda item: -item[1]["compressedBytes"])
        notes.append("包内按用途：" + "、".join(f"{KINDS[name]} {mib(row['compressedBytes'])}" for name, row in kinds) + "。")
    else:
        parts, notes = partitions(manifest, root, settings.get("startupData", "remote")), list(NOTES)
        hard = LIMITS[platform]
        if weixin_package:
            parts.update(weixin_partitions(weixin_package, manifest, root))
            notes = [WEIXIN_NOTE if note == MAIN_NOTE else note for note in notes if note != PACKAGE_NOTE]
    document = read_assets(build, manifest)
    found = sources(document) if document else None
    if document is None:
        notes.append("这次构建没有记录资源清单，无法指出最大的资源。用当前版本的 release-build 重新构建。")
    for name in manifest.get("remote", {}).get("missing", []):
        notes.append(f"远程目录 {name} 在构建后不存在，远程资源没有计入。请检查 contentBuild 是否写到了这里。")
    verdict, checks, problems, warnings = judge(parts, hard["values"], targets, found[0] if found else None, platform, notes, android or bool(weixin_package))
    result = dict(contract=SIZE, verdict=verdict, platform=platform, limits=hard,
                  contentSha256=manifest["artifact"]["contentSha256"], partitions=parts, checks=checks, problems=problems,
                  warnings=warnings, data=dict(entries=manifest["sizes"]["data"], packed=packed_files(document) if document else []),
                  sources=found[:TOP] if found is not None else None, notes=notes)
    Draft202012Validator(SIZE_DOCUMENT).validate(result)
    parent = build / "size"
    parent.mkdir(exist_ok=True)
    directory = parent / f"attempt-{len(list(parent.glob('attempt-*'))) + 1}"
    directory.mkdir()
    write_json(directory / "size.json", result)
    return dict(result, report=str(directory / "size.json"))
