"""Original package -> local analysis report: identify, scan the package, write the HTML report.

Later phases of the analysis add steps between scan and report; the report step then reads their results too.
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
STEPS = ("scan", "report")
EDITOR = False  # run-resume needs no Unity Editor for this flow
NOT_VERIFIED = ["运行后下载的内容", "游戏实际使用了哪些识别出的 SDK 和框架", "界面截图与录屏对照（第 2 期）",
                "玩法、美术、商业化与竞品（第 3 期）"]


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


def report_command(flow, directory):
    argv = ["analyze", "report", "--analysis", flow.outputs("scan")["analysis"], "--output", directory / "output"]
    return argv + (["--evidence", flow.request["evidence"]] if flow.request.get("evidence") else [])


def report_judge(receipt, flow, directory):
    result = receipt.get("result") or {}
    path = directory / "output" / "report" / "index.html"
    archive = directory / "output" / "report.zip"
    if receipt.get("exit_code") != 0 or not path.is_file() or not archive.is_file():
        return Outcome("error", failure=receipt_failure(receipt, "REPORT_FAILED"))
    return Outcome("ok", outputs=dict(product=str(path), productFiles={"报告压缩包": str(archive)},
                                             markdown=str(result.get("markdown"))))


def steps(document=None):
    return [
        Step("scan", scan_command, scan_judge, inputs=lambda flow: dict(sourceSha256=flow.source["sha256"],
                                                                         remote=flow.request.get("remote") or []),
             verify=lambda outputs: {outputs["analysis"]: outputs["analysisSha256"]}, recheck=source_unchanged),
        Step("report", report_command, report_judge,
             inputs=lambda flow: dict(analysisSha256=flow.outputs("scan")["analysisSha256"],
                                      evidence=flow.request.get("evidence"))),
    ]


def blocked(reason, **options):
    return blocked_result(NAME, NOT_VERIFIED, reason, **options)


def planned(document, output):
    scan = output / "steps/02-scan/attempt-1/output"
    report = ["grea", "analyze", "report", "--analysis", str(scan / "analysis.json"), "--output",
              str(output / "steps/03-report/attempt-1/output")]
    if document["request"].get("evidence"):
        report += ["--evidence", document["request"]["evidence"]]
    remote = [part for path in document["request"].get("remote") or [] for part in ("--remote", path)]
    return [dict(id="scan", status="planned", attempts=0,
                 command=["grea", "analyze", "scan-package", "--source", document["request"]["source"], "--output", str(scan), *remote]),
            dict(id="report", status="planned", attempts=0, command=report)]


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
    try:
        found = source_identity(source)
    except Blocked as stop:
        return blocked(issue(stop.code, stop.message, command=stop.command), dry_run=args.dry_run)
    inferred = [dict(name="来源类型", value=found["kind"], basis="evidence", evidence=[source.name])]
    remote = [str(Path(path).expanduser().resolve()) for path in args.remote or []]
    missing = [path for path in remote if not Path(path).exists()]
    if missing:
        return blocked(issue("REMOTE_MISSING", "--remote 指定的路径不存在：" + "、".join(missing)), dry_run=args.dry_run)
    document = dict(flow=NAME, request=dict(source=str(source), evidence=evidence, remote=remote), source=found, inferred=inferred,
                    notVerified=NOT_VERIFIED)
    if args.dry_run:
        return dict(contract=REPORT, flow=NAME, status="ok", greaVersion=__version__, run=str(output), dryRun=True,
                    product=dict(complete=False, path=None), inferred=inferred, steps=planned(document, output),
                    followUps=[], notVerified=NOT_VERIFIED, next=None), EXIT["ok"]
    flow = Flow.create(output, document, steps())
    if args.detach:
        return launch(flow), EXIT["ok"]
    return flow.run()
