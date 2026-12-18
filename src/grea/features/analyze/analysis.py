"""The analysis commands: scan a package into analysis.json, and turn analysis and analyst evidence into one report."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.analysis import CONTRACT, DOCUMENT, EXIT
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read


def _write(path, text):
    path.write_text(text, encoding="utf-8", newline="\n")


def scan_package(args):
    from .package_reader import Blocked
    from .scan import analyse

    source = Path(args.source).expanduser().resolve()
    try:
        document = analyse(source, remote=args.remote or ())
    except Blocked as blocked:
        result = dict(status="blocked", reason=dict(code=blocked.code, message=blocked.message),
                      next=blocked.command)
        return result, EXIT["blocked"]
    Draft202012Validator(DOCUMENT).validate(document)
    output = new_output(args.output, [source])
    path = output / "analysis.json"
    _write(path, json.dumps(document, ensure_ascii=False, indent=1) + "\n")
    engine = document["engine"]
    unknown = [row["id"] for row in document["scale"] if row["basis"] == "unknown"]
    result = dict(status=document["status"], analysis=str(path), engine=engine["name"], engineVersion=engine.get("version"),
                  coverage=engine.get("coverage"), stack=len(document["stack"]), unknownMetrics=unknown,
                  followUps=document["followUps"],
                  next=["grea", "analyze", "report", "--analysis", str(path), "--output", str(output.parent / (output.name + "-report"))])
    return result, EXIT[document["status"]]


def _evidence(path):
    """A normalized evidence result (evidence.json, or its earlier name), or an input normalized here."""
    from .evidence_report import normalize

    value = load(read(path))
    if isinstance(value, dict) and value.get("status") == "normalized_evidence_not_development_approval":
        return value
    return normalize(path)


def report(args):
    from .html_report import markdown, page

    analysis = evidence = None
    inputs = []
    if args.analysis:
        path = Path(args.analysis).expanduser().resolve()
        analysis = load(read(path, max_bytes=512 * 1024 * 1024), max_nodes=50_000_000)
        if analysis.get("contract") != CONTRACT:
            fail("ANALYSIS_CONTRACT", str(path), f"Expected {CONTRACT}")
        Draft202012Validator(DOCUMENT).validate(analysis)
        inputs.append(path)
    if args.evidence:
        path = Path(args.evidence).expanduser().resolve()
        evidence = _evidence(path)
        inputs.append(path)
    if not inputs:
        fail("REPORT_INPUT_REQUIRED", "--analysis", "Give --analysis, --evidence or both")
    output = new_output(args.output, inputs)
    _write(output / "report.html", page(analysis, evidence))
    _write(output / "report.md", markdown(analysis, evidence))
    status = analysis["status"] if analysis else "ok"
    status = status if status in ("ok", "partial") else "partial"
    return dict(status=status, report=str(output / "report.html"), markdown=str(output / "report.md"),
                sections=dict(analysis=bool(analysis), evidence=bool(evidence))), 0
