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
    from .html_report import write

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
    captures, sources = None, list(getattr(args, "captures", None) or [])
    if not sources and analysis and analysis.get("sections", {}).get("captures", {}).get("path"):
        sources = [inputs[0].parent / analysis["sections"]["captures"]["path"]]
    if sources:
        from .captures_report import load as load_captures

        captures = load_captures(sources)
        inputs += [path for path, _ in captures.values()]
    if not inputs:
        fail("REPORT_INPUT_REQUIRED", "--analysis", "Give --analysis, --evidence, --captures or several of them")
    output = new_output(args.output, list(dict.fromkeys(inputs)))
    if analysis and captures:
        analysis = merge_captures(analysis, captures, output)
        Draft202012Validator(DOCUMENT).validate(analysis)
        (output / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                                              newline="\n")
    paths = write(output, analysis, evidence, captures)
    status = analysis["status"] if analysis else "ok"
    status = status if status in ("ok", "partial") else "partial"
    result = dict(status=status, report=paths["index"], zip=paths["zip"], markdown=paths["markdown"],
                  sections=dict(analysis=bool(analysis), evidence=bool(evidence), captures=bool(captures)))
    if analysis and captures:
        result["analysis"] = str(output / "analysis.json")
    return result, 0


def merge_captures(analysis, captures, output):
    """analysis with sections.captures holding the status, headline counts and the path of the phase's main result."""
    import os

    from .captures_report import main_path, reason, status, summary

    main = main_path(captures)
    merged = dict(analysis, sections=dict(analysis.get("sections", {})))
    row = dict(status=status(captures), path=os.path.relpath(main, output).replace(os.sep, "/"), summary=summary(captures))
    if why := reason(captures):
        row["reason"] = why
    merged["sections"]["captures"] = row
    return merged
