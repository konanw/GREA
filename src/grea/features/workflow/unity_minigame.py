"""The steps of ``to-project`` for a Unity or Tuanjie mini game.

Prepare the packages and downloads, convert them, open the project in the target Editor, run the health check and write one
report of what was recovered. Every step is a public command; a step that loses a part names it and goes on.

A run is complete when everything that was given was read: every bundle, the fields of every script component, and every
Prefab loads and Unity can use every other asset. Otherwise it is partial. What was not given, and what no conversion restores, is follow-up work.
"""

from grea.kernel.io import load, read
from grea.recovery.sources.containers import fingerprint

from ..source.unity_minigame_report import main_reason, unusable_text
from .flow_runner import Outcome, Step, issue, receipt_failure

STEPS = ("prepare", "convert", "import", "check", "report")
NOT_VERIFIED = ["画面是否与原版一致：只抽查渲染了 Prefab，没有对照", "玩法与业务逻辑：C# 方法体没有恢复", "目标平台的构建和运行"]
MAX_DOCUMENT = 512 * 1024 * 1024


def data_of(receipt):
    return (receipt.get("result") or {}).get("data") or {}


def document(path):
    return load(read(path, max_bytes=MAX_DOCUMENT), max_nodes=64_000_000)


def development_failure(receipt, fallback):
    """The error a development command names in its result, or the one of the command layer."""
    rows = (receipt.get("result") or {}).get("diagnostics") or []
    if rows and isinstance(rows[0], dict) and rows[0].get("code"):
        return issue(rows[0]["code"], str(rows[0].get("message") or "命令没有完成。"))
    return receipt_failure(receipt, fallback)


# -- prepare ---------------------------------------------------------------------------------------------------------


def prepare_command(flow, directory):
    remote = [part for path in flow.request["remote"] for part in ("--remote", path)]
    return ["source", "prepare-unity-minigame", "--source", flow.request["source"], "--output", directory / "output", *remote]


def prepare_judge(receipt, flow, directory):
    path = directory / "output/prepared.json"
    if receipt.get("exit_code") not in (0, 1) or not path.is_file():
        return Outcome("error", failure=development_failure(receipt, "UNITY_PREPARE_FAILED"))
    report, follow_ups = document(path), []
    edition = "团结引擎" if report["edition"] == "tuanjie" else "Unity"
    facts = {"来源": f"{edition} {report['unityVersion']}", "资源包": len(report["bundles"])}
    if missing := report["missingTextures"]:
        follow_ups.append(issue("TEXTURES_NOT_GIVEN", "这些贴图在服务器上，给出的下载里没有，工程里用灰色占位图代替。名单见恢复报告。", count=len(missing)))
    if absent := report["absentFiles"]:
        follow_ups.append(issue("BUNDLES_NOT_GIVEN", "其他文件引用了这些资源包，给出的下载里没有，工程里也不会有它们的内容。名单见恢复报告。",
                                count=len(absent)))
    if report["fields"]["status"] != "ok":
        follow_ups.append(issue("SCRIPT_FIELDS_LIMITED", report["fields"]["reason"] + "游戏自己的脚本可能没有字段。"))
    failure = None
    if unreadable := report["unreadable"]:
        given = len(report["bundles"]) + len(unreadable)
        failure = issue("BUNDLES_UNREADABLE", f"给出 {given} 个资源包，读出 {given - len(unreadable)} 个。读不出的主要原因：{main_reason(unreadable)}。"
                        "名单见恢复报告旁的文件。", count=len(unreadable))
    return Outcome("partial" if failure else "ok", failure=failure, facts=facts, follow_ups=follow_ups, outputs=dict(
        prepared=str(path.parent), report=str(path), reportSha256=fingerprint(path), unityVersion=report["unityVersion"]))


# -- convert ---------------------------------------------------------------------------------------------------------


def convert_command(flow, directory):
    return ["source", "convert-unity-minigame", "--prepared", flow.outputs("prepare")["prepared"], "--output", directory / "output"]


