"""Original package -> local analysis report: identify, scan the package, optionally capture interfaces, extract the
gameplay evidence, write the report.

The captures step (interface pictures and the recording comparison) runs only when a recording, a project or --convert is
given; the gameplay step then uses its pictures for the art statistics, and the report step reads its result too.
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
STEPS = ("scan", "captures", "gameplay", "animations", "report")
EDITOR = False  # run-resume needs no Unity Editor for this flow
NOT_VERIFIED = ["运行后下载的内容", "游戏实际使用了哪些识别出的 SDK 和框架"]
WITHOUT_CAPTURES = "界面截图与录屏对照（没有给出 --recording、--project 或 --convert）"
WITHOUT_JUDGMENTS = "玩法、美术、商业化与竞品的分析判断（没有给出 --judgments）"
CAPTURE_NOT_VERIFIED = "录屏界面和界面截图的配对（分数只用来排序，配对要人在 compare.html 里确认）"
RECORDING_NOT_VERIFIED = "录屏里有没有非游戏画面，例如其他应用或消息（外发报告前看一遍，用 --exclude 去掉后重跑）"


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
    for span in request.get("exclude") or []:
        argv += ["--exclude", span]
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


def captured_pictures(captures):
    """Picture folders of a captures result: the interface pictures and the recording's keyframes."""
    document = load(read(Path(captures), max_bytes=64 * 1024 * 1024))
    folders = []
    for step, name in (("shots", "shots"), ("keyframes", "frames")):
        path = (document["steps"].get(step) or {}).get("path")
        folder = Path(captures).parent / path if path else None
        folder = folder.parent / name if folder else None
        if folder and folder.is_dir() and any(folder.iterdir()):
            folders.append(str(folder))
    return folders


def gameplay_command(flow, directory):
    request = flow.request
    argv = ["analyze", "gameplay-evidence", "--source", request["source"], "--analysis", flow.outputs("scan")["analysis"],
            "--output", directory / "output"]
    for path in request.get("remote") or []:
        argv += ["--remote", path]
    captures = flow.outputs("captures").get("captures")
    for path in [*(request.get("screens") or []), *(captured_pictures(captures) if captures else [])]:
        argv += ["--screens", path]
    return argv + (["--configs", request["configs"]] if request.get("configs") else [])


def gameplay_judge(receipt, flow, directory):
    from grea.kernel.io import sha

    result = receipt.get("result") or {}
    path = directory / "output" / "gameplay-evidence.json"
    if result.get("status") not in ("ok", "partial", "not_checked") or not path.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "GAMEPLAY_FAILED"))
    facts = {key: value for key, value in (("界面与代码文字", result.get("texts")), ("系统词", result.get("terms")),
                                           ("配置表", result.get("configs")), ("商品", result.get("products"))) if value is not None}
    # Missing text or encoded configs leave the evidence partial; the report still states what was not covered.
    return Outcome("ok", outputs=dict(gameplay=str(path), gameplaySha256=sha(path.read_bytes())), facts=facts,
                   follow_ups=[issue("GAMEPLAY_NOT_COVERED", row["item"] + "：" + row["reason"]) for row in result.get("coverage") or []])


def animated_project(flow):
    """The Unity project whose Spine runtime plays the animations: the one given, or the one the captures step converted."""
    if flow.request.get("project"):
        return flow.request["project"]
    captures = flow.outputs("captures").get("captures")
    step = load(read(Path(captures), max_bytes=64 * 1024 * 1024))["steps"].get("project", {}) if captures else {}
    path = step.get("path")
    if not path:
        return None
    path = Path(path) if Path(path).is_absolute() else Path(captures).parent / path
    if (path / "report.json").is_file():  # a conversion run: its report names the project
        path = Path((load(read(path / "report.json")).get("product") or {}).get("path") or path)
    return str(path) if (path / "Assets").is_dir() else None


def animations_command(flow, directory):
    argv = ["analyze", "animation-previews", "--source", flow.request["source"], "--analysis", flow.outputs("scan")["analysis"],
            "--project", animated_project(flow) or flow.request["source"], "--output", directory / "output"]
    for path in flow.request.get("remote") or []:
        argv += ["--remote", path]
    if editor := flow.state["settings"].get("editor") or flow.request.get("editor"):
        argv += ["--editor-path", editor]
    return argv


