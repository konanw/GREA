"""Original package -> local analysis report: identify, scan the package, optionally capture interfaces, write the report.

The captures step (interface pictures and the recording comparison) runs only when a recording, a project or --convert is
given; the report step then reads its result too.
The flow writes only below its own output directory and never changes the package.
"""

from pathlib import Path

from grea import __version__
from grea.contracts.flow import EXIT, REPORT
from grea.kernel.errors import fail
from grea.kernel.io import load, read

from .background import launch
from .flow_runner import Flow, Outcome, Step, blocked_result, issue, receipt_failure

NAME = "analyze"
STEPS = ("scan", "captures", "report")
EDITOR = False  # run-resume needs no Unity Editor for this flow
NOT_VERIFIED = ["运行后下载的内容", "游戏实际使用了哪些识别出的 SDK 和框架", "玩法、美术、商业化与竞品（第 3 期）"]
WITHOUT_CAPTURES = "界面截图与录屏对照（没有给出 --recording、--project 或 --convert）"
CAPTURE_NOT_VERIFIED = "录屏界面和界面截图的配对（分数只用来排序，配对要人在 compare.html 里确认）"


def wants_captures(request):
    return bool(request.get("recordings") or request.get("project") or request.get("convert"))


def source_identity(source):
    """Kind and content digest of the package; raises the reason when it cannot be analysed as given."""
    from grea.features.analyze.package_reader import Package, kind_of_source, sha256_file
    from grea.features.analyze.scan import directory_digest

    kind = kind_of_source(source)
    if source.is_file():
        return dict(kind=kind, sha256=sha256_file(source), bytes=source.stat().st_size)
    with Package(source) as package:
        return dict(kind=kind, sha256=directory_digest(package), bytes=sum(m.size for m in package.members))


def scan_command(flow, directory):
    argv = ["analyze", "scan-package", "--source", flow.request["source"], "--output", directory / "output"]
    for path in flow.request.get("remote") or []:
        argv += ["--remote", path]
    return argv


def source_unchanged(flow):
    try:
        if source_identity(Path(flow.request["source"]))["sha256"] == flow.source["sha256"]:
            return None
    except (OSError, ValueError, Exception):  # noqa: BLE001 - any failure to read means it is no longer the same source
        pass
    return issue("SOURCE_CHANGED", "来源在本次流程开始后被改动或移走。恢复原来的来源，或用新的输出目录重新开始。")


def scan_judge(receipt, flow, directory):
    result = receipt.get("result") or {}
    status = result.get("status")
    if status == "blocked":
        reason = result.get("reason") or {}
        return Outcome("blocked", failure=issue(reason.get("code", "SOURCE_BLOCKED"), reason.get("message", "来源需要先处理。"),
                                                command=result.get("next")))
    path = directory / "output" / "analysis.json"
    if status not in ("ok", "partial", "not_checked") or not path.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "SCAN_FAILED"))
    document = load(read(path, max_bytes=512 * 1024 * 1024), max_nodes=50_000_000)
    from grea.kernel.io import sha

    engine = document["engine"]
    facts = {"引擎": f"{engine['name']} {engine.get('version') or ''}".strip(), "技术栈": len(document["stack"]),
             "未知量级": sum(1 for row in document["scale"] if row["basis"] == "unknown")}
    follow = list(document["followUps"])
    outputs = dict(analysis=str(path), analysisSha256=sha(path.read_bytes()))
    if status == "not_checked":
        return Outcome("partial", outputs=outputs, facts=facts, follow_ups=follow, failure=issue(
            "NOTHING_TO_ANALYSE", "包里没有找到可分析的引擎、代码或平台信息。报告仍会写出，内容为空。"))
    if status == "partial":
        return Outcome("partial", outputs=outputs, facts=facts, follow_ups=follow, failure=issue(
            "SCAN_PARTIAL", "包的主要部分没有读出，见报告的后续工作。"))
    return Outcome("ok", outputs=outputs, facts=facts, follow_ups=follow)


