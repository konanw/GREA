"""Whether a native Unity import produced its main product, and which work remains after it.

The product is the imported project: the Editor exited normally after finishing the import, no script failed to
compile and every check of the saved result passed. Two kinds of findings do not count against it and are listed as
follow-up work instead: content the source package itself lacks, which the conversion reports, and text measurements
that only a comparison with the original picture can settle.

``project native-import``, ``source convert --native`` and ``workflow to-project`` all use this one judgement.
"""

import gzip
import re
from collections import Counter

from grea.recovery.io import load, read

DOCUMENT_BYTES, DOCUMENT_NODES = 1024 * 1024 * 1024, 50_000_000
# Text measurements that need a comparison with the original picture. They do not affect whether the project opens.
# Every other unresolved finding counts as a failed check: the receipts' severity is derived from the code's name and
# marks a wrong Prefab reference as a warning too.
APPEARANCE = {"LABEL_LINE_METRICS_REQUIRE_REFERENCE", "BITMAP_QUAD_READBACK_MISMATCH", "NATIVE_TTF_LINEBOX_HEIGHT"}
# The combined readback of a large project exceeds the decoder limit; then every Prefab is verified on its own.
AGGREGATE_LIMIT = "NATIVE_AGGREGATE_READBACK_LIMIT"
DRAFT_META = re.compile(r"Assets/GreaSerializationDraft( \d+)?\.meta")
COMPILE_ERROR = re.compile(r": error CS\d+|Scripts have compiler errors")


def issue(code, message, **extra):
    return dict(code=code, message=message, **{key: value for key, value in extra.items() if value is not None})


def blockers(verification):
    """Blocking rows of the Editor verification; a large report keeps them in its compressed full copy."""
    summary = load(read(verification / "verification.json", max_bytes=DOCUMENT_BYTES), max_nodes=DOCUMENT_NODES)
    if "blockingDiagnostics" in summary:
        return summary["blockingDiagnostics"]
    if "verifiedPrefabSet" in summary:  # Written before the per-Prefab report listed its blocking rows.
        return [row for row in summary["diagnostics"] if row.get("code") != AGGREGATE_LIMIT]
    if "fullVerificationReport" not in summary:
        return summary["diagnostics"]
    with gzip.open(verification / summary["fullVerificationReport"]["path"], "rb") as stream:
        raw = stream.read(DOCUMENT_BYTES + 1)
    if len(raw) > DOCUMENT_BYTES:
        return [issue("VERIFICATION_REPORT_SIZE", "核对报告过大，没有逐项读取。")]
    return load(raw, max_nodes=DOCUMENT_NODES)["blockingDiagnostics"]


def source_gap(row):
    """Something the source package lacks or the converter could not express; the conversion reports these."""
    return row.get("code") == "SOURCE_GAPS" or row.get("origins") == ["source"]


def draft_folder(row):
    """A row about the importer's own scratch folder, which the Editor deletes when it quits."""
    return row.get("code") == "NATIVE_FILE_CHANGED" and bool(DRAFT_META.fullmatch(str(row.get("location"))))


def removed_draft(row, project):
    """The importer lists its own scratch folder and deletes it when the Editor quits, so it always reads as changed."""
    return draft_folder(row) and not (project / str(row.get("location"))).exists()


def not_failed(row):
    """A blocking row that this judgement does not count as a failed check, decided from the row alone.

    The Editor verification has no project path; there a draft folder that still exists cannot be told apart, and
    ``findings`` checks that it was really removed."""
    return draft_folder(row) or source_gap(row) or row.get("code") in APPEARANCE


def findings(verification, project, saved=None):
    """Split the verification's blocking rows into failed checks and follow-up work."""
    rows = [row for row in blockers(verification) if not removed_draft(row, project)
            and not (row.get("code") == AGGREGATE_LIMIT and saved)]
    failed = [row for row in rows if not source_gap(row) and row.get("code") not in APPEARANCE]
    looks = Counter(row["code"] for row in rows if row.get("code") in APPEARANCE)
    follow_ups = []
    if looks:
        follow_ups.append(issue("TEXT_APPEARANCE", "文字的行高或字形位置需要对照原版画面确认。",
                                count=sum(looks.values()), details=dict(looks.most_common())))
    if saved and saved["referencesVerified"] < saved["count"]:
        follow_ups.append(issue("PREFAB_REFERENCES", "这些 Prefab 的节点已核对，引用没有逐个核对。",
                                count=saved["count"] - saved["referencesVerified"]))
    return failed, follow_ups


def grouped(rows):
    """One entry per code with its count and first message, to keep a receipt small."""
    codes = Counter(str(row.get("code")) for row in rows)
    first = {}
    for row in rows:
        first.setdefault(str(row.get("code")), str(row.get("message"))[:400])
    return [issue(code, first[code], count=count) for code, count in codes.most_common()]


def compile_errors(text):
    return list(dict.fromkeys(line.strip() for line in text.splitlines() if COMPILE_ERROR.search(line)))


def judge(out, result):
    """Return ``complete``, the failed checks and the follow-up work of one finished native import."""
    progress = result.get("nativeProgress", {}).get("status")
    if result.get("processExitCode") != 0 or result.get("stopReason") or progress not in ("completed", "completed_partial"):
        return dict(complete=False, failures=[], followUps=[])
    log = out / str(result.get("redactedLog") or "")
    if not result.get("redactedLog") or not log.is_file():
        return dict(complete=False, followUps=[], failures=[issue(
            "NATIVE_LOG_MISSING", "没有 Unity 日志，无法确认脚本编译通过。")])
    errors = compile_errors(log.read_text(encoding="utf-8", errors="replace"))
    if errors:
        return dict(complete=False, followUps=[], failures=[issue(
            "NATIVE_SCRIPT_COMPILE_FAILED", "Unity 日志记录了脚本编译错误。", count=len(errors))])
    verification = out / "Verification"
    if not (verification / "verification.json").is_file():
        return dict(complete=False, followUps=[], failures=[issue("NATIVE_VERIFICATION_MISSING", "导入完成，但核对没有执行。")])
    failed, follow_ups = findings(verification, out / "UnityProject", result.get("verification", {}).get("verifiedPrefabSet"))
    return dict(complete=not failed, failures=grouped(failed), followUps=follow_ups)
