"""Unity project -> macOS Player that can be tested in the background: copy, build, package, startup smoke, test suite.

The project itself is only read. Everything that needs a change, from the viewport runtime to the scripting backend,
happens in the copy below the run directory. Without a suite the flow proves that the Player starts, and says so.
"""

import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

from grea import __version__
from grea.contracts.flow import EXIT, REPORT
from grea.contracts.qa_progression import MANIFEST, from_folder
from grea.development import qa_starter
from grea.development.build_player import METHOD, product_name, project_state, scenes
from grea.development.context import inspect
from grea.development.viewport import size
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, sha
from grea.kernel.output_limits import digest_file
from grea.kernel.unity_version import PROJECT_VERSION_ERROR, version_message

from .background import launch
from .editors import EDITOR_VERSION, Missing, declared_editor, find_editor, log_failure, missing_editor
from .flow_runner import Flow, Outcome, Step, blocked_result, issue, receipt_failure

NAME = "to-player"
STEPS = ("copy", "build", "package", "smoke", "suite")
VIEWPORT = "750x1334"
SMOKE_SECONDS = 30
TEST_BUILD = "发布构建：这是后台测试用的 Mono 包，画面尺寸是模拟的，不能拿去发布"
NO_SUITE = ["玩法：没有提供测试清单，只确认了 Player 能启动、能出画面", "画面内容是否正确", TEST_BUILD]
WITH_SUITE = ["测试清单没有覆盖的玩法", "画面内容是否正确", TEST_BUILD]
WITH_STARTER = ["玩法：自动生成的第一段只看启动后的界面，没有点任何按钮", "画面内容是否正确", TEST_BUILD]
STARTER = "first-suite"


def supported():
    return sys.platform == "darwin"


# -- steps -------------------------------------------------------------------------------------------------------


def data_of(receipt):
    """The command's own result when it finished its work, else None."""
    result = receipt.get("result")
    data = result.get("data") if isinstance(result, dict) else None
    return data if isinstance(data, dict) and receipt.get("exit_code") in (0, 1) else None


def editor_failure(receipt, logs, fallback):
    """A failed Editor step, named by its newest log when that proves the cause."""
    for log in sorted((path for path in logs if path.is_file()), key=lambda path: path.stat().st_mtime, reverse=True):
        if known := log_failure(log.read_text(encoding="utf-8", errors="replace")):
            return Outcome("error", failure=known, retry=known["code"] == "PACKAGE_DOWNLOAD")
    return Outcome("error", failure=receipt_failure(receipt, fallback))


def state_digest(project):
    """Tells within a second or two whether even a very large project was changed; its content is hashed by the copy step."""
    return sha(encoded(project_state(project)))


CHANGED = ("SOURCE_CHANGED", "工程在本次流程开始后被改动。要构建改动后的工程，请用新的输出目录重新开始。")


def project_unchanged(flow):
    return None if state_digest(flow.request["project"]) == flow.source["stateSha256"] else issue(*CHANGED)


def copy_command(flow, directory):
    return ["build", "player-copy", "--project", flow.request["project"], "--output", directory / "output",
            "--editor-path", flow.setting("editor")]


def copy_judge(receipt, flow, directory):
    output = directory / "output"
    data = data_of(receipt)
    if data is None:
        return editor_failure(receipt, [output / "open.log"], "PLAYER_COPY_FAILED")
    if changed := project_unchanged(flow):
        return Outcome("error", failure=changed)
    follow_ups = []
    runner = data["changes"].get("stepRunner")
    if runner == "old":
        follow_ups.append(issue("STEP_RUNNER_OLD", "工程里的步骤执行器和这个 GREA 版本不同，测试用的是工程里的那一份。"
                                                   "用 grea qa steps-stage --replace 更新。"))
    if runner == "no-ugui":
        follow_ups.append(issue("STEP_RUNNER_NO_UGUI", "工程没有使用 uGUI，没有放入步骤执行器，不能运行步骤场景。"))
    if data["changes"]["monoInsteadOfIl2cpp"]:
        follow_ups.append(issue("TEST_BACKEND", "工程设置为 IL2CPP，测试包改用 Mono。只在 IL2CPP 下出现的问题要另外验证。"))
    return Outcome("ok", follow_ups=follow_ups, outputs=dict(
        copy=str(output), projectSha256=data["sourceSha256"], receipt=data["report"], receiptSha256=digest_file(Path(data["report"]))))