def animations_judge(receipt, flow, directory):
    from grea.kernel.io import sha

    result = receipt.get("result") or {}
    path = directory / "output" / "animations.json"
    if path.is_file():
        return Outcome("ok", outputs=dict(animations=str(path), animationsSha256=sha(path.read_bytes())), facts={"动画示例": result.get("previews", 0)},
                       follow_ups=[issue("ANIMATIONS_NOT_COVERED", row["item"] + "：" + row["reason"]) for row in result.get("coverage") or []])
    # The report is complete without the previews; say why they are missing and go on.
    reason = result.get("reason") or receipt_failure(receipt, "ANIMATIONS_FAILED")
    return Outcome("partial", failure=issue(reason["code"], "动画示例没有生成：" + str(reason.get("message", ""))))


def report_command(flow, directory):
    argv = ["analyze", "report", "--analysis", flow.outputs("scan")["analysis"], "--output", directory / "output"]
    if flow.outputs("captures").get("captures"):
        argv += ["--captures", flow.outputs("captures")["captures"]]
    if flow.outputs("gameplay").get("gameplay"):
        argv += ["--gameplay", flow.outputs("gameplay")["gameplay"]]
    if flow.outputs("animations").get("animations"):
        argv += ["--animations", flow.outputs("animations")["animations"]]
    if flow.request.get("judgments"):
        argv += ["--judgments", flow.request["judgments"]]
    return argv + (["--evidence", flow.request["evidence"]] if flow.request.get("evidence") else [])


def report_judge(receipt, flow, directory):
    result = receipt.get("result") or {}
    path = directory / "output" / "report" / "index.html"
    archive = directory / "output" / "report.zip"
    if receipt.get("exit_code") != 0 or not path.is_file() or not archive.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "REPORT_FAILED"))
    return Outcome("ok", outputs=dict(product=str(path), productFiles={"报告压缩包": str(archive)},
                                             markdown=str(result.get("markdown"))))