def captures_command(flow, directory):
    request = flow.request
    argv = ["analyze", "captures", "--analysis", flow.outputs("scan")["analysis"], "--output", directory / "output"]
    if request.get("project"):
        argv += ["--project", request["project"]]
    elif request.get("convert"):
        argv += ["--source", request["source"]]
    for recording in request.get("recordings") or []:
        argv += ["--recording", recording]
    if request.get("crop"):
        argv += ["--crop", request["crop"]]
    if editor := flow.state["settings"].get("editor") or request.get("editor"):
        argv += ["--editor-path", editor]
    return argv


def captures_judge(receipt, flow, directory):
    from grea.kernel.io import sha

    result = receipt.get("result") or {}
    path = directory / "output" / "captures.json"
    if not path.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "CAPTURES_FAILED"))
    document = load(read(path, max_bytes=64 * 1024 * 1024))
    outputs = dict(captures=str(path), capturesSha256=sha(path.read_bytes()))
    steps = document["steps"]
    facts = {"界面截图": steps["shots"]["status"], "录屏关键帧": steps["keyframes"]["status"], "配对": steps["pairs"]["status"]}
    follow = list(document.get("followUps", []))
    if document["status"] == "ok":
        return Outcome("ok", outputs=outputs, facts=facts, follow_ups=follow)
    reason = next((row["reason"] for row in steps.values() if row.get("reason")), None) or issue(
        "CAPTURES_" + document["status"].upper(), "界面截图与录屏对照没有全部完成，见 captures.json。")
    return Outcome("partial", outputs=outputs, facts=facts, follow_ups=follow, failure=reason)


def report_command(flow, directory):
    argv = ["analyze", "report", "--analysis", flow.outputs("scan")["analysis"], "--output", directory / "output"]
    if flow.outputs("captures").get("captures"):
        argv += ["--captures", flow.outputs("captures")["captures"]]
    return argv + (["--evidence", flow.request["evidence"]] if flow.request.get("evidence") else [])


def report_judge(receipt, flow, directory):
    result = receipt.get("result") or {}
    path = directory / "output" / "report" / "index.html"
    archive = directory / "output" / "report.zip"
    if receipt.get("exit_code") != 0 or not path.is_file() or not archive.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "REPORT_FAILED"))
    return Outcome("ok", outputs=dict(product=str(path), productFiles={"报告压缩包": str(archive)},
                                             markdown=str(result.get("markdown"))))


def _recordings_identity(flow):
    rows = []
    for recording in flow.request.get("recordings") or []:
        try:
            stat = Path(recording).stat()
            rows.append([recording, stat.st_size, stat.st_mtime_ns])
        except OSError:
            rows.append([recording, None, None])
    return rows


def steps(document=None):
    request = (document or {}).get("request", {})
    rows = [Step("scan", scan_command, scan_judge, inputs=lambda flow: dict(sourceSha256=flow.source["sha256"],
                                                                            remote=flow.request.get("remote") or []),
                 verify=lambda outputs: {outputs["analysis"]: outputs["analysisSha256"]}, recheck=source_unchanged)]
    if wants_captures(request):
        rows.append(Step("captures", captures_command, captures_judge,
                         inputs=lambda flow: dict(analysisSha256=flow.outputs("scan")["analysisSha256"],
                                                  recordings=_recordings_identity(flow), project=flow.request.get("project"),
                                                  convert=flow.request.get("convert"), crop=flow.request.get("crop"),
                                                  editor=flow.state["settings"].get("editor")),
                         verify=lambda outputs: {outputs["captures"]: outputs["capturesSha256"]}))
    rows.append(Step("report", report_command, report_judge,
                     inputs=lambda flow: dict(analysisSha256=flow.outputs("scan")["analysisSha256"],
                                              captures=flow.outputs("captures").get("capturesSha256"),
                                              evidence=flow.request.get("evidence"))))
    return rows


def blocked(reason, **options):
    return blocked_result(NAME, NOT_VERIFIED, reason, **options)


