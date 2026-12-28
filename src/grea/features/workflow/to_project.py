"""Original package -> Unity project that opens: identify, assemble or prepare, convert, import, health check, report.

A Creator package is converted directly; the assemble step runs only for a game in parts, with several packages or
downloaded resources. A Unity or Tuanjie mini game follows the steps of ``unity_minigame``, a LayaAir game those of
``laya_game``.

The flow fills in what a user otherwise computes by hand (source profile, manifest digest, time window, Editor path)
and continues a failed import without repeating the conversion. It writes only below its own output directory.
"""

import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from grea import __version__
from grea.contracts.flow import EXIT, REPORT
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, sha
from grea.recovery.editor import native_outcome
# The import's verdict is shared with `project native-import`; these names remain importable from here.
from grea.recovery.editor.native_outcome import APPEARANCE, blockers, removed_draft, source_gap  # noqa: F401
from grea.recovery.sources.containers import fingerprint

from ..analyze.remote import RemoteFiles
from ..source.conversion_outcome import package_reason

from . import laya_game, unity_minigame
from .background import launch
from .editors import EDITOR_VERSION, Missing, declared_editor, find_editor, log_failure, missing_editor
from .flow_runner import Flow, Outcome, Step, announce, blocked_result, issue, receipt_failure
from .source_identity import Stop, digest, identify, package_folder

NAME = "to-project"
STEPS = ("assemble", "convert", "import", "check")
NOT_VERIFIED = ["画面是否与原版一致", "玩法与业务逻辑", "目标平台的构建和运行"]
# native-import accepts an outer window of at most one hour; the Editor gets all of it but the time to close.
WINDOW, CLOSING = timedelta(minutes=60), timedelta(minutes=2)
DOCUMENT_BYTES, DOCUMENT_NODES = 1024 * 1024 * 1024, 50_000_000
# Measured on one 0.8 GB package: 9 GB for the conversion and 38 GB for the imported project with its Library.
SPACE = 60
# A LayaAir game: 3.6 GB of downloads gave 20 GB for both copies of the project, and its Library as much again.
SPACES = {"laya": 12}


# -- steps -------------------------------------------------------------------------------------------------------


def remote_state(paths):
    """What the downloads look like now: names, sizes and times. Their content is read once, by the step itself."""
    return sha(encoded(remote_files(paths)))


def remote_files(paths):
    rows = []
    for root in map(Path, paths):
        for path in sorted(root.rglob("*")) if root.is_dir() else [root]:
            if path.is_file():
                state = path.stat()
                rows.append([str(path), state.st_size, state.st_mtime_ns])
    return rows


def assemble_command(flow, directory):
    remote = [part for path in flow.request["remote"] for part in ("--remote", path)]
    return ["source", "assemble-package", "--source", flow.request["source"], "--output", directory / "output", *remote]


def assemble_judge(receipt, flow, directory):
    data = (receipt.get("result") or {}).get("data") or {}
    report = directory / "output/assembly.json"
    if receipt.get("exit_code") not in (0, 1) or not report.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "ASSEMBLY_FAILED"))
    follow_ups = []
    if missing := data.get("missingBundles"):
        follow_ups.append(issue("REMOTE_BUNDLES_MISSING", "这些资源包在服务器上，给出的下载里没有，工程里也不会有它们的内容。",
                                count=len(missing), details=dict(bundles=missing[:50])))
    if other := data.get("conflicts"):
        follow_ups.append(issue("PACKAGE_FILES_DIFFER", "这些文件在多个包里内容不同，用的是排在前面的包里的。",
                                count=len(other), details=dict(files=other[:20])))
    if skipped := data.get("skipped"):
        follow_ups.append(issue("PACKAGE_FILES_SKIPPED", "这些文件的路径不安全或读不出，没有放进来源。", count=len(skipped),
                                details=dict(files=skipped[:20])))
    facts = {"资源包（下载）": len(data.get("remoteBundles", [])), "文件": data.get("files", 0)}
    return Outcome("ok", facts=facts, follow_ups=follow_ups,
                   outputs=dict(source=str(data["output"]), report=str(report), reportSha256=fingerprint(report)))