def convert_judge(receipt, flow, directory):
    path = directory / "output/conversion.json"
    if receipt.get("exit_code") not in (0, 1) or not path.is_file():
        return Outcome("error", failure=development_failure(receipt, "UNITY_CONVERSION_FAILED"))
    report, follow_ups = document(path), []
    counts = report["assets"]
    if not any(counts.get(suffix) for suffix in (".prefab", ".unity", ".png", ".asset")):
        return Outcome("error", failure=issue("NOTHING_RECOVERED", "没有恢复出场景、Prefab 或图片。来源可能缺少主数据或资源包。"))
    failures = []
    if failed := [row for row in report["batches"] if row.get("reason")]:
        failures.append(issue("BATCHES_FAILED", "这些批次没有转换出来，其余批次已保留。", count=len(failed)))
    if left_out := sum(len(row.get("leftOut") or ()) for row in report["batches"]):
        failures.append(issue("BUNDLES_LEFT_OUT", "转换器读不了这些资源包，已跳过。原因见恢复报告。", count=left_out))
    if unread := report["components"]["unread"]:
        failures.append(issue("COMPONENTS_UNREAD", "这些脚本组件没有读出字段，工程里只有空的组件。原因见恢复报告。", count=unread))
    if fields_only := report["scripts"]["withFields"]:
        follow_ups.append(issue("SCRIPTS_FIELDS_ONLY", "这些脚本只有字段，没有方法体，不会执行任何逻辑。", count=fields_only))
    if gaps := report["shaderGaps"]:
        follow_ups.append(issue("SHADERS_NOT_RECOVERED", "这些 Shader 没有恢复成可编辑的形式，来源用 URP 时多数是它自带的内部 Shader。名单和原因见恢复报告。", count=len(gaps)))
    facts = {"Prefab": counts.get(".prefab", 0), "场景": counts.get(".unity", 0),
             "图片": sum(counts.get(suffix, 0) for suffix in (".png", ".tga", ".jpg", ".bmp"))}
    return Outcome("partial" if failures else "ok", failure=failures[0] if failures else None, facts=facts, follow_ups=[*failures[1:], *follow_ups],
                   outputs=dict(project=report["project"], report=str(path), reportSha256=fingerprint(path)))


# -- import ----------------------------------------------------------------------------------------------------------


def import_command(flow, directory):
    return ["project", "import-unity-minigame", "--candidate", flow.outputs("convert")["project"], "--output", directory / "output",
            "--editor-path", flow.setting("editor")]


def import_judge(receipt, flow, directory):
    path = directory / "output/import.json"
    if not path.is_file():
        return Outcome("error", failure=development_failure(receipt, "IMPORT_NOT_STARTED"))
    report, follow_ups = document(path), []
    if report["status"] != "completed":
        reason = report.get("reason") or dict(code="IMPORT_FAILED", message="Unity 导入没有完成。")
        return Outcome("error", retry=reason["code"] == "IMPORT_FAILED" and "ackage" in reason["message"], failure=issue(reason["code"], reason["message"]))
    counts = report["counts"]
    if missing := counts["missingScripts"]:
        follow_ups.append(issue("SCRIPTS_MISSING", "这些组件没有对应的脚本。缺哪些脚本见恢复报告。", count=missing))
    if left_out := report["scriptsLeftOut"]:
        follow_ups.append(issue("SCRIPTS_NOT_COMPILED", "这些生成的脚本不能编译，已移出工程。名单见恢复报告。", count=len(left_out)))
    if errors := report["shaderErrors"]:
        follow_ups.append(issue("SHADERS_WITH_ERRORS", "这些 Shader 不能编译，使用它们的材质会显示异常。名单和原因见恢复报告。", count=len(errors)))
    if report["pipeline"]:
        follow_ups.append(issue("PIPELINE_DEFAULT", "来源使用 URP。工程里新建了默认管线资产，没有还原原来的参数。"))
    loaded = counts["prefabs"] - len(report["unloadablePrefabs"])
    outputs = dict(project=report["project"], report=str(path), reportSha256=fingerprint(path))
    facts = {"能加载的 Prefab": f"{loaded}/{counts['prefabs']}", "缺脚本的组件": f"{missing}/{counts['components']}"}
    failures = []
    if report["unloadablePrefabs"]:
        failures.append(issue("PREFABS_NOT_LOADED", "工程已生成，但有 Prefab 加载不了。名单见恢复报告。", count=len(report["unloadablePrefabs"])))
    if unusable := report.get("unusableAssets"):
        failures.append(issue("ASSETS_NOT_USABLE", "工程已生成，但" + unusable_text(unusable) + "名单见恢复报告。", count=len(unusable)))
    return Outcome("partial" if failures else "ok", facts=facts, outputs=outputs, failure=failures[0] if failures else None, follow_ups=[*failures[1:], *follow_ups])


