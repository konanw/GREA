"""Unity and Tuanjie mini games: from the published packages and downloads to one converted Unity project.

``prepare`` finds the Player data, the WebAssembly and the bundles, drops duplicates and older versions, and writes plain
Unity files with a manifest of where the fields of the scripts can be read. ``convert`` turns that into a project, in one
batch when the bundles fit the converter's limits. Nothing is downloaded and no encryption is undone.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json

DATA = re.compile(r"(?i)\.data\.unityweb")
CODE = re.compile(r"(?i)\.wasm(\.code\.unityweb\.wasm)?(\.br|\.gz)?$")
BUILD = re.compile(r"^([0-9a-f]{8,64})\.")
DECLARED = re.compile(rb"\b(DATA|CODE)_FILE_MD5[\"']?\s*[:=]\s*[\"']([0-9a-f]{8,64})[\"']")
WEB_DATA = (b"UnityWebData1.0\0", b"TuanjieWebData1.0\0")
MAX_DATA = 1024 ** 3
REPORT = "prepared.json"
JOBS = max(1, min(8, (os.cpu_count() or 2) // 2))


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def identity(path, base=None):
    name = Path(os.path.relpath(path, base)).as_posix() if base else str(path)
    return dict(path=name, bytes=Path(path).stat().st_size, sha256=digest(path))


# -- finding the parts -----------------------------------------------------------------------------------------------


def unpacked(raw, heads):
    """``raw`` without its gzip or Brotli compression, when the content starts with one of ``heads``; else None."""
    import zlib

    import brotli

    if raw.startswith(heads):
        return raw
    if raw.startswith(b"\x1f\x8b"):
        try:
            data = zlib.decompressobj(31).decompress(raw, MAX_DATA)
        except zlib.error:
            return None
        return data if data.startswith(heads) else None
    decoder, found, size = brotli.Decompressor(), [], 0
    try:
        chunk = decoder.process(raw, output_buffer_limit=1 << 24)
        while chunk:
            if not found and not chunk.startswith(heads):
                return None
            found.append(chunk)
            size += len(chunk)
            if size > MAX_DATA:
                return None
            chunk = decoder.process(b"", output_buffer_limit=1 << 24)
    except brotli.error:
        return None
    return b"".join(found) if found and decoder.is_finished() else None


class Parts:
    """The Unity files of a game, from its packages and from its downloads, newest first."""

    def __init__(self, members, downloads, pictures):
        self.pictures, self.declared = pictures, {}
        self.data, self.code, self.bundles = [], [], []
        for member in members:
            if member.name.endswith(".js") and member.size <= 64 * 1024 * 1024:
                for kind, value in DECLARED.findall(member.read()):
                    self.declared.setdefault(kind.decode(), value.decode())
        for origin, member in [("package", member) for member in members] + [("remote", member) for member in downloads]:
            if member.size < 64:
                continue
            if DATA.search(member.name):
                self.data.append((origin, member))
            elif CODE.search(member.name):
                self.code.append((origin, member))
            elif member.read(8) == b"UnityFS\0":
                self.bundles.append((origin, member))

    def player_data(self):
        """(origin, member, bytes) of the Player data the package asks for; else the packaged, else the newest one."""
        rows = sorted(self.data, key=lambda row: (build_of(row[1].name) != self.declared.get("DATA"), row[0] != "package"))
        for origin, member in rows:
            if (data := unpacked(member.read(), WEB_DATA)) is not None:
                return origin, member, data
        return None

    def modules(self):
        """[(build, [member])] of the WebAssembly builds, the one the package asks for first. A build may be split."""
        builds = {}
        for _, member in self.code:
            builds.setdefault(build_of(member.name), []).append(member)
        return sorted(builds.items(), key=lambda row: row[0] != self.declared.get("CODE"))


def build_of(name):
    match = BUILD.match(name.rsplit("/", 1)[-1])
    return match[1] if match else None


def find_parts(source, remote):
    from grea.features.analyze import unity_remote
    from grea.features.analyze.package_reader import Package
    from grea.features.analyze.remote import RemoteFiles

    downloads = RemoteFiles(remote)
    if downloads.problems:
        fail("REMOTE_UNREADABLE", downloads.problems[0]["path"], downloads.problems[0]["reason"])
    package = Package(source).__enter__()
    if package.encrypted:
        package.__exit__(None, None, None)
        fail("SOURCE_ENCRYPTED", package.encrypted[0], "先解密这些微信包：" + "、".join(package.encrypted[:8]))
    found, pictures, _, _ = unity_remote.members(downloads) if remote else ([], {}, 0, 0)
    code = [member for root in downloads.mirrors for member in unity_remote_code(root)]
    members = [member for member in package.members if not member.path.lower().endswith(".wxapkg")]
    return package, Parts(members, [*found, *code], pictures)


def unity_remote_code(root):
    from grea.features.analyze.package_reader import _directory_members

    return [member for member in _directory_members(root, []) if CODE.search(member.name)]


# -- preparing -------------------------------------------------------------------------------------------------------


def portable(name, taken):
    """A file name for a bundle, unique in its folder and valid on every system."""
    name = re.sub(r"[^0-9A-Za-z._-]+", "_", name.rsplit("/", 1)[-1]).strip("._-")[-100:] or "bundle"
    number, unique = 1, name
    while unique.casefold() in taken:
        number, unique = number + 1, f"{number}-{name}"
    taken.add(unique.casefold())
    return unique


def copy(member, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with member.open() as stream, target.open("xb") as out:
        shutil.copyfileobj(stream, out, 1024 * 1024)
    return target


def run_worker(job, work, python):
    from grea.recovery.unity import unity_source_preparation as worker

    if python is None:  # this environment has UnityPy
        python = sys.executable
    write_json(work / "job.json", job)
    with (work / "worker.log").open("wb") as log:
        code = subprocess.run([str(python), "-I", "-B", "-X", "utf8", str(Path(worker.__file__).resolve()),
                               str(work / "job.json"), str(work / "result.json")], stdout=log, stderr=subprocess.STDOUT).returncode
    if code:
        fail("UNITY_PREPARE_FAILED", str(work / "worker.log"), "整理来源的进程没有完成，原因见这个日志。")
    return load(read(work / "result.json", max_bytes=512 * 1024 * 1024), max_nodes=64_000_000)


def field_sources(parts, data, out, containers):
    """Write the manifest of where script fields are read from. Returns its path and what the report says about it."""
    from grea.recovery.code.wasm import metadata_registration as metadata
    from grea.recovery.unity import unity_stripped_layouts

    folder = out / "fields"
    folder.mkdir()
    table = folder / "package-layouts.json"
    shutil.copyfile(Path(unity_stripped_layouts.__file__).with_name("package-layouts.json"), table)
    spec = dict(schemaVersion=1, files=[identity(path, folder) for path in containers[1:] if path.suffix != ".data"],
                packageLayouts=dict(path=table.name, sha256=digest(table)))
    # URP comes with the Editor; the import adds it, so its classes are not declared a second time.
    assemblies = next((json.loads(blob).get("names", ()) for name, blob in data if name.endswith("ScriptingAssemblies.json")), ())
    if pipeline := sorted(name.removesuffix(".dll") for name in assemblies if name.startswith("Unity.RenderPipelines.")):
        spec["installedAssemblies"] = pipeline
    found = dict(status="none", metadataVersion=None, reason=None)
    raw = next((blob for name, blob in data if name.endswith("global-metadata.dat")), None)
    if raw is None:
        found["reason"] = "主数据里没有 IL2CPP 元数据。"
    elif (number := metadata.version(raw)) is None:
        found.update(status="altered", reason="元数据不是标准格式，被游戏改写或加密，没有绕过。")
    elif number not in (29, 31):
        found.update(status="unsupported", metadataVersion=number, reason=f"元数据版本 {number} 暂不支持。")
    else:
        found.update(status="mismatch", metadataVersion=number,
                     reason="没有和主数据同一次构建的 WASM，推不出脚本字段。")
        for build, members in parts.modules():
            modules = [data for member in members if (data := unpacked(member.read(), (b"\0asm",)))]
            try:
                address = metadata.registration(modules, metadata.type_count(raw)) if modules else None
            except ValueError:
                address = None
            if address is None:
                continue
            (folder / "global-metadata.dat").write_bytes(raw)
            segments = []
            for index, module in enumerate(modules):
                path = folder / f"module-{index}.wasm"
                path.write_bytes(module)
                segments.append(dict(path=path.name, sha256=digest(path)))
            spec["il2cppLayouts"] = dict(
                resourceSha256=[digest(path) for path in containers], segments=segments, metadataRegistrationAddress=address,
                metadata=dict(path="global-metadata.dat", sha256=digest(folder / "global-metadata.dat")))
            found.update(status="ok", reason=None, build=build)
            break
    write_json(folder / "fields.json", spec)
    return folder / "fields.json", found


def prepare(source, remote, output, python=None, jobs=JOBS):
    """Write ``webgl.data``, ``bundles/``, ``fields/`` and the report of a Unity mini game to a new directory."""
    from grea.recovery.unity.unity_source_preparation import web_files

    source = Path(source).expanduser().resolve()
    remote = [Path(path).expanduser().resolve() for path in remote]
    package, parts = find_parts(source, remote)
    try:
        chosen = parts.player_data()
        if chosen is None and not parts.bundles:
            fail("UNITY_DATA_MISSING", str(source), "包里和下载里都没有 Unity 主数据或资源包。主数据通常叫 *.data.unityweb.bin，"
                 "不在包里时用 --remote 给出下载缓存。")
        out = new_output(output, [source, *remote])
        inputs, taken, containers = out / "inputs", {"webgl.data"}, []
        (out / "bundles").mkdir()
        if chosen:
            inputs.mkdir()
            (inputs / "webgl.data").write_bytes(chosen[2])
            containers.append(dict(path=str(inputs / "webgl.data"), output=str(out / "webgl.data"), name=chosen[1].name, origin=chosen[0]))
        seen, duplicates = {}, 0
        for origin, member in [row for row in parts.bundles if row[0] == "remote"] + [row for row in parts.bundles if row[0] == "package"]:
            name = portable(member.name, taken)
            path = copy(member, inputs / "bundles" / name)
            if (found := digest(path)) in seen:
                duplicates += 1
                path.unlink()
                continue
            seen[found] = name
            containers.append(dict(path=str(path), output=str(out / "bundles" / name), name=member.name, origin=origin))
        pictures = {}
        for name, member in parts.pictures.items():
            pictures[name] = str(copy(member, inputs / "pictures" / f"{len(pictures):06d}"))
        result = run_worker(dict(containers=containers, pictures=pictures, jobs=jobs), inputs, python)
        rows = result["containers"]
        if chosen and rows[0]["status"] != "prepared":
            fail("UNITY_DATA_UNREADABLE", chosen[1].location, "主数据读不出：" + str(rows[0]["reason"]))
        ready = [Path(row["output"]) for row in rows if row["status"] == "prepared"]
        if not ready:
            fail("UNITY_DATA_UNREADABLE", str(source), "资源包都读不出：" + str(rows[0]["reason"]))
        manifest, fields = field_sources(parts, web_files((out / "webgl.data").read_bytes()) if chosen else [], out, ready)
    finally:
        package.__exit__(None, None, None)
    shutil.rmtree(inputs)
    textures = [missing for row in rows for missing in row.get("missing", ())]
    unread = {}
    for row in rows:
        for kind, count in row.get("unread", {}).items():
            unread[kind] = unread.get(kind, 0) + count
    total = {key: sum(row.get(key, 0) for row in rows) for key in ("texturesRestored", "unreadTextures", "spritesBound", "spritesWithoutAtlas")}
    version = str(result["unityVersion"] or "")
    report = dict(
        schemaVersion=1, unityVersion=version, edition="tuanjie" if re.search(r"t\d+$", version) else "unity",
        playerData=dict(name=chosen[1].name, origin=chosen[0], declaredBuild=build_of(chosen[1].name) == parts.declared.get("DATA")) if chosen else None,
        source=identity(ready[0], out), bundles=[dict(identity(Path(row["output"]), out), name=row["name"], names=row["names"], needs=row["needs"])
                                                 for row in rows if row["status"] == "prepared" and Path(row["output"]) != ready[0]],
        fields=dict(identity(manifest, out), **fields), duplicates=duplicates,
        superseded=[dict(name=row["name"], reason=row["reason"]) for row in rows if row["status"] == "superseded"],
        unreadable=[dict(name=row["name"], reason=row["reason"]) for row in rows if row["status"] == "unreadable"],
        absentFiles=result["absent"], missingTextures=textures, unreadObjects=unread, **total)
    write_json(out / REPORT, report)
    return out / REPORT, report


def run_prepare(args):
    from grea.providers import unitypy_python

    path, report = prepare(args.source, args.remote or [], args.output, unitypy_python(), args.jobs or JOBS)
    # What was not given is listed, and only what was given and could not be read makes the result partial.
    return dict(status="partial" if report["unreadable"] else "ok", report=str(path), reportSha256=digest(path), unityVersion=report["unityVersion"],
                edition=report["edition"], bundles=len(report["bundles"]), duplicates=report["duplicates"],
                superseded=len(report["superseded"]), unreadable=len(report["unreadable"]), absentFiles=len(report["absentFiles"]),
                texturesRestored=report["texturesRestored"], missingTextures=len(report["missingTextures"]),
                spritesBound=report["spritesBound"], unreadObjects=sum(report["unreadObjects"].values()),
                fields={key: report["fields"][key] for key in ("status", "metadataVersion", "reason")})


# -- converting ------------------------------------------------------------------------------------------------------


def load_prepared(folder):
    folder = Path(folder).expanduser().resolve()
    if not (folder / REPORT).is_file():
        fail("UNITY_PREPARED_MISSING", str(folder), "这个目录不是 grea source prepare-unity-minigame 的输出。")
    report = load(read(folder / REPORT, max_bytes=512 * 1024 * 1024), max_nodes=64_000_000)
    for row in (report["source"], report["fields"], *report["bundles"]):
        path = folder / row["path"]
        if not path.is_file() or digest(path) != row["sha256"]:
            fail("UNITY_PREPARED_CHANGED", str(path), "整理好的文件被改动。请重新整理来源。")
    return folder, report


def partition(report, max_files, max_bytes):
    """Split the bundles so that each batch holds what its bundles refer to, as far as the limits allow."""
    rows = report["bundles"]
    owner = {name.lower(): index for index, row in enumerate(rows) for name in row["names"]}
    needs = [{owner[name.lower()] for name in row["needs"] if name.lower() in owner} for row in rows]

    def closure(index):
        pending, found = [index], set()
        while pending:
            item = pending.pop()
            if item not in found:
                found.add(item)
                pending.extend(needs[item])
        return found

    def fits(items):
        return len(items) <= max_files and sum(rows[item]["bytes"] for item in items) <= max_bytes

    if fits(range(len(rows))):
        return [rows] if rows else []
    batches, current, done = [], set(), set()
    for index in range(len(rows)):
        if index in done:
            continue
        wanted = closure(index)
        if not fits(wanted):
            wanted = {index}  # the references to other batches are repaired when the batches are merged
        if current and not fits(current | wanted):
            batches.append(current)
            current = set()
        current |= wanted
        done |= wanted
    batches.append(current)
    return [[rows[index] for index in sorted(batch)] for batch in batches]


def convert_batch(folder, report, rows, out, budget):
    """Convert one batch. Bundles the converter cannot read are left out, and the rest is converted without them."""
    left_out = []
    for attempt in range(1, 4):
        result = run_converter(folder, report, rows, out / f"attempt-{attempt}", budget)
        failed = failed_bundles(out / f"attempt-{attempt}/out") if "reason" in result else {}
        failed = [dict(name=row["name"], reason=failed[Path(row["path"]).name]) for row in rows if Path(row["path"]).name in failed]
        if not failed:
            break
        left_out += failed
        names = {row["name"] for row in failed}
        rows = [row for row in rows if row["name"] not in names]
    return dict(result, bundles=len(rows), leftOut=left_out)


def failed_bundles(out):
    path = out / "BatchInspection/batch.json"
    if not path.is_file():
        return {}
    rows = load(read(path, max_bytes=512 * 1024 * 1024), max_nodes=64_000_000)["files"]
    return {Path(row["path"]).name: str((row["receipt"].get("error") or {}).get("message") or row["receipt"].get("status"))[:300]
            for row in rows if row["receipt"].get("status") not in ("partial", "inspected")}


def run_converter(folder, report, rows, out, budget):
    """Run the converter once. Returns the receipt of the conversion, or the reason why there is none."""
    from grea import __file__ as package_file

    out.mkdir(parents=True)
    argv = ["source", "convert", "--source", str(folder / report["source"]["path"]), "--source-family", "unity", "--target", "unity6",
            "--unity-schema-manifest", str(folder / report["fields"]["path"]), "--unity-editable-shaders",
            # Player data holds every mesh beside the components; with the usual limits the meshes leave nothing for those.
            "--unity-object-value-limit", "1000000", "--unity-container-value-limit", "16000000",
            "--provider-budget-seconds", str(budget), "--output", str(out / "out")]
    if rows:
        manifest = out / "bundles.json"
        write_json(manifest, dict(schemaVersion=1, files=[
            dict(path=os.path.relpath(folder / row["path"], out), bytes=row["bytes"], sha256=row["sha256"]) for row in rows]))
        argv += ["--unity-export-scope", "all", "--unity-dependency-manifest", str(manifest)]
    env = dict(os.environ, PYTHONPATH=str(Path(package_file).parent.parent), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    with (out / "receipt.json").open("wb") as stream, (out / "stderr.log").open("wb") as errors:
        subprocess.run([sys.executable, "-m", "grea.cli", *argv], env=env, stdout=stream, stderr=errors)
    receipt = out / "out/conversion-result.json"
    if receipt.is_file() and load(read(receipt, max_bytes=512 * 1024 * 1024), max_nodes=64_000_000).get("completed") is True:
        return dict(project=str(out / "out/UnityProject"), receipt=str(receipt))
    try:
        message = json.loads((out / "receipt.json").read_bytes()).get("diagnostics") or ""
        message = json.loads(message).get("message", message) if message.startswith("{") else message
    except ValueError:
        message = ""
    return dict(reason=message[:1000] or _provider_error(out / "out/ProviderExport/export.json")
                or "转换没有完成，原因见 " + str(out / "receipt.json"))


def _provider_error(journal):
    """The words of the exporter itself, when it was the part that stopped."""
    try:
        message = (json.loads(journal.read_bytes()).get("error") or {}).get("message")
    except (OSError, ValueError):
        return None
    return f"导出工具没有完成：{message}（{journal}）" if message else None


def merge_batches(folder, done, out):
    from grea.development.conversion_merge import merge
    from grea.features.project.recovery import conversion_merge_hooks

    request = out / "merge.json"
    write_json(request, dict(schemaVersion=1, project=done[0]["project"], batches=[dict(project=row["project"]) for row in done[1:]],
                             bundles=[str(folder / "bundles")], generatedScripts=True))
    result = merge(request, digest(request), out / "merged", *conversion_merge_hooks())
    return result["project"], result


def convert(prepared, output, max_files=2000, max_bytes=1024 ** 3, budget=1500):
    folder, report = load_prepared(prepared)
    out = new_output(output, [folder])
    # The converter counts the Player data among its files.
    batches = partition(report, max_files - 1, max_bytes - report["source"]["bytes"]) or [[]]
    results = []
    for number, rows in enumerate(batches, 1):
        results.append(convert_batch(folder, report, rows, out / f"batch-{number:02d}", budget))
    done = [row for row in results if "project" in row]
    if not done:
        fail("UNITY_CONVERSION_FAILED", str(out), results[0]["reason"])
    merged = None
    project = done[0]["project"]
    if len(done) > 1:
        project, merged = merge_batches(folder, done, out)
    summary = summarize(done, report)
    summary.update(schemaVersion=1, project=project, batches=[{key: row.get(key) for key in ("bundles", "project", "receipt", "reason", "leftOut")} for row in results],
                   merge=merged and {key: merged[key] for key in ("status", "counts", "report")})
    write_json(out / "conversion.json", summary)
    return out / "conversion.json", summary


def summarize(done, prepared):
    """What was recovered, counted over the batches; files that several batches share are counted once per batch."""
    from grea.recovery.unity.unity_events import NO_SCRIPT
    from grea.recovery.unity.unity_source_preparation import BUILT_IN

    counts, gaps, shaders, unread = {}, {}, {}, {}
    scripts = dict(withFields=0, packageBindings=0)
    components = dict(read=0, unread=0)
    for row in done:
        data = load(read(Path(row["receipt"]), max_bytes=512 * 1024 * 1024), max_nodes=64_000_000)
        for suffix, count in ((data.get("resourceHandoff") or {}).get("nativeCounts") or {}).items():
            counts[suffix] = counts.get(suffix, 0) + count
        fields = data.get("fieldScripts") or {}
        scripts["withFields"] += len(fields.get("generatedScripts") or ()) + sum(
            project.get("schemaClassesApplied", 0) for project in data.get("projects", ()))
        scripts["packageBindings"] += fields.get("packageScriptBindings") or 0
        for gap in fields.get("gaps") or ():
            gaps[gap["assembly"] + ":" + gap["type"]] = gap["reason"]
        coverage = ((data.get("codeModel") or {}).get("unityEventCalls") or {}).get("coverage") or {}
        components["read"] += coverage.get("inspectedComponents", 0)
        for group in ((data.get("codeModel") or {}).get("unityEventCalls") or {}).get("uninspected", ()):
            if not BUILT_IN.match(str(group["file"])):  # the Editor's own resources come with every build
                unread[group["reason"]] = unread.get(group["reason"], 0) + group["count"]
        path = Path(row["project"]) / "Analysis/unity-shader-export.json"
        if path.is_file():
            for failure in load(read(path, max_bytes=128 * 1024 * 1024), max_nodes=16_000_000).get("failed", ()):
                if "asset" in failure:
                    shaders[failure["asset"]] = failure["reason"]
    # The game was published with these components empty: nothing was lost.
    components["withoutScript"] = unread.pop(NO_SCRIPT, 0)
    components.update(unread=sum(unread.values()), reasons=[dict(reason=reason, count=count) for reason, count in
                                                            sorted(unread.items(), key=lambda row: -row[1])])
    return dict(assets=dict(sorted(counts.items())), scripts=scripts, components=components,
                scriptGaps=[dict(script=name, reason=reason) for name, reason in sorted(gaps.items())],
                shaderGaps=[dict(asset=name, reason=reason) for name, reason in sorted(shaders.items())],
                fields={key: prepared["fields"][key] for key in ("status", "metadataVersion", "reason")})


def run_convert(args):
    path, summary = convert(args.prepared, args.output, args.max_files, args.max_bytes, args.budget_seconds)
    failed = [row for row in summary["batches"] if row.get("reason")]
    partial = failed or summary["components"]["unread"] or any(row.get("leftOut") for row in summary["batches"])
    return dict(status="partial" if partial else "ok", report=str(path), reportSha256=digest(path), project=summary["project"],
                batches=len(summary["batches"]), failedBatches=len(failed), assets=summary["assets"], scripts=summary["scripts"],
                components=summary["components"], scriptGaps=len(summary["scriptGaps"]), shaderGaps=len(summary["shaderGaps"]))


# -- commands --------------------------------------------------------------------------------------------------------


def commands():
    from grea.contracts.command import Command, command_help, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Plain wxapkg, unpacked directory, or a folder with the main package and its subpackages")
    parser.add_argument("--remote", action="append", metavar="PATH",
                        help="Downloaded resources: a WeChat __GAME_FILE_CACHE or gamecaches folder, a JSON index of url and path, "
                             "or a CDN mirror folder; repeatable")
    parser.add_argument("--output", required=True, help="New directory for the prepared files and prepared.json")
    parser.add_argument("--jobs", type=int, help="Containers read at the same time; default: half of the processors, at most 8")
    command_help(parser, conditions=("Reads Unity 2021.2 to 6000.x and Tuanjie 2022.3 WebGL builds. Encrypted or rewritten metadata is "
                                     "reported, never undone.",),
                 effects=("Writes copies to the output directory. The packages and downloads are not changed, and nothing is downloaded.",),
                 next_steps=("Convert the directory with grea source convert-unity-minigame. grea workflow to-project runs both.",))
    yield Command("source", "prepare-unity-minigame", (), parser, dict(command="source", action="prepare-unity-minigame"),
                  "Turn a Unity or Tuanjie mini game into plain Unity files: find its data, drop old bundles, put textures and atlases back.",
                  structured(lambda args: development_result(args, operation=run_prepare)))

    parser = argparse.ArgumentParser()
    parser.add_argument("--prepared", required=True, help="Output directory of grea source prepare-unity-minigame")
    parser.add_argument("--output", required=True, help="New directory for the batches and the converted project")
    parser.add_argument("--max-files", type=int, default=2000, help="Containers in one batch, at most 2000")
    parser.add_argument("--max-bytes", type=int, default=1024 ** 3, help="Bytes of the containers in one batch, at most 1 GiB")
    parser.add_argument("--budget-seconds", type=int, default=1500, help="Time for the asset exporter in one batch, 30..1500")
    command_help(parser, conditions=("Needs the managed UnityPy and AssetRipper; they are installed on first use.",),
                 effects=("Writes the output directory. Unity is not started.",),
                 next_steps=("Open the project with grea project import-unity-minigame, which also checks it.",))
    yield Command("source", "convert-unity-minigame", (), parser, dict(command="source", action="convert-unity-minigame"),
                  "Convert a prepared Unity or Tuanjie mini game into one Unity project.",
                  structured(lambda args: development_result(args, operation=run_convert)))