def build_command(flow, directory):
    argv = ["build", "player-build", "--copy", flow.outputs("copy")["copy"], "--output", directory / "output",
            "--editor-path", flow.setting("editor"), "--product-name", flow.request["product"]]
    for scene in flow.request["scenes"]:
        argv += ["--scene", scene]
    for method in flow.request["prepare"]:
        argv += ["--prepare-method", method]
    for symbol in flow.request["defines"]:
        argv += ["--define", symbol]
    return argv


def manifest_outputs(data, **more):
    return dict(manifest=data["manifest"], manifestSha256=data["manifestSha256"], **more)


def build_judge(receipt, flow, directory):
    data = data_of(receipt)
    if data is None:
        logs = [*(directory / "output").glob("build-*/apply.log"), *(directory / "output").glob("prepare-*.log")]
        return editor_failure(receipt, logs, "BUILD_FAILED")
    errors = data["buildErrors"]
    if not errors["count"]:
        return Outcome("ok", outputs=manifest_outputs(data))
    return Outcome("partial", outputs=manifest_outputs(data), failure=issue(
        "BUILD_ERRORS", "Unity 构建出了 Player，但过程中记录了错误，包里可能缺内容：" + (errors["messages"] or ["见构建日志"])[0][:400],
        count=errors["count"], details=errors["messages"][:10]))


def package_command(flow, directory):
    built = flow.outputs("build")
    return ["build", "player-package", "--manifest", built["manifest"], "--expected-manifest", built["manifestSha256"],
            "--output", directory / "output", "--viewport", flow.request["viewport"]]


def package_judge(receipt, flow, directory):
    data = data_of(receipt)
    if data is None:
        return Outcome("error", failure=receipt_failure(receipt, "PACKAGE_FAILED"))
    return Outcome("ok", outputs=manifest_outputs(data, player=data["player"]))


def smoke_command(flow, directory):
    packed = flow.outputs("package")
    return ["build", "player-smoke", "--manifest", packed["manifest"], "--expected-manifest", packed["manifestSha256"],
            "--output", directory / "output", "--viewport", flow.request["viewport"], "--duration", SMOKE_SECONDS]


def smoke_judge(receipt, flow, directory):
    data = data_of(receipt)
    if data is None:
        return Outcome("error", failure=receipt_failure(receipt, "SMOKE_FAILED"))
    findings = {row["code"]: row for row in data["findings"]}
    outputs = dict(report=data["report"], log=data["log"])
    facts = {"启动观察（秒）": round(data["seconds"]), "异常": data["exceptions"]}
    if data.get("outline"):
        outputs.update(outline=data["outline"], home=data["home"])
    if data["screen"]:
        outputs["screen"] = facts["截图"] = data["screen"]["path"]
    follow_ups = []
    if data["missingScripts"]:
        follow_ups.append(issue("MISSING_SCRIPTS", "日志里有对象引用了不存在的脚本。", count=data["missingScripts"]))
    failure, status = None, "ok"
    if data["screen"] and data["screen"]["plainColor"]:
        plain = issue("SCREEN_PLAIN", "启动后画面是单一颜色，不能确认游戏画出了内容。可能还在加载、连不上服务器，或启动场景本来是空的；请看截图和日志。")
        if flow.request["suite"]:  # The suite starts the servers and shows more than this picture.
            follow_ups.append(plain)
        else:
            failure, status = plain, "partial"
    # A Player that ends by itself or draws nothing cannot be tested further; exceptions leave it usable.
    for code, message, result in (("PLAYER_EXCEPTIONS", "启动时出现异常：", "partial"),
                                  ("PLAYER_SOURCE_ERRORS", "转换出的游戏代码启动时出错：", "partial"),
                                  ("PLAYER_VIEWPORT", "截图尺寸不对：", "partial"),
                                  ("PLAYER_NO_PICTURE", "Player 没有画出画面：", "error"),
                                  ("PLAYER_EXITED", "Player 启动后自己退出了：", "error")):
        if code in findings:
            status = result
            failure = issue(code, message + findings[code]["message"], count=findings[code].get("count"))
    if flow.request.get("starter") and status != "error":
        seen = qa_starter.outline(data.get("outline"))
        if seen is None:
            return Outcome("error", outputs=outputs, facts=facts, follow_ups=follow_ups, failure=issue(
                "STARTER_NO_SCREEN", "启动后没有读到 uGUI 界面，不能生成第一段测试。看启动截图和日志：可能还在加载、"
                "工程自己的步骤执行器没有编译进来（用 --define），或界面不是 uGUI。"))
        made = qa_starter.write(flow.root / STARTER, seen, flow.outputs("package")["player"], flow.request["viewport"], data["home"])
        facts["第一段测试"] = made["suite"]
        if made["buttons"]:
            facts["启动后能点的按钮"] = "、".join(made["buttons"])
    return Outcome(status, outputs=outputs, facts=facts, follow_ups=follow_ups, failure=failure)