def convert_command(flow, directory):
    source, origin = flow.source, flow.outputs("assemble")["source"] if flow.request.get("assemble") else flow.request["source"]
    argv = ["source", "convert", "--source", origin, "--target", "unity6", "--output", directory / "output"]
    return argv + (["--source-profile", source["sourceProfile"]] if source["sourceProfile"] else [])


def source_unchanged(flow):
    try:
        if digest(flow.request["source"]) == flow.source["sha256"]:
            return None
    except (OSError, ValueError):
        pass
    return issue("SOURCE_CHANGED", "来源在本次流程开始后被改动或移走。恢复原来的来源，或用新的输出目录重新开始。")


def convert_judge(receipt, flow, directory):
    output = directory / "output"
    result = receipt.get("result") or {}
    # `source convert` exits 0 for a complete project and 1 for kept files without one; both are judged here.
    if receipt.get("exit_code") not in (0, 1) or result.get("completed") is not True:
        return Outcome("error", failure=receipt_failure(receipt, "CONVERSION_FAILED"))
    structured = load(read(output / "Structured/recovery.json"))
    project = next((row for row in result.get("projects", []) if row.get("path") == "UnityProject"), None)
    # The same judgement as the convert command's `product.complete`, read from the files the step kept.
    reason = package_reason(True, structured, [project] if project else [])
    if reason and reason["code"] != "NOTHING_RECOVERED":
        # The files are kept, but no Prefab or scene was recovered.
        return Outcome("error", failure=reason)
    root = output / "UnityProject"
    if fingerprint(root / "manifest.json") != project["manifestSha256"]:
        return Outcome("error", failure=issue("CANDIDATE_CHANGED", "转换结果在写出后被改动。"))
    counts = structured.get("normalized", {})
    facts = {"节点": counts.get("nodes", 0), "组件": counts.get("components", 0), "图片帧": counts.get("spriteFrames", 0)}
    follow_ups = []
    # The import of a large project does not itemise these again, so they are counted from the conversion itself.
    gaps = Counter(str(row.get("code")) for row in load(read(root / "manifest.json", max_bytes=DOCUMENT_BYTES),
                                                        max_nodes=DOCUMENT_NODES).get("diagnostics", []))
    if gaps:
        follow_ups.append(issue("SOURCE_GAPS", "来源里缺少、暂不支持或需要人工接入的内容。工程可以打开，但这些对象不完整。",
                                count=sum(gaps.values()), details=dict(gaps.most_common(12))))
    if project.get("codeModules"):
        follow_ups.append(issue("CODE_DRAFTS", "源代码已转成草稿，业务逻辑需要在开发阶段接入。", count=project["codeModules"]))
    if project.get("unresolvedSources"):
        follow_ups.append(issue("CODE_UNRESOLVED", "这些源代码没有解析出来，原文已保留。", count=project["unresolvedSources"]))
    # An importable project without a single recovered resource must not read as a success.
    return Outcome("partial" if reason else "ok", facts=facts, follow_ups=follow_ups, outputs=dict(
        project=str(root), manifest=str(root / "manifest.json"), manifestSha256=project["manifestSha256"]),
        failure=reason)


def import_command(flow, directory):
    end = datetime.now(timezone.utc) + WINDOW
    outputs = flow.outputs("convert")
    return ["project", "native-import", "--candidate", outputs["project"], "--output", directory / "output",
            "--editor-path", flow.setting("editor"), "--expected-manifest", outputs["manifestSha256"],
            "--budget-seconds", int((WINDOW - CLOSING).total_seconds()), "--deadline-utc", stamp(end - CLOSING),
            "--window-end-utc", stamp(end), "--execute"]


