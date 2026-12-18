"""Whether `source convert` produced its main product, and which work remains after it.

The product is the converted project. For a Cocos package it counts only when scenes and Prefabs were recovered for
every requested target and at least one resource came out; a Unity import requested with ``--native`` belongs to the
product too. The exit code states only this. The next steps the converter names, such as importing in Unity, are
follow-up work and do not lower the status.

The historical fields stay as they were: ``completed`` means the conversion ran to its end and kept its files, and
``status`` repeats the converter's ``workflowStatus``.
"""

from grea.recovery.editor.native_outcome import issue


def package_reason(completed, structured, projects, native=None):
    """Why a package conversion's product is incomplete, or None when it is complete."""
    if completed is not True:
        return issue("CONVERSION_INCOMPLETE", "转换没有完成。")
    structured = structured or {}
    if structured.get("status") != "partial":  # ``partial`` is the structured recovery's success value.
        reason = structured.get("reason") or "STRUCTURED_RECOVERY_SKIPPED"
        return issue(reason, "文件已保留，但没有恢复出场景和 Prefab：" + str(structured.get("message") or reason))
    if not projects or any(row.get("coverage", {}).get("nativeObjects") != "planned_native_import" for row in projects):
        return issue("STRUCTURED_RECOVERY_SKIPPED", "文件已保留，但有目标工程没有恢复出场景和 Prefab。")
    counts = structured.get("normalized", {})
    if not any(counts.get(name) for name in ("nodes", "spriteFrames", "fonts", "jsonAssets")):
        return issue("NOTHING_RECOVERED", "没有恢复出任何场景、Prefab、图片、字体或数据。来源可能不完整，例如缺少分包或远程资源。")
    return native_reason(native)


def native_reason(native):
    if native is not None and native.get("status") != "completed_native_stages":
        return issue("NATIVE_IMPORT_INCOMPLETE", "Unity 导入没有完成或有核对没通过，见 nativeExecution 的报告。")
    return None


def finish(summary, path, reason, workflow_status):
    """Add the product, its follow-up work and the exit code to one convert summary."""
    complete = reason is None
    summary["product"] = dict(complete=complete, path=str(path) if path else None)
    follow_ups = []
    if complete and isinstance(summary.get("nextAction"), dict):
        follow_ups.append(issue(summary["nextAction"]["code"], summary["nextAction"].get("message", "")))
    count = summary.get("diagnostics")
    count = len(count) if isinstance(count, list) else count
    if complete and count:
        follow_ups.append(issue("CONVERSION_DIAGNOSTICS", "来源里缺少、暂不支持或需要人工处理的内容，见报告。", count=count))
    summary["followUps"] = follow_ups
    if not complete:
        summary["reason"] = reason
    return summary, 0 if complete else 2 if workflow_status == "failed" else 1


def simple_reason(result, failed=("failed", "blocked")):
    """Routes without structured recovery: the converter's own completion and status."""
    if result.get("completed") is not True or result.get("workflowStatus", result.get("status")) in failed:
        return issue("CONVERSION_INCOMPLETE", "转换没有完成。")
    if result.get("resultKind") == "source-data-only":
        return issue("NO_PROJECT", "只解析了来源数据，没有生成工程。")
    return None