# -- check and report ------------------------------------------------------------------------------------------------


def check_command(flow, directory):
    prepared = flow.outputs("prepare")
    bundles = load_bundles(prepared)
    return ["asset", "check-conversion", "--project", flow.outputs("import")["project"], "--source-version", plain_version(prepared["unityVersion"]),
            *(("--bundles", bundles) if bundles else ()), "--output", directory / "output"]


def load_bundles(prepared):
    from pathlib import Path

    folder = Path(prepared["prepared"]) / "bundles"
    return folder if folder.is_dir() and any(folder.iterdir()) else None


def plain_version(version):
    """The Unity version a Tuanjie version is based on; the health check compares Unity versions."""
    import re

    match = re.match(r"\d+\.\d+\.\d+", version)
    return (match[0] + "f1") if match and not re.fullmatch(r"\d+\.\d+\.\d+f\d+", version) else version


def report_command(flow, directory):
    argv = ["source", "report-unity-minigame", "--prepared", flow.outputs("prepare")["report"], "--conversion", flow.outputs("convert")["report"],
            "--output", directory / "output"]
    return [*argv, "--imported", flow.outputs("import")["report"]]


def report_judge(receipt, flow, directory):
    path = directory / "output/恢复报告.md"
    if receipt.get("exit_code") != 0 or not path.is_file():
        return Outcome("error", failure=development_failure(receipt, "REPORT_FAILED"))
    # The last step repeats the project path: the product is complete only after every step.
    return Outcome("ok", outputs=dict(project=flow.outputs("import")["project"], report=str(path), productFiles={"恢复报告": str(path)}))


def steps(source_unchanged, remote_state, check_judge):
    """The steps; the three functions are shared with the Cocos route of ``to_project``."""
    def verified(outputs):
        return {outputs["report"]: outputs["reportSha256"]}

    return [
        Step("prepare", prepare_command, prepare_judge, verify=verified, recheck=source_unchanged,
             inputs=lambda flow: dict(sourceSha256=flow.source["sha256"], remote=remote_state(flow.request["remote"]))),
        Step("convert", convert_command, convert_judge, verify=verified,
             inputs=lambda flow: dict(preparedSha256=flow.outputs("prepare")["reportSha256"])),
        Step("import", import_command, import_judge, attempts=2, verify=verified,
             inputs=lambda flow: dict(conversionSha256=flow.outputs("convert")["reportSha256"], editor=flow.setting("editor"))),
        Step("check", check_command, check_judge, inputs=lambda flow: dict(importSha256=flow.outputs("import")["reportSha256"])),
        Step("report", report_command, report_judge, inputs=lambda flow: dict(importSha256=flow.outputs("import")["reportSha256"])),
    ]


def planned_commands(request, output, names):
    """The commands a run would execute; what only an earlier step knows is named in brackets."""
    folder = {name: output / f"steps/{number:02d}-{name}/attempt-1/output" for number, name in enumerate(names, 2)}
    remote = [part for path in request["remote"] for part in ("--remote", path)]
    project = str(folder["import"] / "UnityProject")
    return {
        "prepare": ["grea", "source", "prepare-unity-minigame", "--source", request["source"], "--output", str(folder["prepare"]), *remote],
        "convert": ["grea", "source", "convert-unity-minigame", "--prepared", str(folder["prepare"]), "--output", str(folder["convert"])],
        "import": ["grea", "project", "import-unity-minigame", "--candidate", "<convert 产生>", "--output", str(folder["import"]),
                   "--editor-path", request["editor"] or "<Unity>"],
        "check": ["grea", "asset", "check-conversion", "--project", project, "--source-version", "<prepare 读出>", "--output", str(folder["check"])],
        "report": ["grea", "source", "report-unity-minigame", "--prepared", str(folder["prepare"] / "prepared.json"), "--conversion",
                   str(folder["convert"] / "conversion.json"), "--imported", str(folder["import"] / "import.json"), "--output", str(folder["report"])]}