def _judgments_identity(flow):
    """Path and content, so an edited judgments file writes a new report on resume."""
    from grea.kernel.io import sha

    path = flow.request.get("judgments")
    return [path, sha(Path(path).read_bytes()) if Path(path).is_file() else None] if path else None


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
                                                  **({"exclude": flow.request["exclude"]} if flow.request.get("exclude") else {}),
                                                  editor=flow.state["settings"].get("editor")),
                         verify=lambda outputs: {outputs["captures"]: outputs["capturesSha256"]}))
    rows.append(Step("gameplay", gameplay_command, gameplay_judge,
                     inputs=lambda flow: dict(analysisSha256=flow.outputs("scan")["analysisSha256"],
                                              captures=flow.outputs("captures").get("capturesSha256"),
                                              screens=flow.request.get("screens"), configs=flow.request.get("configs")),
                     verify=lambda outputs: {outputs["gameplay"]: outputs["gameplaySha256"]}, recheck=source_unchanged))
    if request.get("project") or request.get("convert"):
        rows.append(Step("animations", animations_command, animations_judge,
                         inputs=lambda flow: dict(analysisSha256=flow.outputs("scan")["analysisSha256"], project=flow.request.get("project"),
                                                  captures=flow.outputs("captures").get("capturesSha256"),
                                                  editor=flow.state["settings"].get("editor")),
                         verify=lambda outputs: {outputs["animations"]: outputs["animationsSha256"]} if outputs else {},
                         recheck=source_unchanged))
    rows.append(Step("report", report_command, report_judge,
                     inputs=lambda flow: dict(analysisSha256=flow.outputs("scan")["analysisSha256"],
                                              captures=flow.outputs("captures").get("capturesSha256"),
                                              gameplay=flow.outputs("gameplay").get("gameplaySha256"),
                                              animations=flow.outputs("animations").get("animationsSha256"),
                                              judgments=_judgments_identity(flow),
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
        command += [part for span in request.get("exclude") or [] for part in ("--exclude", span)]
        rows.append(dict(id="captures", status="planned", attempts=0, command=command))
        number = 4
    gameplay = output / f"steps/{number:02d}-gameplay/attempt-1/output"
    screens = list(request.get("screens") or [])
    if wants_captures(request):  # the folders exist only once the captures step has run
        screens += [str(captures / "shots/shots")] if request.get("project") or request.get("convert") else []
        screens += [str(captures / "keyframes/frames")] if request.get("recordings") else []
    command = ["grea", "analyze", "gameplay-evidence", "--source", request["source"], "--analysis", str(scan / "analysis.json"),
               "--output", str(gameplay), *remote, *[part for path in screens for part in ("--screens", path)]]
    command += ["--configs", request["configs"]] if request.get("configs") else []
    rows.append(dict(id="gameplay", status="planned", attempts=0, command=command))
    number += 1
    animations = None
    if request.get("project") or request.get("convert"):
        animations = output / f"steps/{number:02d}-animations/attempt-1/output"
        # With --convert the project is known only once the captures step has run.
        rows.append(dict(id="animations", status="planned", attempts=0, command=[
            "grea", "analyze", "animation-previews", "--source", request["source"], "--analysis", str(scan / "analysis.json"), "--project",
            request.get("project") or "CONVERTED_PROJECT", "--output", str(animations), *remote]))
        number += 1
    report = ["grea", "analyze", "report", "--analysis", str(scan / "analysis.json"), "--output",
              str(output / f"steps/{number:02d}-report/attempt-1/output")]
    if wants_captures(request):
        report += ["--captures", str(output / "steps/03-captures/attempt-1/output/captures.json")]
    report += ["--gameplay", str(gameplay / "gameplay-evidence.json")]
    report += ["--animations", str(animations / "animations.json")] if animations else []
    if request.get("judgments"):
        report += ["--judgments", request["judgments"]]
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
    judgments = str(Path(args.judgments).expanduser().resolve()) if getattr(args, "judgments", None) else None
    if judgments and not Path(judgments).is_file():
        return blocked(issue("JUDGMENTS_MISSING", "--judgments 指定的文件不存在。"), dry_run=args.dry_run)
    screens = [str(Path(path).expanduser().resolve()) for path in getattr(args, "screens", None) or []]
    configs = str(Path(args.configs).expanduser().resolve()) if getattr(args, "configs", None) else None
    if absent := [path for path in [*screens, *([configs] if configs else [])] if not Path(path).is_dir()]:
        return blocked(issue("FOLDER_MISSING", "--screens 或 --configs 指定的目录不存在：" + "、".join(absent)), dry_run=args.dry_run)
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
    if getattr(args, "exclude", None):
        from grea.features.analyze.keyframes import MediaError, parse_exclude

        try:
            parse_exclude(args.exclude)
        except MediaError as error:
            return blocked(issue(error.code, "--exclude 的写法是画面编号（S012）、编号范围（S012-S015）或时间段（12:30-12:45）。"), dry_run=args.dry_run)
        request["exclude"] = args.exclude
    if getattr(args, "editor_path", None):
        request["editor"] = str(Path(args.editor_path).expanduser().resolve())
    for key, value in (("screens", screens), ("configs", configs), ("judgments", judgments)):
        if value:
            request[key] = value
    not_verified = NOT_VERIFIED + ([] if judgments else [WITHOUT_JUDGMENTS]) + ([CAPTURE_NOT_VERIFIED] if wants_captures(request) else [WITHOUT_CAPTURES]) + (
        [RECORDING_NOT_VERIFIED] if recordings else [])
    document = dict(flow=NAME, request=request, source=found, inferred=inferred, notVerified=not_verified)
    if args.dry_run:
        return dict(contract=REPORT, flow=NAME, status="ok", greaVersion=__version__, run=str(output), dryRun=True,
                    product=dict(complete=False, path=None), inferred=inferred, steps=planned(document, output),
                    followUps=[], notVerified=not_verified, next=None), EXIT["ok"]
    flow = Flow.create(output, document, steps(document))
    if args.detach:
        return launch(flow), EXIT["ok"]
    return flow.run()
