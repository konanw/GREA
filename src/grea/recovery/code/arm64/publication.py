"""Verify and package immutable ARM64 recovery runs."""

from collections import defaultdict
import gzip
import re
import shutil

from grea.recovery.io import load, new_output, read, safe, sha, write_json
from grea.recovery.output_limits import digest_file

_FILE = re.compile(r"[a-zA-Z0-9_]+(?:\.cs)?")


def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        safe(path)
        if path.is_file():
            result[path.relative_to(root).as_posix()] = digest_file(path)
        elif not path.is_dir():
            raise ValueError(f"Unsupported recovery output entry: {path}")
    return result


def verified_run(root):
    root = safe(root)
    report_path = root / "recovery.json"
    report = load(read(report_path))
    required = {"manifestSha256", "binarySha256", "metadataSha256", "namespace", "sourceFiles",
                "sourceTreeSha256", "methodsLedgerSha256", "selectedMethods", "generatedMethods"}
    if (not isinstance(report, dict) or not required <= report.keys() or report.get("schemaVersion") != 1
            or report.get("profile") != "il2cpp-arm64-v29" or report.get("methodsLedger") != "methods.jsonl"):
        raise ValueError("Expected an ARM64 scalar recovery output directory")
    ledger = safe(root / "methods.jsonl")
    if digest_file(ledger) != report["methodsLedgerSha256"]:
        raise ValueError("Method ledger differs from recovery receipt")
    globals_receipt = report.get("globalAddresses")
    if globals_receipt is not None:
        if (not isinstance(globals_receipt, dict) or globals_receipt.get("ledger") != "global-addresses.jsonl"
                or digest_file(safe(root / globals_receipt["ledger"])) != globals_receipt.get("sha256")):
            raise ValueError("Global address ledger differs from recovery receipt")
    sources = safe(root / "Sources")
    identities = {}
    assemblies = defaultdict(list)
    for path in sorted(sources.rglob("*")):
        safe(path)
        if path.is_dir():
            if path.parent != sources or not _FILE.fullmatch(path.name) or path.suffix:
                raise ValueError(f"Unexpected assembly directory: {path}")
            continue
        if (path.parent.parent != sources or not _FILE.fullmatch(path.name) or path.suffix != ".cs"):
            raise ValueError(f"Unexpected recovery source path: {path}")
        content = read(path)
        identities[path.relative_to(root).as_posix()] = sha(content)
        assemblies[path.parent.name].append(content)
    tree = sha("".join(f"{path}\0{identities[path]}\n" for path in sorted(identities)).encode())
    if len(identities) != report["sourceFiles"] or tree != report["sourceTreeSha256"]:
        raise ValueError("Source tree differs from recovery receipt")
    bundles = {name + ".cs": b"".join(files) for name, files in assemblies.items()}
    return report, ledger, bundles


def publish(run, output, *, compare=None):
    run = safe(run)
    report, ledger, bundles = verified_run(run)
    inputs = [run]
    reproducibility = None
    if compare is not None:
        compare = safe(compare)
        if run == compare or run.is_relative_to(compare) or compare.is_relative_to(run):
            raise ValueError("Expected two independent recovery output directories")
        verified_run(compare)
        inputs.append(compare)
        first, second = inventory(run), inventory(compare)
        differences = sorted(path for path in first.keys() | second.keys() if first.get(path) != second.get(path))
        reproducibility = dict(status="different" if differences else "identical", matchingFiles=len(first) -
                               sum(path in first for path in differences),
                               selectedMethods=report["selectedMethods"], generatedMethods=report["generatedMethods"],
                               manifestSha256=report["manifestSha256"], sourceTreeSha256=report["sourceTreeSha256"],
                               methodsLedgerSha256=report["methodsLedgerSha256"])
        if differences:
            out = new_output(output, inputs)
            reproducibility.update(differentFiles=len(differences), examples=differences[:20])
            write_json(out / "reproducibility.json", reproducibility)
            return reproducibility
    out = new_output(output, inputs)
    source_dir = out / "Sources"
    source_dir.mkdir()
    for name, content in bundles.items():
        (source_dir / name).write_bytes(content)
    with ledger.open("rb") as stream, (out / "methods.jsonl.gz").open("wb") as target:
        with gzip.GzipFile(fileobj=target, filename="", mode="wb", compresslevel=6, mtime=0) as compressed:
            shutil.copyfileobj(stream, compressed)
    if "globalAddresses" in report:
        name = report["globalAddresses"]["ledger"]
        shutil.copyfile(run / name, out / name)
    if reproducibility:
        write_json(out / "reproducibility.json", reproducibility)
    manifest = dict(report, methodsLedger="methods.jsonl.gz", ledgerSha256=report["methodsLedgerSha256"],
                    bundles={name: sha(content) for name, content in bundles.items()})
    write_json(out / "generated.json", manifest)
    return dict(status="published", generatedMethods=report["generatedMethods"], bundles=len(bundles),
                ledgerSha256=report["methodsLedgerSha256"], report="generated.json",
                reproducibility=reproducibility)