def suite_document(path, player="/Player.app"):
    """The user's suite; its Player is replaced by the one this run builds. None keeps the one it names."""
    raw = read(path)
    document = load(raw)
    if player and isinstance(document, dict) and isinstance(document.get("runner"), dict):
        document["runner"]["app"] = player
    error = next(Draft202012Validator(MANIFEST).iter_errors(document), None)
    if error:  # The value itself may be a credential in runner.env.
        fail("SUITE_INVALID", ".".join(map(str, error.absolute_path)) or "$", f"测试清单的字段不符合格式（{error.validator}）。")
    from_folder(document, Path(path).resolve().parent)
    scenarios = sorted({row["scenario"] for case in document["cases"] for row in (case, case.get("cold")) if row})
    identity = [raw.decode("utf-8"), *(sha(read(Path(scenario))) for scenario in scenarios)]
    return document, sha(encoded(identity))


def suite_path(flow):
    return flow.root / STARTER / qa_starter.SUITE if flow.request.get("starter") else Path(flow.request["suite"])


def suite_command(flow, directory):
    document, _ = suite_document(suite_path(flow))
    document["runner"]["app"] = flow.outputs("package")["player"]
    document["runner"].setdefault("env", {}).setdefault("GREA_VIEWPORT", flow.request["viewport"])
    (directory / "suite.json").write_bytes(encoded(document))
    return ["qa", "progression-suite", "--manifest", directory / "suite.json", "--output", directory / "output"]


def suite_judge(receipt, flow, directory):
    result = receipt.get("result") if isinstance(receipt.get("result"), dict) else {}
    data = result.get("data")
    unchecked = isinstance(data, dict) and data.get("status") == "not_checked"
    if not unchecked and (not isinstance(data, dict) or "counts" not in data):  # A suite with failed cases also exits with an error.
        return Outcome("error", failure=receipt_failure(receipt, "SUITE_NOT_RUN"))
    passed, total = data.get("counts", {}).get("passed", 0), sum(data.get("counts", {}).values())
    # The last step repeats the Player: the product is complete only after every step.
    outputs = dict(player=flow.outputs("package")["player"], **{key: data[key] for key in ("report", "summary") if key in data})
    if unchecked or not total:  # The command worked, but nothing was tested: neither a pass nor a failed command.
        return Outcome("partial", outputs=outputs, facts={"测试": "没有检查"}, failure=issue(
            "SUITE_NOT_CHECKED", "测试清单没有检查到任何内容，不能算通过。请看测试结果。"))
    follow_ups = []
    if data.get("textIssues"):
        follow_ups.append(issue("SUITE_TEXTS", "测试中出现了玩家不该看到的文字，见测试结果。", count=data["textIssues"]))
    if data.get("textAudit") in ("not_checked", "partly_checked"):
        follow_ups.append(issue("SUITE_TEXTS_NOT_CHECKED", "清单要求检查界面文字，但" + (
            "没有读到任何文字，等于没有检查。" if data["textAudit"] == "not_checked" else "部分用例没有文字可查，逐条列在测试结果里。")))
    if data.get("serverNotConfirmed"):
        follow_ups.append(issue("SUITE_SERVER_NOT_CONFIRMED", "不能确认测试连的是这次启动的服务器，见测试结果。", count=data["serverNotConfirmed"]))
    if data["status"] == "passed":
        return Outcome("ok", outputs=outputs, follow_ups=follow_ups, facts={"测试": f"{passed}/{total} 通过"})
    return Outcome("partial", outputs=outputs, follow_ups=follow_ups, facts={"测试": f"{passed}/{total} 通过"}, failure=issue(
        "SUITE_FAILED", "测试清单没有全部通过，原因见 " + data["summary"], count=total - passed, details=data["counts"]))