def stamp(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def import_judge(receipt, flow, directory):
    output = directory / "output"
    path = output / "execution-result.json"
    if not path.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "IMPORT_NOT_STARTED"))
    result = load(read(path))
    log = output / str(result.get("redactedLog") or "import.redacted.log")
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    progress = result.get("nativeProgress", {}).get("status")
    if result.get("processExitCode") != 0 or progress not in ("completed", "completed_partial"):
        if result.get("stopReason") == "outer_timebox":
            return Outcome("error", failure=issue("IMPORT_TIMEOUT", "导入超过 60 分钟上限，已停止。"))
        if known := log_failure(text):
            return Outcome("error", retry=known["code"] == "PACKAGE_DOWNLOAD", failure=known)
        return Outcome("error", failure=issue(str(result.get("reason") or "IMPORT_FAILED"),
                                              str(result.get("error") or "Unity 导入没有完成，请看 " + log.name + "。")))
    verification = output / "Verification"
    if not (verification / "verification.json").is_file():
        return Outcome("error", failure=issue(str(result.get("reason") or "VERIFICATION_FAILED"),
                                              str(result.get("error") or "导入完成，但核对没有执行。")))
    # The same judgement as the import command's `product.complete`. Large projects verify every Prefab on its own.
    found = native_outcome.judge(output, dict(result, redactedLog=log.name))
    outputs = dict(project=str(output / "UnityProject"), result=str(path), resultSha256=fingerprint(path))
    if not found["complete"]:
        failed = found["failures"] or [issue(str(result.get("reason") or "IMPORT_INCOMPLETE"), "Unity 导入没有完成。")]
        # One follow-up per cause: what it means for the project and what to do, so the total never stands alone.
        causes = [issue("CHECK_" + row["code"], row["message"] + "处理：" + row["action"], count=row["count"],
                        details=row["types"] or row["codes"]) for row in failed if "action" in row]
        return Outcome("partial", outputs=outputs, follow_ups=causes + found["followUps"], failure=issue(
            "IMPORT_VERIFICATION", "工程已生成，但有对象没通过核对：" + "；".join(row.get("title") or row["message"] for row in failed)
            + "。每类的影响和处理方法见后续工作。",
            count=sum(row.get("count", 1) for row in failed), details={row["code"]: row.get("count", 1) for row in failed}))
    return Outcome("ok", outputs=outputs, follow_ups=found["followUps"])


def check_command(flow, directory):
    return ["asset", "check-conversion", "--project", flow.outputs("import")["project"], "--output", directory / "output"]


# Checks that need the source's Unity version or AssetBundles, which a Cocos or LayaAir source does not have.
UNITY_SOURCE_CHECKS = ("fieldDefaults", "trimmedSprites")


def check_judge(receipt, flow, directory):
    data = (receipt.get("result") or {}).get("data") or {}
    # Exit 3 is a check that had nothing to read: neither a pass nor a defect.
    if receipt.get("exit_code") not in (0, 1, 3) or "checks" not in data:
        return Outcome("error", failure=receipt_failure(receipt, "HEALTH_CHECK_FAILED"))
    unchecked = {name: data["checks"][name].get("reason") for name in data.get("notChecked", ())}
    outputs = dict(project=flow.outputs("import")["project"], report=str(data["report"]))
    if data.get("status") == "not_checked":
        return Outcome("partial", outputs=outputs, failure=issue(
            "HEALTH_NOT_CHECKED", "体检没有读到可查的内容，工程没有经过检查，原因见体检报告。", count=len(unchecked),
            details=unchecked))
    follow_ups = [issue("HEALTH_" + name.upper(), "体检发现问题，处理方法见体检报告。",
                        count=data["checks"][name].get("files"), details=data["checks"][name].get("handledBy"))
                  for name in data["found"]]
    # Content the project does not have leaves no work; inputs the source cannot give are not asked for.
    omitted = UNITY_SOURCE_CHECKS if flow.source.get("engine") in ("cocos", "laya") else ()
    unchecked = {name: reason for name, reason in unchecked.items()
                 if data["checks"][name].get("cause") != "no-content" and name not in omitted}
    if unchecked:
        follow_ups.append(issue("HEALTH_NOT_CHECKED", "这几项体检缺少需要的输入，没有检查：" + "、".join(unchecked)
                                + "。原因见体检报告。没检查不等于没有问题。",
                                count=len(unchecked), details=unchecked))
    # The last step repeats the project path: the product is complete only after every step.
    return Outcome("ok", outputs=outputs, follow_ups=follow_ups)


