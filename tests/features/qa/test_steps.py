import json
import re
from pathlib import Path

import pytest

from grea.contracts.qa_steps import (
    AUTOPLAY_KEYS, CONDITION_KEYS, FLOW_KEYS, ORDER_STATUSES, PLATFORM_ERRORS, PLATFORM_OPERATIONS, PLATFORM_STATUSES, PLATFORM_WORDS,
    RULE_KEYS, SCENARIO_KEYS, STEP_KEYS)
from grea.development import qa_captures, qa_steps
from grea.kernel.errors import DevelopmentError

RUNTIME = Path(qa_steps.__file__).with_name("targets") / qa_steps.RUNTIME
AUTOPLAY = RUNTIME.with_name("GreaStepAutoplay.cs")
PLATFORM = Path(__file__).resolve().parents[3] / "tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts/Platform"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
    return path


def csharp_keys(name, runtime=RUNTIME):
    source = runtime.read_text(encoding="utf-8")
    block = re.search(name + r"\s*=\s*\{(.*?)\};", source, re.S).group(1)
    return tuple(re.findall(r'"([A-Za-z]+)"', block))


def test_core_keys_match_the_player_runtime():
    assert csharp_keys("CoreScenarioKeys") == SCENARIO_KEYS
    assert csharp_keys("CoreStepKeys") == STEP_KEYS
    assert csharp_keys("AutoplayKeys", AUTOPLAY) == AUTOPLAY_KEYS
    assert csharp_keys("RuleKeys", AUTOPLAY) == RULE_KEYS
    assert csharp_keys("FlowKeys", AUTOPLAY) == FLOW_KEYS
    assert csharp_keys("ConditionKeys", AUTOPLAY) == CONDITION_KEYS


def test_the_platform_section_names_what_the_simulated_platform_knows():
    simulated = (PLATFORM / "SimulatedPlatform.cs").read_text(encoding="utf-8")
    block = re.search(r"string\[\] Operations =\s*\{(.*?)\};", simulated, re.S).group(1)
    assert tuple(re.findall(r'"([a-z.]+)"', block)) == PLATFORM_OPERATIONS
    assert tuple(re.findall(r'case "(\w+)": return \w+\(\);', simulated)) == PLATFORM_WORDS

    def members(name):
        text = re.sub(r"//.*", "", (PLATFORM / "PlatformReply.cs").read_text(encoding="utf-8"))
        names = re.findall(r"\w+", re.search(r"enum " + name + r"\s*\{(.*?)\}", text, re.S).group(1))
        return tuple(n[0].lower() + n[1:] for n in names)
    assert members("PlatformStatus") == PLATFORM_STATUSES
    assert members("PlatformError") == PLATFORM_ERRORS
    flow = (PLATFORM / "PurchaseFlow.cs").read_text(encoding="utf-8")
    assert tuple(re.findall(r'public const string \w+ = "([a-z]+)";', flow)) == ORDER_STATUSES


def test_the_runner_finds_the_simulated_platform_by_name():
    runner, bridge = RUNTIME.read_text(encoding="utf-8"), (PLATFORM / "PlatformSimulation.cs").read_text(encoding="utf-8")
    assert '"Grea.Game.Platform.PlatformSimulation, Grea.Game.Contracts"' in runner and "namespace Grea.Game.Platform" in bridge
    for member in set(re.findall(r'Platform\("(\w+)"', runner)) | {"Current"}:
        assert re.search(r"\[Preserve\] public static [\w\[\]]+ " + member + r"\b", bridge), member


def test_runtime_declares_its_activation_and_exit_codes():
    source = RUNTIME.read_text(encoding="utf-8")
    for token in ('"GREA_STEPS_SCENARIO"', '"GREA_STEPS_CAPTURE_DIR"', '"GREA_STEPS_RESULT"', 'grea-steps-result/1',
                  "Application.Quit(2)", "done(3)", "done(4)"):
        assert token in source
    # No game-specific types: the runtime compiles against UnityEngine and uGUI only.
    assert not re.search(r"^using (?!System|UnityEngine)", source, re.M)


