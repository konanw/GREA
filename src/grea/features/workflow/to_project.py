"""Original Creator package -> Unity project that opens: identify, convert, import, health check, report.

The flow fills in what a user otherwise computes by hand (source profile, manifest digest, time window, Editor path)
and continues a failed import without repeating the conversion. It writes only below its own output directory.
"""

import os
import re
import shutil
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from grea import __version__
from grea.contracts.flow import EXIT, REPORT
from grea.host.provider_tools import installed_editor
from grea.kernel.errors import fail
from grea.kernel.io import load, read
from grea.recovery.sources.containers import fingerprint

from .background import launch
from .flow_runner import Flow, Outcome, Step, announce, issue, receipt_failure
from .source_identity import Stop, digest, identify

NAME = "to-project"
EDITOR_VERSION = "6000.6.2f1"
STEPS = ("convert", "import", "check")
NOT_VERIFIED = ["画面是否与原版一致", "玩法与业务逻辑", "目标平台的构建和运行"]
# native-import accepts an outer window of at most one hour; the Editor gets all of it but the time to close.
WINDOW, CLOSING = timedelta(minutes=60), timedelta(minutes=2)
DOCUMENT_BYTES, DOCUMENT_NODES = 1024 * 1024 * 1024, 50_000_000
# Measured on one 0.8 GB package: 9 GB for the conversion and 38 GB for the imported project with its Library.
SPACE = 60
DOWNLOAD_MARKERS = ("ENOTFOUND", "ETIMEDOUT", "ECONNRESET", "ECONNREFUSED", "EAI_AGAIN", "Could not resolve host",
                    "Failed to connect to", "Connection timed out", "unable to access 'https://", "Operation timed out",
                    "socket hang up", "early EOF", "RPC failed")
# Text measurements that need a comparison with the original picture. They do not affect whether the project opens.
# Every other unresolved finding counts as a failed check: the receipts' severity is derived from the code's name and
# marks a wrong Prefab reference as a warning too.
APPEARANCE = {"LABEL_LINE_METRICS_REQUIRE_REFERENCE", "BITMAP_QUAD_READBACK_MISMATCH", "NATIVE_TTF_LINEBOX_HEIGHT"}
DRAFT_META = re.compile(r"Assets/GreaSerializationDraft( \d+)?\.meta")


def find_editor(version=EDITOR_VERSION):
    """The installed Editor executable, or None. Unlike the provider lookup this never installs anything."""
    if sys.platform == "darwin":
        usual = Path("/Applications/Unity/Hub/Editor") / version / "Unity.app/Contents/MacOS/Unity"
    elif os.name == "nt":
        usual = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Unity/Hub/Editor" / version / "Editor/Unity.exe"
    else:
        usual = Path.home() / "Unity/Hub/Editor" / version / "Editor/Unity"
    if usual.is_file():
        return str(usual)
    import subprocess

    from grea.common import GreaError
    from grea.registry import command, tool

    try:
        return installed_editor(command(tool("unity_cli"), install=False), version)
    except (GreaError, OSError, ValueError, subprocess.SubprocessError):
        return None


# -- steps -------------------------------------------------------------------------------------------------------


def convert_command(flow, directory):
    request, source = flow.request, flow.source
    argv = ["source", "convert", "--source", request["source"], "--target", "unity6", "--output", directory / "output"]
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
    if receipt.get("exit_code") not in (0, 1) or result.get("completed") is not True:
        return Outcome("error", failure=receipt_failure(receipt, "CONVERSION_FAILED"))
    structured = load(read(output / "Structured/recovery.json"))
    project = next((row for row in result.get("projects", []) if row.get("path") == "UnityProject"), None)
    native = (project or {}).get("coverage", {}).get("nativeObjects")
    if project is None or structured.get("status") != "partial" or native != "planned_native_import":
        # The converter still reports completed=true here: the files are kept, but no Prefab or scene was recovered.
        reason = structured.get("reason") or "STRUCTURED_RECOVERY_SKIPPED"
        return Outcome("error", failure=issue(reason, "文件已保留，但没有恢复出场景和 Prefab："
                                              + str(structured.get("message") or reason)))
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
    empty = not any(counts.get(name) for name in ("nodes", "spriteFrames", "fonts", "jsonAssets"))
    return Outcome("partial" if empty else "ok", facts=facts, follow_ups=follow_ups, outputs=dict(
        project=str(root), manifest=str(root / "manifest.json"), manifestSha256=project["manifestSha256"]),
        failure=issue("NOTHING_RECOVERED", "没有恢复出任何场景、Prefab、图片、字体或数据。来源可能不完整，例如缺少分包或远程资源。")
        if empty else None)