ROUTES = {"unity": unity_minigame, "laya": laya_game}


def step_ids(request, engine=None):
    if engine in ROUTES:
        return ROUTES[engine].STEPS
    return STEPS if request.get("assemble") else STEPS[1:]


def steps(document=None):
    if document and (route := ROUTES.get(document["source"].get("engine"))):
        return route.steps(source_unchanged, remote_state, check_judge)
    assembled = bool(document and document["request"].get("assemble"))
    first = [Step("assemble", assemble_command, assemble_judge,
                  inputs=lambda flow: dict(sourceSha256=flow.source["sha256"], remote=remote_state(flow.request["remote"])),
                  verify=lambda outputs: {outputs["report"]: outputs["reportSha256"]}, recheck=source_unchanged)]
    return (first if assembled else []) + [
        Step("convert", convert_command, convert_judge,
             inputs=lambda flow: dict(sourceSha256=flow.source["sha256"], sourceProfile=flow.source["sourceProfile"],
                                      **(dict(assemblySha256=flow.outputs("assemble")["reportSha256"]) if assembled else {})),
             verify=lambda outputs: {outputs["manifest"]: outputs["manifestSha256"]}, recheck=source_unchanged),
        Step("import", import_command, import_judge, attempts=3,
             inputs=lambda flow: dict(manifestSha256=flow.outputs("convert")["manifestSha256"], editor=flow.setting("editor")),
             verify=lambda outputs: {outputs["result"]: outputs["resultSha256"]}),
        Step("check", check_command, check_judge,
             inputs=lambda flow: dict(importSha256=flow.outputs("import")["resultSha256"])),
    ]


# -- commands ----------------------------------------------------------------------------------------------------


def blocked(reason, **options):
    return blocked_result(NAME, NOT_VERIFIED, reason, **options)


def choose_editor(editor_path, stop_after, inferred):
    editor, basis = (declared_editor(editor_path), "declared") if editor_path else (find_editor(), "installed")
    if editor:
        inferred.append(dict(name="editor", value=editor, basis=basis))
    elif stop_after not in ("prepare", "convert"):
        raise Missing(missing_editor(), inferred)
    return editor


NAMES = {"unity": ("Unity 小游戏 ", "（版本由 prepare 步骤读出）"), "laya": ("LayaAir ", "2.x（小版本未知）")}


def prepare_route(found, source, editor_path, stop_after, remote):
    name, unknown = NAMES[found["engine"]]
    inferred = [dict(name="来源", value=name + (found["engineVersion"] or unknown), basis=found["basis"], evidence=found["evidence"])]
    editor = choose_editor(editor_path, stop_after, inferred)
    return dict(flow=NAME, request=dict(source=str(source), editor=editor, stopAfter=stop_after, remote=[str(path) for path in remote]),
                source=found, inferred=inferred, notVerified=ROUTES[found["engine"]].NOT_VERIFIED)


def prepare(source, output, source_profile, editor_path, stop_after, remote=()):
    """Identify everything the flow needs before its first long step."""
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        fail("FLOW_OUTPUT_OVERLAP", output, "输出目录不能和来源重叠。")
    if output.exists():
        fail("FLOW_OUTPUT_EXISTS", output, "输出目录已存在。继续上次的流程用 run-resume，重新开始请换一个新目录。")
    for path in remote:
        if output == path or output.is_relative_to(path) or path.is_relative_to(output):
            fail("FLOW_OUTPUT_OVERLAP", output, "输出目录不能和下载的资源重叠。")
    if problems := RemoteFiles(remote).problems:
        raise Stop("REMOTE_UNREADABLE", "下载的资源读不出：" + problems[0]["reason"] + "。", evidence=[problems[0]["path"]])
    found = identify(source, source_profile, bool(remote))
    if found["engine"] in ROUTES:
        return prepare_route(found, source, editor_path, stop_after, remote)
    inferred = [dict(name="来源", value="Cocos Creator " + (found["engineVersion"] or found["baseline"] + "（小版本未知）"),
                     basis=found["basis"], evidence=found["evidence"])]
    if found["sourceProfile"]:
        inferred.append(dict(name="sourceProfile", value=found["sourceProfile"], basis=found["basis"]))
    editor = choose_editor(editor_path, stop_after, inferred)
    request = dict(source=str(source), editor=editor, stopAfter=stop_after)
    if remote or package_folder(source):
        request.update(assemble=True, remote=[str(path) for path in remote])
    return dict(flow=NAME, request=request, source=found,
                inferred=inferred, notVerified=NOT_VERIFIED)