def test_the_runner_knows_the_marks_and_waits_the_suite_plans_with():
    source = RUNTIME.read_text(encoding="utf-8")
    assert f'PlannedCapture = "{qa_captures.HERE}"' in source and f'PlannedCaptureBefore = "{qa_captures.BEFORE}"' in source
    assert all(mark.startswith(qa_captures.HERE) for mark in qa_captures.MARKS)  # the runner accepts every mark by its prefix
    assert f"DefaultFirstTimeout = {qa_captures.FIRST_STEP_SECONDS}f" in source
    assert f"DefaultWait = {qa_captures.STEP_WAIT_SECONDS}f" in source


def scenario(**step):
    return {"id": "s", "phase": "operate", "steps": [{"root": "main", **step}]}


def test_check_accepts_core_scenarios_and_counts_key_usage(tmp_path):
    write(tmp_path / "a.json", scenario(click="@Start", sampleClickArea=True, visible=["Panel"], wait=1))
    write(tmp_path / "b.json", {"id": "c", "cases": [{"id": "c1", "steps": [{"root": "main"}]}]})
    report = qa_steps.check([tmp_path])
    assert report["status"] == "passed" and report["files"] == 2
    assert report["stepKeyUsage"]["click"] == 1


@pytest.mark.parametrize("doc, message", [
    (scenario(clik="x"), "unknown keys clik"),
    (scenario(waitClick="x"), "go together"),
    (scenario(waitClickRoot="main", waitClick="x"), "another root"),
    (scenario(input="Field"), "input needs inputText"),
    (scenario(scrollTarget="List"), "non-zero wheel"),
    (scenario(waitClosed=True), "waitClosed needs click"),
    (scenario(visible="Panel"), "is not of type 'array'"),
    (scenario(platform={"network": "flaky"}), "is not one of ['online', 'offline']"),
    (scenario(platform={"results": {"payment.refund": ["ok"]}}), "'payment.refund' was unexpected"),
    ({**scenario(), "platform": {"results": {"payment.pay": ["maybe"]}}}, "is not valid under any of the given schemas"),
    ({"id": "s", "phase": "operate"}, "needs steps, cases or autoplay"),
    ({"id": "s", "steps": [{"root": "r"}], "extra": 1}, "unknown scenario keys extra"),
    ({"id": "c", "cases": [{"id": "c1", "steps": [{"root": "r"}], "cases": []}]}, "cases cannot nest"),
    ('{"id": "s", "id": "t", "steps": [{"root": "r"}]}', "duplicate key id"),
])
def test_check_reports_each_problem_per_file(tmp_path, doc, message):
    write(tmp_path / "bad.json", doc)
    write(tmp_path / "good.json", scenario())
    report = qa_steps.check([tmp_path])
    assert report["status"] == "failed" and report["passed"] == 1 and report["failed"] == 1
    messages = [error["message"] for row in report["failures"] for error in row["errors"]]
    assert any(message in text for text in messages), messages


def test_platform_sections_are_accepted_on_scenario_case_and_step(tmp_path):
    write(tmp_path / "a.json", {"id": "buy", "platform": {"privacy": "notAuthorized", "results": {"login.login": "ok"}}, "cases": [
        {"id": "cancel", "platform": {"results": {"payment.pay": ["canceled"]}}, "steps": [{"root": "r"}]},
        {"id": "cut", "steps": [{"root": "r", "platform": {"network": "online", "results": {
            "payment.pay": [{"status": "ok", "network": "offline"}], "orders.create": ["lostReply", "timeout"],
            "orders.query": [{"orderStatus": "granted", "network": "online"}, "pending"], "ads.show": []}}}]}]})
    assert qa_steps.check([tmp_path])["failures"] == []


def test_extension_declares_project_keys_and_owned_phases(tmp_path):
    write(tmp_path / "s/one.json", {"id": "s", "chapter": 3, "steps": [{"root": "r", "gun": {"id": 1}}]})
    write(tmp_path / "s/level.json", {"id": "lv", "phase": "level-first"})
    assert qa_steps.check([tmp_path / "s"])["failed"] == 2
    ext = write(tmp_path / "ext.json", {"contract": "grea-steps-extension/1", "scenarioKeys": ["chapter"],
                                        "stepKeys": ["gun"], "phases": ["level-first"]})
    report = qa_steps.check([tmp_path / "s"], ext, tmp_path / "out")
    assert report["status"] == "passed"
    assert json.loads(Path(report["report"]).read_text())["files"] == 2


def test_extension_cannot_redeclare_core_keys(tmp_path):
    ext = write(tmp_path / "ext.json", {"contract": "grea-steps-extension/1", "stepKeys": ["click"]})
    with pytest.raises(DevelopmentError, match="core keys"):
        qa_steps.extension(ext)


