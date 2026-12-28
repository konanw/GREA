"""The steps of ``to-project`` for a LayaAir 2.x game: convert everything into one project, let Unity build it, check it."""

from grea.recovery.sources.containers import fingerprint

from .flow_runner import Outcome, Step, issue
from .unity_minigame import development_failure, document

STEPS = ("convert", "import", "check")
NOT_VERIFIED = ["画面是否与原版一致", "玩法与业务逻辑：LayaAir 的脚本没有转换", "目标平台的构建和运行"]
PARTS = {"interface": "界面", "world": "三维内容", "loose": "图片、声音、Spine 和配置"}


def convert_command(flow, directory):
    remote = [part for path in flow.request["remote"] for part in ("--remote", path)]
    return ["source", "convert-laya-game", "--source", flow.request["source"], "--output", directory / "output", *remote]


def convert_judge(receipt, flow, directory):
    path = directory / "output/conversion.json"
    if receipt.get("exit_code") not in (0, 1) or not path.is_file():
        return Outcome("error", failure=development_failure(receipt, "LAYA_CONVERSION_FAILED"))
    report, follow_ups = document(path), []
    parts, source = report["parts"], report["source"]
    for name, part in parts.items():
        if gaps := {row["code"]: row["count"] for row in part["gaps"]}:
            follow_ups.append(issue(f"{name.upper()}_GAPS", f"{PARTS[name]}里没有转换或需要人工处理的内容，名单见 UnityProject/Analysis。", count=sum(gaps.values()), details=gaps))
    if skipped := source["skipped"]:
        follow_ups.append(issue("PACKAGE_FILES_SKIPPED", "这些文件的路径不安全或读不出，没有放进来源。", count=len(skipped), details=dict(files=skipped[:20])))
    if older := source["olderVersions"]:
        follow_ups.append(issue("OLDER_DOWNLOADS", "下载里有同一文件的多个版本，用的是最新的。", count=older))
    follow_ups.append(issue("SCRIPTS_NOT_CONVERTED", "玩法代码没有转换，界面的打开、数据和按钮需要在开发阶段接入。"))
    counts = {name: part["counts"] for name, part in parts.items()}
    interface, world, loose = (counts.get(name, {}) for name in PARTS)
    facts = {"来源文件": source["files"], "Prefab": interface.get("prefabs", 0) + world.get("prefabs", 0), "场景": world.get("scenes", 0),
             "图片": interface.get("sprites", 0) + world.get("textures", 0) + loose.get("pictures", 0) + loose.get("atlasPictures", 0), "动画": interface.get("animations", 0) + world.get("clips", 0)}
    return Outcome("ok", facts=facts, follow_ups=follow_ups, outputs=dict(project=report["project"], report=str(path), reportSha256=fingerprint(path)))


def import_command(flow, directory):
    return ["project", "import-laya-game", "--candidate", flow.outputs("convert")["project"], "--output", directory / "output", "--editor-path", flow.setting("editor")]


def import_judge(receipt, flow, directory):
    path = directory / "output/import.json"
    if not path.is_file():
        return Outcome("error", failure=development_failure(receipt, "IMPORT_NOT_STARTED"))
    report = document(path)
    if report["status"] == "failed":
        reason = report.get("reason") or dict(code="IMPORT_FAILED", message="Unity 导入没有完成。")
        return Outcome("error", retry=reason["code"] == "UNITY_IMPORT_FAILED" and "ackage" in reason["message"], failure=issue(reason["code"], reason["message"]))
    counts, outputs = report["counts"], dict(project=report["project"], report=str(path), reportSha256=fingerprint(path))
    facts = {"核对的 Prefab": counts["prefabs"], "核对的节点": counts["nodes"]}
    lost = counts["missingScripts"] + counts["missingReferences"]
    if report["status"] != "completed":
        return Outcome("partial", facts=facts, outputs=outputs, failure=issue("IMPORT_VERIFICATION", "工程已生成，但有对象没通过核对，名单见 import.json。", count=len(report["problems"]) or lost,
                                                                             details=dict(missingScripts=counts["missingScripts"], missingReferences=counts["missingReferences"])))
    return Outcome("ok", facts=facts, outputs=outputs)


def check_command(flow, directory):
    return ["asset", "check-conversion", "--project", flow.outputs("import")["project"], "--output", directory / "output"]


def steps(source_unchanged, remote_state, check_judge):
    """The steps; the three functions are shared with the Cocos route of ``to_project``."""
    def verified(outputs):
        return {outputs["report"]: outputs["reportSha256"]}

    return [
        Step("convert", convert_command, convert_judge, verify=verified, recheck=source_unchanged,
             inputs=lambda flow: dict(sourceSha256=flow.source["sha256"], remote=remote_state(flow.request["remote"]))),
        Step("import", import_command, import_judge, attempts=2, verify=verified,
             inputs=lambda flow: dict(conversionSha256=flow.outputs("convert")["reportSha256"], editor=flow.setting("editor"))),
        Step("check", check_command, check_judge, inputs=lambda flow: dict(importSha256=flow.outputs("import")["reportSha256"])),
    ]


def planned_commands(request, output, names):
    """The commands a run would execute."""
    folder = {name: output / f"steps/{number:02d}-{name}/attempt-1/output" for number, name in enumerate(names, 2)}
    remote = [part for path in request["remote"] for part in ("--remote", path)]
    return {
        "convert": ["grea", "source", "convert-laya-game", "--source", request["source"], "--output", str(folder["convert"]), *remote],
        "import": ["grea", "project", "import-laya-game", "--candidate", str(folder["convert"] / "UnityProject"), "--output", str(folder["import"]), "--editor-path", request["editor"] or "<Unity>"],
        "check": ["grea", "asset", "check-conversion", "--project", str(folder["import"] / "UnityProject"), "--output", str(folder["check"])]}