def import_command(flow, directory):
    end = datetime.now(timezone.utc) + WINDOW
    outputs = flow.outputs("convert")
    return ["project", "native-import", "--candidate", outputs["project"], "--output", directory / "output",
            "--editor-path", flow.setting("editor"), "--expected-manifest", outputs["manifestSha256"],
            "--budget-seconds", int((WINDOW - CLOSING).total_seconds()), "--deadline-utc", stamp(end - CLOSING),
            "--window-end-utc", stamp(end), "--execute"]


def stamp(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def blockers(verification):
    """Blocking rows of the Editor verification; a large report keeps them in its compressed full copy."""
    summary = load(read(verification / "verification.json", max_bytes=DOCUMENT_BYTES), max_nodes=DOCUMENT_NODES)
    if "verifiedPrefabSet" in summary:  # Prefabs of a large project were verified one by one; its report has one list.
        return summary["diagnostics"]
    if "fullVerificationReport" not in summary:
        return summary["blockingDiagnostics"]
    import gzip

    with gzip.open(verification / summary["fullVerificationReport"]["path"], "rb") as stream:
        raw = stream.read(DOCUMENT_BYTES + 1)
    if len(raw) > DOCUMENT_BYTES:
        return [dict(code="VERIFICATION_REPORT_SIZE", message="核对报告过大，没有逐项读取。")]
    return load(raw, max_nodes=DOCUMENT_NODES)["blockingDiagnostics"]


def source_gap(row):
    """Something the source package lacks or the converter could not express; the convert step reports these."""
    return row.get("code") == "SOURCE_GAPS" or row.get("origins") == ["source"]


def removed_draft(row, project):
    """The importer lists its own scratch folder and deletes it when the Editor quits, so it always reads as changed."""
    place = str(row.get("location"))
    return row.get("code") == "NATIVE_FILE_CHANGED" and bool(DRAFT_META.fullmatch(place)) and not (project / place).exists()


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
        lines = text.splitlines()
        if result.get("stopReason") == "outer_timebox":
            return Outcome("error", failure=issue("IMPORT_TIMEOUT", "导入超过 60 分钟上限，已停止。"))
        if "resolving packages" in text and any(marker in text for marker in DOWNLOAD_MARKERS):
            detail = next(line for line in lines if any(marker in line for marker in DOWNLOAD_MARKERS))
            return Outcome("error", retry=True, failure=issue("PACKAGE_DOWNLOAD", "依赖包下载失败，请检查网络。", details=detail.strip()[:400]))
        errors = list(dict.fromkeys(line.strip() for line in lines if ": error CS" in line))
        if errors:
            return Outcome("error", failure=issue("SCRIPT_COMPILE", "工程有编译错误。", count=len(errors), details=errors[:10]))
        return Outcome("error", failure=issue(str(result.get("reason") or "IMPORT_FAILED"),
                                              str(result.get("error") or "Unity 导入没有完成，请看 " + log.name + "。")))
    verification = output / "Verification"
    if not (verification / "verification.json").is_file():
        return Outcome("error", failure=issue(str(result.get("reason") or "VERIFICATION_FAILED"),
                                              str(result.get("error") or "导入完成，但核对没有执行。")))
    rows, saved = blockers(verification), result.get("verification", {}).get("verifiedPrefabSet")
    # The combined readback of a large project exceeds its size limit; then every Prefab was verified on its own.
    rows = [row for row in rows if not removed_draft(row, output / "UnityProject")
            and not (row.get("code") == "NATIVE_AGGREGATE_READBACK_LIMIT" and saved)]
    failed = [row for row in rows if not source_gap(row) and row.get("code") not in APPEARANCE]
    looks = Counter(row["code"] for row in rows if row.get("code") in APPEARANCE)
    follow_ups = []
    if looks:
        follow_ups.append(issue("TEXT_APPEARANCE", "文字的行高或字形位置需要对照原版画面确认。",
                                count=sum(looks.values()), details=dict(looks.most_common())))
    if saved and saved["referencesVerified"] < saved["count"]:
        follow_ups.append(issue("PREFAB_REFERENCES", "这些 Prefab 的节点已核对，引用没有逐个核对。",
                                count=saved["count"] - saved["referencesVerified"]))
    outputs = dict(project=str(output / "UnityProject"), result=str(path), resultSha256=fingerprint(path))
    if failed:
        codes = Counter(str(row.get("code")) for row in failed)
        return Outcome("partial", outputs=outputs, follow_ups=follow_ups, failure=issue(
            "IMPORT_VERIFICATION", "工程已生成，但有核对没通过：" + str(failed[0].get("message"))[:400],
            count=len(failed), details=dict(codes.most_common())))
    return Outcome("ok", outputs=outputs, follow_ups=follow_ups)


def check_command(flow, directory):
    return ["asset", "check-conversion", "--project", flow.outputs("import")["project"], "--output", directory / "output"]


def check_judge(receipt, flow, directory):
    data = (receipt.get("result") or {}).get("data") or {}
    if receipt.get("exit_code") not in (0, 1) or "checks" not in data:
        return Outcome("error", failure=receipt_failure(receipt, "HEALTH_CHECK_FAILED"))
    follow_ups = [issue("HEALTH_" + name.upper(), "体检发现问题，处理方法见体检报告。",
                        count=data["checks"][name].get("files"), details=data["checks"][name].get("handledBy"))
                  for name in data["found"]]
    # The last step repeats the project path: the product is complete only after every step.
    return Outcome("ok", outputs=dict(project=flow.outputs("import")["project"], report=str(data["report"])), follow_ups=follow_ups)


def steps():
    return [
        Step("convert", convert_command, convert_judge,
             inputs=lambda flow: dict(sourceSha256=flow.source["sha256"], sourceProfile=flow.source["sourceProfile"]),
             verify=lambda outputs: {outputs["manifest"]: outputs["manifestSha256"]}, recheck=source_unchanged),
        Step("import", import_command, import_judge, attempts=3,
             inputs=lambda flow: dict(manifestSha256=flow.outputs("convert")["manifestSha256"], editor=flow.setting("editor")),
             verify=lambda outputs: {outputs["result"]: outputs["resultSha256"]}),
        Step("check", check_command, check_judge,
             inputs=lambda flow: dict(importSha256=flow.outputs("import")["resultSha256"])),
    ]


# -- commands ----------------------------------------------------------------------------------------------------


def blocked(reason, *, source=None, inferred=(), run="", planned=(), dry_run=False):
    result = dict(contract=REPORT, flow=NAME, status="blocked", greaVersion=__version__, run=run, dryRun=dry_run,
                  product=dict(complete=False, path=None), inferred=list(inferred), steps=list(planned), followUps=[],
                  notVerified=NOT_VERIFIED, reason=reason, next=reason.get("command"))
    return result, EXIT["blocked"]


def prepare(source, output, source_profile, editor_path, stop_after):
    """Identify everything the flow needs before its first long step."""
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        fail("FLOW_OUTPUT_OVERLAP", output, "输出目录不能和来源重叠。")
    if output.exists():
        fail("FLOW_OUTPUT_EXISTS", output, "输出目录已存在。继续上次的流程用 run-resume，重新开始请换一个新目录。")
    found = identify(source, source_profile)
    inferred = [dict(name="来源", value="Cocos Creator " + (found["engineVersion"] or found["baseline"] + "（小版本未知）"),
                     basis=found["basis"], evidence=found["evidence"])]
    if found["sourceProfile"]:
        inferred.append(dict(name="sourceProfile", value=found["sourceProfile"], basis=found["basis"]))
    editor, basis = (declared_editor(editor_path), "declared") if editor_path else (find_editor(), "installed")
    if editor:
        inferred.append(dict(name="editor", value=editor, basis=basis))
    elif stop_after != "convert":
        raise Missing(missing_editor(), inferred)
    return dict(flow=NAME, request=dict(source=str(source), editor=editor, stopAfter=stop_after), source=found,
                inferred=inferred, notVerified=NOT_VERIFIED)


def declared_editor(path):
    editor = Path(path).expanduser().resolve()
    if not editor.is_file():
        fail("EDITOR_PATH", editor, "找不到这个 Unity 可执行文件。")
    return str(editor)


def missing_editor():
    return issue("EDITOR_MISSING", f"没有找到 Unity {EDITOR_VERSION}。安装后重试，或用 --editor-path 指定。",
                 command=["grea", "install", "unity-editor"])


def settle(flow, editor_path):
    """Settings a continued run may replace; returns the reason when one is still missing."""
    if editor := declared_editor(editor_path) if editor_path else (None if flow.setting("editor") else find_editor()):
        flow.state["settings"]["editor"] = editor
    return None if flow.setting("editor") else missing_editor()


class Missing(Exception):
    def __init__(self, reason, inferred):
        super().__init__(reason["message"])
        self.reason, self.inferred = reason, inferred


def planned(document, output):
    """The commands a run would execute, with the values that only an earlier step can produce named in brackets."""
    convert = ["grea", "source", "convert", "--source", document["request"]["source"], "--target", "unity6", "--output",
               str(output / "steps/02-convert/attempt-1/output")]
    if document["source"]["sourceProfile"]:
        convert += ["--source-profile", document["source"]["sourceProfile"]]
    candidate, imported = output / "steps/02-convert/attempt-1/output/UnityProject", output / "steps/03-import/attempt-1/output"
    rows = {"convert": convert,
            "import": ["grea", "project", "native-import", "--candidate", str(candidate), "--output", str(imported),
                       "--editor-path", document["request"]["editor"] or "<Unity>", "--expected-manifest", "<convert 产生>",
                       "--budget-seconds", str(int((WINDOW - CLOSING).total_seconds())), "--deadline-utc", "<启动时计算>",
                       "--window-end-utc", "<启动时计算>", "--execute"],
            "check": ["grea", "asset", "check-conversion", "--project", str(imported / "UnityProject"), "--output",
                      str(output / "steps/04-check/attempt-1/output")]}
    last = document["request"]["stopAfter"]
    names = STEPS[:STEPS.index(last) + 1] if last else STEPS
    return [dict(id=name, status="planned", attempts=0, command=rows[name]) for name in names]


def run(args):
    source = Path(args.source).expanduser().resolve()
    output = Path(args.output).expanduser().absolute()
    output = output.parent.resolve() / output.name
    try:
        document = prepare(source, output, args.source_profile, args.editor_path, args.stop_after)
    except Stop as stop:
        command = ["grea", *stop.next] if stop.next else None
        return blocked(issue(stop.code, stop.message, details=stop.evidence or None, command=command), dry_run=args.dry_run)
    except Missing as missing:
        return blocked(missing.reason, inferred=missing.inferred, dry_run=args.dry_run)
    if args.dry_run:
        return dict(contract=REPORT, flow=NAME, status="ok", greaVersion=__version__, run=str(output), dryRun=True,
                    product=dict(complete=False, path=None), inferred=document["inferred"], steps=planned(document, output),
                    followUps=[], notVerified=NOT_VERIFIED, next=None), EXIT["ok"]
    existing = next(folder for folder in output.parents if folder.is_dir())
    free, likely = shutil.disk_usage(existing).free, SPACE * document["source"]["bytes"]
    if free < likely:
        announce(f"注意：剩余空间 {free / 1e9:.0f} GB，这个来源大约需要 {likely / 1e9:.0f} GB。")
    flow = Flow.create(output, document, steps())
    if args.detach:
        return launch(flow, stop_after=args.stop_after), EXIT["ok"]
    return flow.run(stop_after=args.stop_after)