def unity(tmp_path):
    write(tmp_path / "Game/ProjectSettings/ProjectVersion.txt", "m_EditorVersion: 6000.0.0f1\n")
    (tmp_path / "Game/Assets").mkdir()
    return tmp_path / "Game"


def test_stage_writes_the_runtime_overlay_and_receipt(tmp_path):
    project = unity(tmp_path)
    receipt = qa_steps.stage(project, tmp_path / "overlay", "Assets/Tools/QA")
    staged = tmp_path / "overlay/Assets/Tools/QA/GreaStepRunner.cs"
    assert staged.read_bytes() == RUNTIME.read_bytes()
    assert (tmp_path / "overlay/Assets/Tools/QA/GreaStepAutoplay.cs").read_bytes() == AUTOPLAY.read_bytes()
    assert [row["replaces"] for row in receipt["files"]] == [None] * len(qa_steps.RUNTIMES)
    assert json.loads((tmp_path / "overlay/apply.json").read_text())["activation"]["scenario"] == "GREA_STEPS_SCENARIO"


def test_stage_refuses_collisions_and_unsafe_directories(tmp_path):
    project = unity(tmp_path)
    write(project / "Assets/GreaSteps/GreaStepRunner.cs", "// old\n")
    with pytest.raises(DevelopmentError, match="pass --replace"):
        qa_steps.stage(project, tmp_path / "o1")
    receipt = qa_steps.stage(project, tmp_path / "o2", replace=True)
    assert receipt["files"][0]["oldSha256"]
    with pytest.raises(DevelopmentError, match="Expected an existing runtime"):
        qa_steps.stage(project, tmp_path / "o3", "Assets/Other", replace=True)
    with pytest.raises(DevelopmentError, match="Assets"):
        qa_steps.stage(project, tmp_path / "o4", "Packages/X")


def test_runtime_binds_optional_engine_modules_by_name():
    # Projects may disable the Screen Capture and Image Conversion modules; the runtime must still compile.
    source = RUNTIME.read_text(encoding="utf-8")
    assert "ScreenCapture." not in source and ".EncodeToPNG(" not in source
    assert '"UnityEngine.ScreenCapture, UnityEngine.ScreenCaptureModule"' in source


def test_the_runner_knows_the_touch_nodes_of_a_converted_cocos_game():
    """They take a press instead of a click and may let it through; the runner looks the component up by name."""
    source = RUNTIME.read_text(encoding="utf-8")
    nodes = (Path(__file__).resolve().parents[3] / "src/grea/recovery/targets/CreatorNodePointer.cs").read_text(encoding="utf-8")
    assert '"Grea.CreatorNodePointer"' in source and 'GetProperty("PassesTouch")' in source
    assert "namespace Grea" in nodes and "class CreatorNodePointer" in nodes and "public bool PassesTouch" in nodes


def test_player_fixture_scenarios_check_as_documented():
    fixture = Path(__file__).resolve().parents[3] / "tools/unity/fixtures/step-runner/scenarios"
    report = qa_steps.check([fixture])
    assert report["files"] == 10
    assert [Path(row["file"]).name for row in report["failures"]] == ["invalid.json"]
    fixture = fixture.parent
    report = qa_steps.check([fixture / "autoplay"], fixture / "autoplay-extension.json")
    assert report["files"] == 7
    assert [Path(row["file"]).name for row in report["failures"]] == ["invalid.json"]


def autoplay(**policy):
    base = {"rules": [{"id": "close", "when": {"root": "popup"}, "do": {"root": "popup", "click": "Close"}}],
            "flows": [{"id": "home", "until": {"root": "main", "text": ["Ready"]}}]}
    return {"id": "a", "phase": "play", "autoplay": {**base, **policy}}


def test_check_accepts_an_autoplay_policy_with_declared_project_flows(tmp_path):
    ext = write(tmp_path / "ext.json", {"contract": "grea-steps-extension/1", "flowKinds": ["levels"], "checks": ["won"]})
    write(tmp_path / "a.json", autoplay(flows=[{"id": "levels", "kind": "levels", "count": 3},
                                               {"id": "after", "until": {"check": "won", "args": {"level": 3}}}],
                                        closeUnknown=["Close", "Back"], stallSeconds=20))
    report = qa_steps.check([tmp_path / "a.json"], ext)
    assert report["status"] == "passed", report
    assert report["stepKeyUsage"] == {"click": 1, "root": 1}