def planned(document, output):
    request = document["request"]
    scan = output / "steps/02-scan/attempt-1/output"
    remote = [part for path in request.get("remote") or [] for part in ("--remote", path)]
    rows = [dict(id="scan", status="planned", attempts=0,
                 command=["grea", "analyze", "scan-package", "--source", request["source"], "--output", str(scan), *remote])]
    number = 3
    if wants_captures(request):
        captures = output / "steps/03-captures/attempt-1/output"
        command = ["grea", "analyze", "captures", "--analysis", str(scan / "analysis.json"), "--output", str(captures)]
        command += ["--project", request["project"]] if request.get("project") else ["--source", request["source"]] if request.get("convert") else []
        for recording in request.get("recordings") or []:
            command += ["--recording", recording]
        command += ["--crop", request["crop"]] if request.get("crop") else []
        rows.append(dict(id="captures", status="planned", attempts=0, command=command))
        number = 4
    report = ["grea", "analyze", "report", "--analysis", str(scan / "analysis.json"), "--output",
              str(output / f"steps/{number:02d}-report/attempt-1/output")]
    if wants_captures(request):
        report += ["--captures", str(output / "steps/03-captures/attempt-1/output/captures.json")]
    if request.get("evidence"):
        report += ["--evidence", request["evidence"]]
    rows.append(dict(id="report", status="planned", attempts=0, command=report))
    return rows


def run(args):
    from grea.features.analyze.package_reader import Blocked

    source = Path(args.source).expanduser().resolve()
    output = Path(args.output).expanduser().absolute()
    output = output.parent.resolve() / output.name
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        fail("FLOW_OUTPUT_OVERLAP", output, "输出目录不能和来源重叠。")
    if output.exists():
        fail("FLOW_OUTPUT_EXISTS", output, "输出目录已存在。继续上次的流程用 run-resume，重新开始请换一个新目录。")
    if not source.exists():
        return blocked(issue("SOURCE_MISSING", "来源不存在。"), dry_run=args.dry_run)
    evidence = str(Path(args.evidence).expanduser().resolve()) if args.evidence else None
    if evidence and not Path(evidence).is_file():
        return blocked(issue("EVIDENCE_MISSING", "--evidence 指定的文件不存在。"), dry_run=args.dry_run)
    recordings = [str(Path(p).expanduser().resolve()) for p in getattr(args, "recording", None) or []]
    if missing := next((p for p in recordings if not Path(p).is_file()), None):
        return blocked(issue("RECORDING_MISSING", f"录屏不存在：{missing}"), dry_run=args.dry_run)
    project = str(Path(args.project).expanduser().resolve()) if getattr(args, "project", None) else None
    if project and not (Path(project) / "Assets").is_dir():
        return blocked(issue("PROJECT_MISSING", "--project 不是 Unity 工程（没有 Assets）。"), dry_run=args.dry_run)
    try:
        found = source_identity(source)
    except Blocked as stop:
        return blocked(issue(stop.code, stop.message, command=stop.command), dry_run=args.dry_run)
    inferred = [dict(name="来源类型", value=found["kind"], basis="evidence", evidence=[source.name])]
    remote = [str(Path(path).expanduser().resolve()) for path in args.remote or []]
    missing = [path for path in remote if not Path(path).exists()]
    if missing:
        return blocked(issue("REMOTE_MISSING", "--remote 指定的路径不存在：" + "、".join(missing)), dry_run=args.dry_run)
    request = dict(source=str(source), evidence=evidence, remote=remote)
    if recordings:
        request["recordings"] = recordings
    if project:
        request["project"] = project
    if getattr(args, "convert", False):
        request["convert"] = True
    if getattr(args, "crop", None):
        request["crop"] = args.crop
    if getattr(args, "editor_path", None):
        request["editor"] = str(Path(args.editor_path).expanduser().resolve())
    not_verified = NOT_VERIFIED + ([CAPTURE_NOT_VERIFIED] if wants_captures(request) else [WITHOUT_CAPTURES])
    document = dict(flow=NAME, request=request, source=found, inferred=inferred, notVerified=not_verified)
    if args.dry_run:
        return dict(contract=REPORT, flow=NAME, status="ok", greaVersion=__version__, run=str(output), dryRun=True,
                    product=dict(complete=False, path=None), inferred=inferred, steps=planned(document, output),
                    followUps=[], notVerified=not_verified, next=None), EXIT["ok"]
    flow = Flow.create(output, document, steps(document))
    if args.detach:
        return launch(flow), EXIT["ok"]
    return flow.run()