def verified(outputs):
    return {outputs["manifest"]: outputs["manifestSha256"]}


def steps(document):
    rows = [
        Step("copy", copy_command, copy_judge, attempts=3, recheck=project_unchanged,
             inputs=lambda flow: dict(projectStateSha256=flow.source["stateSha256"], editor=flow.setting("editor")),
             verify=lambda outputs: {outputs["receipt"]: outputs["receiptSha256"]}),
        Step("build", build_command, build_judge, verify=verified,
             inputs=lambda flow: dict(copySha256=flow.outputs("copy")["receiptSha256"], scenes=flow.request["scenes"],
                                      prepare=flow.request["prepare"], defines=flow.request["defines"], product=flow.request["product"], editor=flow.setting("editor"))),
        Step("package", package_command, package_judge, verify=verified,
             inputs=lambda flow: dict(manifestSha256=flow.outputs("build")["manifestSha256"], viewport=flow.request["viewport"])),
        Step("smoke", smoke_command, smoke_judge,
             inputs=lambda flow: dict(manifestSha256=flow.outputs("package")["manifestSha256"])),
    ]
    if document["request"]["suite"] or document["request"].get("starter"):
        rows.append(Step("suite", suite_command, suite_judge, inputs=lambda flow: dict(
            manifestSha256=flow.outputs("package")["manifestSha256"],
            suiteSha256=suite_document(suite_path(flow))[1])))
    return rows


# -- command -----------------------------------------------------------------------------------------------------


def prepare(args, project, output):
    if output == project or output.is_relative_to(project) or project.is_relative_to(output):
        fail("FLOW_OUTPUT_OVERLAP", output, "输出目录不能和工程重叠，请放到工程目录之外。")
    if output.exists():
        fail("FLOW_OUTPUT_EXISTS", output, "输出目录已存在。继续上次的流程用 run-resume，重新开始请换一个新目录。")
    size(args.viewport)
    if wrong := [method for method in args.prepare_method if not METHOD.fullmatch(method)]:
        fail("PREPARE_METHOD", wrong[0], "应为“命名空间.类名.方法名”，指向工程里的静态 Editor 方法。")
    if wrong := [symbol for symbol in args.define if not re.fullmatch(r"[A-Za-z_]\w*", symbol, re.ASCII)]:
        fail("BUILD_DEFINES", wrong[0], "应为一个编译符号，只含字母、数字和下划线。")
    inferred = []
    if not supported():
        raise Missing(issue("PLATFORM_UNSUPPORTED", "后台测试用的 Player 目前只能在 macOS 上构建和运行。"), inferred)
    if not (project / "ProjectSettings/ProjectVersion.txt").is_file() or not (project / "Assets").is_dir():
        raise Missing(issue("PROJECT_UNKNOWN", "这不是 Unity 工程目录。原包请先用 workflow to-project 转成工程。"), inferred)
    version = inspect(project)["editorVersion"]
    if version != EDITOR_VERSION:
        raise Missing(issue(PROJECT_VERSION_ERROR, version_message(version)), inferred)
    inferred.append(dict(name="Unity 版本", value=version, basis="evidence", evidence=["ProjectSettings/ProjectVersion.txt"]))
    if args.scene:
        chosen = list(dict.fromkeys(args.scene))
        if absent := [path for path in chosen if not path.startswith("Assets/") or not (project / path).is_file()]:
            fail("SCENE_MISSING", absent[0], "工程里没有这个场景。路径从 Assets/ 开始写。")
        inferred.append(dict(name="场景", value=chosen, basis="declared"))
    else:
        chosen, place, candidates = scenes(project)
        if not chosen:
            raise Missing(issue("SCENE_UNCLEAR", "构建设置里没有启用的场景，也不能确定启动场景。用 --scene 指定。" if candidates
                                else "工程里没有场景。", details=candidates[:20] or None), inferred)
        inferred.append(dict(name="场景", value=chosen, basis="evidence", evidence=[place]))
    suite = None
    if args.suite:
        suite = str(Path(args.suite).expanduser().resolve())
        planned_suite, _ = suite_document(Path(suite))
        if "save" not in planned_suite["runner"]:  # The suite step would refuse this, but only after the build.
            for value in planned_suite["profiles"].values():
                folder = Path(value["template"] if isinstance(value, dict) else value).resolve()
                if output == folder or output.is_relative_to(folder):
                    fail("FLOW_OUTPUT_OVERLAP", output, f"输出目录不能放在清单的 profiles 目录里：{folder}")
    editor, basis = (declared_editor(args.editor_path), "declared") if args.editor_path else (find_editor(), "installed")
    if not editor:
        raise Missing(missing_editor(), inferred)
    inferred.append(dict(name="editor", value=editor, basis=basis))
    return dict(flow=NAME, source=dict(stateSha256=state_digest(project), editorVersion=version), inferred=inferred,
                request=dict(project=str(project), scenes=chosen, viewport=args.viewport, product=product_name(project),
                             suite=suite, starter=args.starter, editor=editor, prepare=args.prepare_method, defines=args.define),
                notVerified=WITH_SUITE if suite else WITH_STARTER if args.starter else NO_SUITE)