@pytest.mark.parametrize("doc, message", [
    ({**autoplay(), "steps": [{"root": "main"}]}, "autoplay replaces steps and cases"),
    (autoplay(flows=[{"id": "x", "kind": "levels"}]), "flow kind levels is not declared"),
    (autoplay(flows=[{"id": "x"}]), "an until flow needs until"),
    (autoplay(flows=[{"id": "x", "until": {"root": "main"}, "count": 1}]), "unknown keys count"),
    (autoplay(flows=[{"id": "close", "until": {"root": "main"}}]), "duplicate rule or flow id close"),
    (autoplay(rules=[{"id": "r", "when": {"check": "won"}}]), "check won is not declared"),
    (autoplay(rules=[{"id": "r", "when": {"notRoot": "x", "text": ["a"]}}]), "need a root"),
    (autoplay(rules=[{"id": "r", "when": {"root": "p"}, "do": {"root": "p", "tap": "x"}}]), "unknown keys tap"),
    (autoplay(rules=[{"id": "r", "when": {}}]), "is not valid under any of the given schemas"),
    (autoplay(flows=[]), "should be non-empty"),
    (autoplay(rules=[{"id": "r", "when": {"root": "p"}, "captureAfter": [4]}]), "captureAfter needs capture"),
    (autoplay(rules=[{"id": "r", "when": {"root": "p"}, "captureEach": True}]), "captureEach needs capture"),
])
def test_check_rejects_invalid_autoplay(tmp_path, doc, message):
    write(tmp_path / "bad.json", doc)
    messages = [error["message"] for row in qa_steps.check([tmp_path])["failures"] for error in row["errors"]]
    assert any(message in text for text in messages), messages


def test_extension_cannot_take_the_builtin_flow_kind(tmp_path):
    ext = write(tmp_path / "ext.json", {"contract": "grea-steps-extension/1", "flowKinds": ["until"]})
    with pytest.raises(DevelopmentError, match="built-in flow kind"):
        qa_steps.extension(ext)


def test_autoplay_runtime_declares_its_exit_codes_and_result():
    source = AUTOPLAY.read_text(encoding="utf-8")
    for token in ("grea-autoplay-result/1", "FinishAutoplay(0", "FinishAutoplay(2", "FinishAutoplay(3",
                  "FinishAutoplay(timeout ? 5 : 4", "FinishAutoplay(5", "GreaFlowResult Timeout("):
        assert token in source
    assert not re.search(r"^using (?!System|UnityEngine)", source, re.M)


def test_a_folder_without_scenarios_is_not_a_passed_check(tmp_path):
    report = qa_steps.check([tmp_path])
    assert (report["status"], report["files"]) == ("not_checked", 0)


def test_long_pauses_are_listed_but_allowed(tmp_path):
    write(tmp_path / "a.json", {"id": "s", "cases": [{"id": "one", "steps": [{"root": "r", "wait": 1}, {"root": "r", "wait": 20}]}]})
    write(tmp_path / "b.json", scenario(root="r", visible=["Done"], assertSeconds=60))
    report = qa_steps.check([tmp_path])
    assert report["status"] == "passed"
    assert [(Path(row["file"]).name, row["path"], row["seconds"]) for row in report["fixedWaits"]] == [("a.json", "$.cases[0].steps[1]", 20)]


def test_a_test_copy_gets_the_runner_only_when_it_has_none(tmp_path):
    copy = unity(tmp_path)
    write(copy / "Packages/manifest.json", {"dependencies": {"com.unity.modules.ui": "1.0.0"}})
    assert qa_steps.install(copy) == "no-ugui" and not (copy / "Assets/GreaSteps").exists()
    write(copy / "Packages/manifest.json", {"dependencies": {"com.unity.ugui": "2.6.0"}})
    assert qa_steps.install(copy) == "added"
    folder = copy / "Assets/GreaSteps"
    assert {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()} == {*qa_steps.RUNTIMES, "GreaSteps.asmdef"}
    assert qa_steps.install(copy) == "own"
    write(copy / "Assets/GreaSteps/GreaStepRunner.cs", "// the project's own version\n")
    assert qa_steps.install(copy) == "old"
    assert (copy / "Assets/GreaSteps/GreaStepRunner.cs").read_text().startswith("// the project's")
