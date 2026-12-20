"""The analysis commands: scan a package into analysis.json, and turn analysis and analyst evidence into one report."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.common import GreaError
from grea.contracts.analysis import CONTRACT, DOCUMENT, EXIT
from grea.features import unitypy_commands
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, sha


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


def _analysis(path):
    analysis = load(read(path, max_bytes=512 * 1024 * 1024), max_nodes=50_000_000)
    if analysis.get("contract") != CONTRACT:
        fail("ANALYSIS_CONTRACT", str(path), f"Expected {CONTRACT}")
    Draft202012Validator(DOCUMENT).validate(analysis)
    return analysis


def gameplay_evidence(args):
    from grea.contracts.analysis_gameplay import EVIDENCE_DOCUMENT

    from .gameplay import extract

    source = Path(args.source).expanduser().resolve()
    path = Path(args.analysis).expanduser().resolve()
    analysis = _analysis(path)
    remote = args.remote or _remote_of(analysis)
    screens = [Path(folder).expanduser().resolve() for folder in args.screens or []]
    for folder in screens:
        if not folder.is_dir():
            fail("SCREENS_MISSING", str(folder), "--screens needs an existing folder of pictures")
    configs = Path(args.configs).expanduser().resolve() if args.configs else None
    if configs and not configs.is_dir():
        fail("CONFIGS_MISSING", str(configs), "--configs needs an existing folder of JSON tables")
    if not source.exists():
        fail("SOURCE_MISSING", str(source), "The package does not exist")
    unity_reader = None
    unity = analysis["engine"].get("value") == "unity"
    if unity or _gpu_textures(source, remote):
        # Unity objects and GPU textures need the libraries that the plugin keeps in an environment of their own.
        done = None
        try:
            done = unitypy_commands.run_managed("analyze", "gameplay-evidence", _arguments(args))
        except GreaError as error:
            unity_reader = f"读取 Unity 对象需要的 UnityPy 没有装上（{error.code}）" if unity else None
        if done and done.error:
            raise GreaError(done.error.get("code", "UNITY_READER_FAILED"), done.error.get("message", ""), details=done.error.get("details"))
        if done:
            return done.value, done.exit_code
    output = new_output(args.output, [source, path, *screens, *([configs] if configs else [])])
    document = extract(source, analysis, remote=remote, screens=screens, configs=configs, output=output, unity_reader=unity_reader)
    document["source"]["analysisSha256"] = sha(path.read_bytes())
    Draft202012Validator(EVIDENCE_DOCUMENT).validate(document)
    target = output / "gameplay-evidence.json"
    _write(target, json.dumps(document, ensure_ascii=False, indent=1) + "\n")
    texts = document["texts"]
    result = dict(status=document["status"], gameplay=str(target), samples=str(output / "samples"),
                  texts=texts["total"] + texts["code"], terms=len(document["terms"]), configs=len(document["configs"]["tables"]),
                  products=len(document["products"]["items"]), pricePoints=len(document["products"]["pricePoints"]),
                  artParts=[row["id"] for row in document["art"]["parts"]], screens=bool(document["art"]["screens"]),
                  coverage=document["coverage"],
                  next=["grea", "analyze", "report", "--analysis", str(path), "--gameplay", str(target), "--judgments",
                        "JUDGMENTS.json", "--output", str(output.parent / (output.name + "-report"))])
    return result, {"ok": 0, "partial": 1, "not_checked": 3}[document["status"]]


def _gpu_textures(source, remote):
    """Whether the package or its remote files hold textures that only the extra libraries decode."""
    from .package_reader import Package
    from .remote import RemoteFiles
    from .texture_files import SUFFIXES, available

    if available():
        return False
    files = RemoteFiles(remote)
    if any(url.split("?", 1)[0].lower().endswith(SUFFIXES) for url in files.files):
        return True
    if any(path.suffix.lower() in SUFFIXES for root in files.mirrors for path in root.rglob("*")):
        return True
    with Package(source) as package:
        return any(member.path.lower().endswith(SUFFIXES) for member in package.members)


def _arguments(args):
    """The command line of one gameplay-evidence run."""
    raw = ["--source", args.source, "--analysis", args.analysis, "--output", args.output]
    for flag, values in (("--remote", args.remote), ("--screens", args.screens), ("--configs", [args.configs] if args.configs else None)):
        for value in values or ():
            raw += [flag, value]
    return [str(value) for value in raw]


def animation_previews(args):
    from grea.contracts.analysis_gameplay import ANIMATIONS_DOCUMENT
    from grea.features.workflow.editors import declared_editor, find_editor, missing_editor

    from .animations import package_skeletons, render
    from .package_reader import Package
    from .prefab_shots import ShotError
    from .remote import RemoteFiles
    from .scan import Scan

    project = Path(args.project).expanduser().resolve()
    if not (project / "Assets").is_dir():
        fail("PROJECT_MISSING", str(project), "--project needs a Unity project with an Assets folder")
    if not 1 <= args.limit <= 60:
        fail("LIMIT_RANGE", "--limit", "Choose 1 to 60 previews")
    path = Path(args.analysis).expanduser().resolve()
    analysis = _analysis(path)
    source = Path(args.source).expanduser().resolve()
    editor = declared_editor(args.editor_path) if args.editor_path else find_editor()
    if not editor:
        return dict(status="blocked", reason=missing_editor()), 3
    output = new_output(args.output, [source, path, project])
    with Package(source) as package:
        scan = Scan(package, RemoteFiles(args.remote or _remote_of(analysis)))
        scan.inventory()
        if not scan.unity_marked():
            scan.cocos()
        try:
            document = render(project, package_skeletons(scan), output, editor=editor, limit=args.limit)
        except ShotError as error:
            return dict(status="blocked", reason=dict(code=error.code, message=error.message), log=error.where), 3
    Draft202012Validator(ANIMATIONS_DOCUMENT).validate(document)
    target = output / "animations.json"
    _write(target, json.dumps(document, ensure_ascii=False, indent=1) + "\n")
    return dict(status=document["status"], animations=str(target), previews=len(document["items"]), totals=document["totals"],
                bytes=sum(row["bytes"] for row in document["items"]), coverage=document["coverage"], followUps=document["followUps"],
                timings=document["timings"]), {"ok": 0, "partial": 1, "not_checked": 3}[document["status"]]


def _remote_of(analysis):
    """The remote files the package analysis was made with, where they still exist."""
    return [row["path"] for row in ((analysis.get("sizes") or {}).get("remote") or {}).get("sources") or [] if Path(row["path"]).exists()]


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
        analysis = _analysis(path)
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
    gameplay, extracted = None, getattr(args, "gameplay", None)
    if not extracted and analysis and analysis.get("sections", {}).get("gameplay", {}).get("path"):
        extracted = inputs[0].parent / analysis["sections"]["gameplay"]["path"]
    if extracted or getattr(args, "judgments", None) or getattr(args, "animations", None):
        from .judgments import load_gameplay

        gameplay = load_gameplay(extracted, getattr(args, "judgments", None), analysis, getattr(args, "animations", None))
        inputs += gameplay["inputs"]
    if not inputs:
        fail("REPORT_INPUT_REQUIRED", "--analysis", "Give --analysis, --evidence, --captures, --gameplay or several of them")
    output = new_output(args.output, list(dict.fromkeys(inputs)))
    extracted = bool(gameplay and gameplay["evidence"])
    if analysis and captures:
        analysis = merge_captures(analysis, captures, output)
    if analysis and extracted:
        analysis = merge_gameplay(analysis, gameplay, output)
    if analysis and (captures or extracted):
        Draft202012Validator(DOCUMENT).validate(analysis)
        (output / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                                              newline="\n")
    paths = write(output, analysis, evidence, captures, gameplay)
    status = analysis["status"] if analysis else "ok"
    status = status if status in ("ok", "partial") else "partial"
    result = dict(status=status, report=paths["index"], zip=paths["zip"], markdown=paths["markdown"],
                  sections=dict(analysis=bool(analysis), evidence=bool(evidence), captures=bool(captures), gameplay=extracted,
                                judgments=bool(gameplay and gameplay["judgments"]), animations=bool(gameplay and gameplay["animations"])))
    if analysis and (captures or extracted):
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


def merge_gameplay(analysis, gameplay, output):
    """analysis with sections.gameplay holding the status, headline counts and the path of the gameplay evidence."""
    import os

    evidence = gameplay["evidence"]
    path = os.path.relpath(evidence["_path"], output).replace(os.sep, "/")
    row = dict(status=evidence["status"], path=path, summary=dict(
        texts=evidence["texts"]["total"] + evidence["texts"]["code"], systems=len(evidence["terms"]),
        configs=len(evidence["configs"]["tables"]), products=evidence["products"].get("total", len(evidence["products"]["items"])),
        judgments=bool(gameplay["judgments"])))
    merged = dict(analysis, sections=dict(analysis.get("sections", {}), gameplay=row))
    text = next((item for item in analysis["scale"] if item["id"] == "text"), None)
    if text and (text.get("reason") or {}).get("code") == "UNITY_OBJECT_CONTENT_NOT_READ" and evidence["texts"]["total"]:
        # The scan reads no Unity object contents; the evidence has counted the texts since.
        count = {key: value for key, value in text.items() if key != "reason"}
        count.update(count=evidence["texts"]["total"], basis="estimate" if any(
            item["item"].startswith("界面文字") for item in evidence["coverage"]) else "exact", confidence="medium",
            method="Prefab 和场景里有文字的文字组件")
        merged["scale"] = [count if item is text else item for item in analysis["scale"]]
        merged["coverage"] = [item for item in analysis.get("coverage", []) if item["item"] != text["label"]]
    return merged