def planned(document, output):
    """The commands of a run, with values that only an earlier step can produce named in brackets."""
    request, place = document["request"], lambda number, name: str(output / f"steps/{number:02d}-{name}/attempt-1/output")
    rows = [
        ("copy", ["player-copy", "--project", request["project"], "--output", place(2, "copy"), "--editor-path", request["editor"]]),
        ("build", ["player-build", "--copy", place(2, "copy"), "--output", place(3, "build"), "--editor-path", request["editor"],
                   "--product-name", request["product"], *(word for scene in request["scenes"] for word in ("--scene", scene)),
                   *(word for method in request["prepare"] for word in ("--prepare-method", method)),
                   *(word for symbol in request["defines"] for word in ("--define", symbol))]),
        ("package", ["player-package", "--manifest", place(3, "build") + "/<构建目录>/artifact-manifest.json",
                     "--expected-manifest", "<build 产生>", "--output", place(4, "package"), "--viewport", request["viewport"]]),
        ("smoke", ["player-smoke", "--manifest", place(4, "package") + "/artifact-manifest.json", "--expected-manifest",
                   "<package 产生>", "--output", place(5, "smoke"), "--viewport", request["viewport"], "--duration", str(SMOKE_SECONDS)]),
    ]
    result = [dict(id=name, status="planned", attempts=0, command=["grea", "build", *words]) for name, words in rows]
    if request["suite"] or request["starter"]:
        folder = output / "steps/06-suite/attempt-1"
        result.append(dict(id="suite", status="planned", attempts=0, command=[
            "grea", "qa", "progression-suite", "--manifest", str(folder / "suite.json"), "--output", str(folder / "output")]))
    return result


def blocked(reason, **options):
    return blocked_result(NAME, NO_SUITE, reason, **options)


def run(args):
    project = Path(args.project).expanduser().resolve()
    output = Path(args.output).expanduser().absolute()
    output = output.parent.resolve() / output.name
    try:
        document = prepare(args, project, output)
    except Missing as missing:
        return blocked(missing.reason, inferred=missing.inferred, dry_run=args.dry_run)
    if args.dry_run:
        return dict(contract=REPORT, flow=NAME, status="ok", greaVersion=__version__, run=str(output), dryRun=True,
                    product=dict(complete=False, path=None), inferred=document["inferred"], steps=planned(document, output),
                    followUps=[], notVerified=document["notVerified"], next=None), EXIT["ok"]
    flow = Flow.create(output, document, steps(document))
    if args.detach:
        return launch(flow), EXIT["ok"]
    return flow.run()