def planned(document, output):
    """The commands a run would execute, with the values that only an earlier step can produce named in brackets."""
    request = document["request"]
    names = step_ids(request, document["source"]["engine"])
    if route := ROUTES.get(document["source"]["engine"]):
        return shown(names, route.planned_commands(request, output, names), request["stopAfter"])
    folder = {name: output / f"steps/{number:02d}-{name}/attempt-1/output" for number, name in enumerate(names, 2)}
    origin = str(folder["assemble"] / "source") if request.get("assemble") else request["source"]
    convert = ["grea", "source", "convert", "--source", origin, "--target", "unity6", "--output", str(folder["convert"])]
    if document["source"]["sourceProfile"]:
        convert += ["--source-profile", document["source"]["sourceProfile"]]
    candidate, imported = folder["convert"] / "UnityProject", folder["import"]
    rows = {"convert": convert,
            "import": ["grea", "project", "native-import", "--candidate", str(candidate), "--output", str(imported),
                       "--editor-path", document["request"]["editor"] or "<Unity>", "--expected-manifest", "<convert 产生>",
                       "--budget-seconds", str(int((WINDOW - CLOSING).total_seconds())), "--deadline-utc", "<启动时计算>",
                       "--window-end-utc", "<启动时计算>", "--execute"],
            "check": ["grea", "asset", "check-conversion", "--project", str(imported / "UnityProject"), "--output",
                      str(folder["check"])]}
    if request.get("assemble"):
        remote = [part for path in request["remote"] for part in ("--remote", path)]
        rows["assemble"] = ["grea", "source", "assemble-package", "--source", request["source"], "--output", str(folder["assemble"]), *remote]
    return shown(names, rows, request["stopAfter"])


def shown(names, rows, last):
    names = names[:names.index(last) + 1] if last else names
    return [dict(id=name, status="planned", attempts=0, command=rows[name]) for name in names]


def run(args):
    source = Path(args.source).expanduser().resolve()
    output = Path(args.output).expanduser().absolute()
    output = output.parent.resolve() / output.name
    try:
        remote = [Path(path).expanduser().resolve() for path in args.remote or ()]
        document = prepare(source, output, args.source_profile, args.editor_path, args.stop_after, remote)
    except Stop as stop:
        command = ["grea", *stop.next] if stop.next else None
        return blocked(issue(stop.code, stop.message, details=stop.evidence or None, command=command), dry_run=args.dry_run)
    except Missing as missing:
        return blocked(missing.reason, inferred=missing.inferred, dry_run=args.dry_run)
    if args.dry_run:
        return dict(contract=REPORT, flow=NAME, status="ok", greaVersion=__version__, run=str(output), dryRun=True,
                    product=dict(complete=False, path=None), inferred=document["inferred"], steps=planned(document, output),
                    followUps=[], notVerified=document["notVerified"], next=None), EXIT["ok"]
    existing = next(folder for folder in output.parents if folder.is_dir())
    size = document["source"]["bytes"] + sum(row[1] for row in remote_files(remote))
    free, likely = shutil.disk_usage(existing).free, SPACES.get(document["source"]["engine"], SPACE) * size
    if free < likely:
        announce(f"注意：剩余空间 {free / 1e9:.0f} GB，这个来源大约需要 {likely / 1e9:.0f} GB。")
    flow = Flow.create(output, document, steps(document))
    if args.detach:
        return launch(flow, stop_after=args.stop_after), EXIT["ok"]
    return flow.run(stop_after=args.stop_after)
