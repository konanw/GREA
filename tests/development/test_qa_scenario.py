import copy
import hashlib
import json

import pytest
from PIL import Image

from grea.development.qa_scenario import image_metrics, read_scenario, run_scenario, validate


def scenario(*steps):
    return dict(schemaVersion=1, id="entry-cycle", steps=list(steps))


def step(name, action, **fields):
    return dict(id=name, action=action, timeoutSeconds=.2, **fields)


class Adapter:
    input_boundary = "test fixture only"

    def __init__(self, root):
        self.root = root
        self.value = "entry"
        self.clicks = 0
        self.black = False

    def observe(self, deadline=None):
        return {"values": {"state": self.value}, "fixture": True}

    def click(self, target, deadline):
        self.clicks += 1
        if target == "occluded":
            raise ValueError("Target is occluded")
        self.value = target
        return {"status": "consumed", "fixture": True}

    def capture(self, name, deadline):
        path = self.root / (name + ".png")
        image = Image.new("RGB", (32, 32), "black" if self.black else "white")
        if not self.black:
            image.paste("blue", (0, 0, 16, 32))
        image.save(path)
        return path


def test_pinned_scenario_and_unknown_fields(tmp_path):
    doc = scenario(step("entry", "assert", condition="state", equals="entry"))
    path = tmp_path / "scenario.json"; path.write_text(json.dumps(doc))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert read_scenario(path, digest) == doc
    with pytest.raises(ValueError):
        read_scenario(path, "0" * 64)
    for broken in (dict(doc, command="write-reward"), dict(doc, schemaVersion=True)):
        with pytest.raises(ValueError):
            validate(broken)


@pytest.mark.parametrize("change", [
    {"action": "set-state"}, {"timeoutSeconds": float("nan")}, {"timeoutSeconds": True},
    {"timeoutSeconds": 121}, {"id": "../outside"}, {"stableSeconds": .2},
    {"stableSeconds": -1}, {"condition": ""}, {"equals": None}, {"extra": 1},
])
def test_invalid_steps_rejected(change):
    row = step("ready", "wait", condition="state", equals="entry")
    row.update(change)
    with pytest.raises(ValueError):
        validate(scenario(row))


def test_duplicate_steps_and_unbounded_budget_rejected():
    row = step("one", "capture")
    with pytest.raises(ValueError):
        validate(scenario(row, copy.deepcopy(row)))
    with pytest.raises(ValueError):
        validate(scenario(*(dict(row, id=f"s{i}", timeoutSeconds=120) for i in range(16))))


def test_real_transition_required_after_consumed_input(tmp_path):
    adapter = Adapter(tmp_path)
    doc = scenario(step("click", "click", target="main"), step("must-change", "assert", condition="state", equals="battle"), step("never", "click", target="battle"))
    result = run_scenario(doc, adapter, tmp_path / "result")
    assert result["status"] == "failed" and adapter.clicks == 1
    assert len(result["steps"]) == 2
    assert result["steps"][-1]["failureScreenshot"] == "failure.png"


def test_occlusion_has_no_retry_or_callback_fallback(tmp_path):
    adapter = Adapter(tmp_path)
    result = run_scenario(scenario(step("click", "click", target="occluded")), adapter, tmp_path / "result")
    assert result["status"] == "failed" and adapter.clicks == 1


def test_black_capture_rejected_even_when_state_passes(tmp_path):
    adapter = Adapter(tmp_path); adapter.black = True
    doc = scenario(step("state", "assert", condition="state", equals="entry"), step("frame", "capture"),
                   step("pixels", "assert-image", capture="frame", region=[.1, .1, .9, .9], minNonBlackFraction=.1, minStddev=5))
    result = run_scenario(doc, adapter, tmp_path / "result")
    assert result["steps"][0]["status"] == "passed"
    assert result["status"] == "failed"
    assert result["steps"][2]["imageMetrics"]["nonBlackFraction"] == 0


def test_successful_sequence_and_fresh_output(tmp_path):
    adapter = Adapter(tmp_path)
    doc = scenario(step("entry", "wait", condition="state", equals="entry", stableSeconds=.01),
                   step("open", "click", target="main"), step("main", "assert", condition="state", equals="main"),
                   step("frame", "capture"), step("pixels", "assert-image", capture="frame", region=[0, 0, 1, 1], minNonBlackFraction=.9, minStddev=10))
    result = run_scenario(doc, adapter, tmp_path / "result")
    assert result["status"] == "passed" and not result["nativeDesktopInput"]
    assert json.loads((tmp_path / "result/result.json").read_text()) == result
    with pytest.raises(FileExistsError):
        run_scenario(doc, adapter, tmp_path / "result")


def test_passed_wait_keeps_the_frame_that_satisfied_its_condition(tmp_path):
    adapter = Adapter(tmp_path)
    snapshots = iter(({"values": {"state": "ending"}, "frame": 19},
                      {"values": {"state": "finished"}, "frame": 20}))
    adapter.observe = lambda deadline: next(snapshots)
    doc = scenario(step("ending", "wait", condition="state", equals="ending"),
                   step("saved", "assert", condition="state", equals="finished"))
    result = run_scenario(doc, adapter, tmp_path / "result")
    assert result["status"] == "passed"
    assert [row["observation"]["frame"] for row in result["steps"]] == [19, 20]


def test_pinned_viewport_blocks_input_for_wrong_actual_size(tmp_path):
    adapter = Adapter(tmp_path)
    adapter.observe = lambda deadline: dict(width=640, height=480, frame=37, values={"state": "entry"})
    expected = dict(width=750, height=1334)
    doc = dict(scenario(step("open", "click", target="main")), viewport=expected)
    result = run_scenario(doc, adapter, tmp_path / "result")
    assert result["status"] == "failed" and adapter.clicks == 0
    failure = result["steps"][0]
    assert failure["observation"]["frame"] == 37
    assert failure["viewportMismatch"] == {"expected": expected, "observed": {"width": 640, "height": 480}}


@pytest.mark.parametrize("width,expected_status", [(32, "passed"), (750, "failed")])
def test_capture_pixels_must_match_the_pinned_viewport(tmp_path, width, expected_status):
    adapter = Adapter(tmp_path)
    adapter.observe = lambda deadline: dict(width=width, height=32, values={"state": "entry"})
    doc = dict(scenario(step("frame", "capture")), viewport=dict(width=width, height=32))
    result = run_scenario(doc, adapter, tmp_path / "result")
    assert result["status"] == expected_status
    if width != 32:
        assert result["steps"][0]["captureMismatch"]["observed"] == {"width": 32, "height": 32}


@pytest.mark.parametrize("change", [
    {"target": ""},
    {"target": None},
    {"actions": [{"operation": "click"}]},
    {"actions": [{"operation": "text", "text": "x" * 257}]},
    {"actions": [{"operation": "text", "text": "safe", "extra": True}]},
])
def test_ugui_edit_validates_target_and_bounded_actions(change):
    row = step("edit", "ugui-edit", target="report-field",
               actions=[{"operation": "text", "text": "body"}])
    row.update(change)
    with pytest.raises(ValueError):
        validate(scenario(row))


def test_ugui_edit_rejects_while_pointer_is_held():
    doc = scenario(
        step("down", "press", target="field"),
        step("edit", "ugui-edit", target="report-field", actions=[{"operation": "text", "text": "body"}]),
        step("up", "release"),
    )
    with pytest.raises(ValueError, match="released pointer"):
        validate(doc)


def test_ugui_edit_calls_only_explicit_adapter_method(tmp_path):
    class UguiAdapter(Adapter):
        def __init__(self, root):
            super().__init__(root)
            self.edits = []

        def ugui_edit(self, target, actions, deadline):
            self.edits.append((target, actions, deadline))
            self.value = "typed"
            return {"status": "processed", "processedEventCount": 4}

    adapter = UguiAdapter(tmp_path)
    actions = [{"operation": "text", "text": "hello"}]
    result = run_scenario(scenario(step("edit", "ugui-edit", target="report-field", actions=actions)),
                          adapter, tmp_path / "result")

    assert result["status"] == "passed"
    assert len(adapter.edits) == 1
    assert adapter.edits[0][0:2] == ("report-field", actions)
    assert adapter.edits[0][2] > 0
    assert result["steps"][0]["input"] == {"status": "processed", "processedEventCount": 4}
    assert result["steps"][0]["observation"]["values"]["state"] == "typed"


def test_ugui_edit_without_adapter_method_fails_without_click_fallback(tmp_path):
    adapter = Adapter(tmp_path)
    result = run_scenario(scenario(step("edit", "ugui-edit", target="report-field",
                                       actions=[{"operation": "text", "text": "hello"}])),
                          adapter, tmp_path / "result")

    assert result["status"] == "failed"
    assert "does not support explicitly declared uGUI key events" in result["steps"][0]["error"]
    assert adapter.clicks == 0


def test_processed_event_count_is_not_a_text_acceptance_result(tmp_path):
    class EventsOnlyAdapter(Adapter):
        def ugui_edit(self, target, actions, deadline):
            # The adapter reports that ProcessEvent ran, but does not claim UI acceptance.
            return {"status": "processed", "processedEventCount": 5}

    adapter = EventsOnlyAdapter(tmp_path)
    doc = scenario(
        step("edit", "ugui-edit", target="report-field", actions=[{"operation": "text", "text": "hello"}]),
        step("accepted", "assert", condition="state", equals="hello"),
    )
    result = run_scenario(doc, adapter, tmp_path / "result")

    assert result["status"] == "failed"
    assert result["steps"][0]["status"] == "passed"
    assert result["steps"][0]["input"]["processedEventCount"] == 5
    assert result["steps"][0]["observation"]["values"]["state"] == "entry"
    assert result["steps"][1]["status"] == "failed"


def test_timeout_and_missing_observation_fail(tmp_path):
    adapter = Adapter(tmp_path)
    for name, condition in (("missing", "unknown"), ("timeout", "state")):
        result = run_scenario(scenario(step(name, "wait", condition=condition, equals="never")), adapter, tmp_path / name)
        assert result["status"] == "failed"


def test_image_reference_and_region_validation():
    row = step("pixels", "assert-image", capture="frame", region=[0, 0, 1, 1], minNonBlackFraction=.5, minStddev=5)
    with pytest.raises(ValueError):
        validate(scenario(row))
    for region in ([0, 0, 0, 1], [0, 0, 2, 1], [0, 0, float("nan"), 1]):
        with pytest.raises(ValueError):
            validate(scenario(step("frame", "capture"), dict(row, region=region)))


def test_image_metrics_reject_empty_pixel_region(tmp_path):
    path = Adapter(tmp_path).capture("frame", 1)
    with pytest.raises(ValueError):
        image_metrics(path, [0, 0, .00001, .00001])


def test_observation_failure_still_collects_rendered_frame(tmp_path):
    adapter = Adapter(tmp_path)
    def unavailable(deadline):
        raise TimeoutError("No fresh observation")
    adapter.observe = unavailable
    result = run_scenario(scenario(step("ready", "wait", condition="state", equals="entry")), adapter, tmp_path / "result")
    assert result["status"] == "failed"
    assert result["steps"][0]["observationError"] == "TimeoutError"
    assert result["steps"][0]["failureScreenshot"] == "failure.png"

class HeldAdapter(Adapter):
    def __init__(self, root):
        super().__init__(root)
        self.held = False
        self.releases = 0

    def press(self, target, deadline):
        self.held = True
        self.value = 'held'
        if target == 'ambiguous':
            raise TimeoutError('admission uncertain')
        return {'status': 'consumed'}

    def release(self, deadline):
        self.held = False
        self.releases += 1
        self.value = 'released'
        return {'status': 'consumed'}


def test_held_pointer_can_be_observed_and_released(tmp_path):
    a = HeldAdapter(tmp_path)
    doc = scenario(step('down', 'press', target='field'),
                   step('held', 'assert', condition='state', equals='held'),
                   step('up', 'release'),
                   step('released', 'assert', condition='state', equals='released'))
    assert run_scenario(doc, a, tmp_path/'result')['status'] == 'passed'
    assert not a.held and a.releases == 1


@pytest.mark.parametrize('ambiguous', [False, True])
def test_failure_releases_held_or_ambiguously_admitted_pointer(tmp_path, ambiguous):
    a = HeldAdapter(tmp_path)
    doc = scenario(step('down', 'press', target='ambiguous' if ambiguous else 'field'),
                   step('fail', 'assert', condition='state', equals='unexpected'),
                   step('up', 'release'))
    result = run_scenario(doc, a, tmp_path/'result')
    assert result['status'] == 'failed'
    assert not a.held and a.releases == 1
    assert result['steps'][-1]['pointerRelease']['status'] == 'consumed'


@pytest.mark.parametrize('steps', [
    [step('up', 'release')],
    [step('down', 'press', target='field')],
    [step('down', 'press', target='field'), step('click', 'click', target='other'), step('up', 'release')],
    [step('down', 'press', target='field'), step('again', 'press', target='field'), step('up', 'release')],
])
def test_unbalanced_pointer_scenarios_rejected(steps):
    with pytest.raises(ValueError):
        validate(scenario(*steps))


def test_failed_release_does_not_hide_original_failure(tmp_path):
    class BrokenRelease(HeldAdapter):
        def release(self, deadline):
            raise TimeoutError('device unavailable')
    a = BrokenRelease(tmp_path)
    result = run_scenario(scenario(step('down', 'press', target='field'),
                                   step('fail', 'assert', condition='state', equals='unexpected'),
                                   step('up', 'release')), a, tmp_path/'result')
    row = result['steps'][-1]
    assert result['status'] == 'failed'
    assert 'AssertionError' in row['error']
    assert row['pointerReleaseError'] == 'TimeoutError: device unavailable'


def follow_step(maximum=12):
    return step("follow", "hold-until", condition="done", equals=True, target="actor",
                retargetPixels=4, maxInputs=maximum,
                modal=dict(condition="open", equals=True, identity="offer", targets=["unavailable", "card"]))


class FollowingAdapter(Adapter):
    def __init__(self, root, phases):
        super().__init__(root)
        self.phases=iter(phases)
        self.phase=(False, False, 1, 5)
        self.actions=[]

    def observe(self, deadline=None):
        self.phase=next(self.phases, self.phase)
        done, opened, identity, x=self.phase
        return dict(values=dict(done=done, open=opened, offer=identity),
                    targets=[dict(id="actor", ready=True, topHit=not opened, x=x, y=2),
                             dict(id="unavailable", ready=True, topHit=False),
                             dict(id="card", ready=opened, topHit=opened)])

    def press(self, target, deadline): self.actions.append(("press",target))
    def click(self, target, deadline): self.actions.append(("click",target))
    def move(self, target, deadline): self.actions.append(("move",target))
    def release(self, deadline): self.actions.append(("release",None))


def test_follow_target_releases_for_modal_and_deduplicates_visible_instance(tmp_path):
    watch=(False,False,0,10); modal=(False,True,7,10)
    adapter=FollowingAdapter(tmp_path,[watch,(False,False,0,18),modal,modal,modal,watch,(True,False,0,10)])
    row=follow_step();row["timeoutSeconds"]=2
    result=run_scenario(scenario(row),adapter,tmp_path/"result")
    assert result["status"]=="passed"
    assert adapter.actions==[("press","actor"),("move","actor"),("release",None),("click","card"),("press","actor"),("release",None)]


def test_follow_input_budget_releases_held_device(tmp_path):
    adapter=FollowingAdapter(tmp_path,[(False,False,0,0),(False,False,0,20)])
    row=follow_step(1);row["timeoutSeconds"]=20  # Ends at the budget; a busy machine must not reach the deadline first.
    result=run_scenario(scenario(row),adapter,tmp_path/"result")
    assert result["status"]=="failed" and "budget" in result["steps"][0]["error"]
    assert adapter.actions==[("press","actor"),("release",None)]


def test_follow_rejects_nested_press_and_duplicate_modal_targets():
    row=follow_step();row["modal"]["targets"]=["same","same"]
    with pytest.raises(ValueError):validate(scenario(row))
    with pytest.raises(ValueError):validate(scenario(step("down","press",target="a"),follow_step()))


@pytest.mark.parametrize("can_click,expected", [(True,"remained open"), (False,"no ready top-hit")])
def test_hold_reports_stalled_modal_without_second_input(tmp_path, can_click, expected):
    row=follow_step()
    row["timeoutSeconds"]=3
    row["modal"]["stallSeconds"]=.5
    if not can_click:
        row["modal"]["targets"]=["unavailable"]
    now=[0.]
    def sleep(seconds): now[0]+=seconds
    adapter=FollowingAdapter(tmp_path,[(False,True,12,0)])
    result=run_scenario(scenario(row),adapter,tmp_path/"report",clock=lambda: now[0],sleep=sleep)
    assert result["status"]=="failed" and expected in result["steps"][0]["error"]
    assert adapter.actions==([("click","card")] if can_click else [])
    assert now[0]<1


def test_follow_preserves_dispatch_error_when_cleanup_is_blocked(tmp_path):
    class LostChannel(FollowingAdapter):
        def press(self, target, deadline):
            raise RuntimeError("physical_takeover during press")

        def release(self, deadline):
            raise RuntimeError("channel is stopped")

    adapter = LostChannel(tmp_path, [(False, False, 10, 0)])
    follow = follow_step()
    follow["timeoutSeconds"] = 20  # Ends at the first press; a busy machine must not reach the deadline first.
    result = run_scenario(scenario(follow), adapter, tmp_path / "report")
    row = result["steps"][0]
    assert result["status"] == "failed"
    assert "physical_takeover" in row["error"]
    assert "channel is stopped" in row["pointerReleaseError"]


@pytest.mark.parametrize("change", [dict(target="NoMethod"), dict(target="A.B", args=["x"] * 9), dict(target="A.B", args=[1])])
def test_invoke_validates_hook_target_and_string_arguments(change):
    with pytest.raises(ValueError):
        validate(scenario(step("hook", "invoke", **dict(dict(target="Game.QA.Hooks.Open"), **change))))


def test_invoke_records_the_hook_result_and_needs_an_adapter_method(tmp_path):
    class HookAdapter(Adapter):
        def invoke(self, target, args, deadline):
            self.value = f"{target}:{','.join(args)}"
            return "opened"

    doc = scenario(step("hook", "invoke", target="Game.QA.Hooks.Open", args=["ShopWindow"]),
                   step("opened", "assert", condition="state", equals="Game.QA.Hooks.Open:ShopWindow"))
    result = run_scenario(doc, HookAdapter(tmp_path), tmp_path / "result")
    assert result["status"] == "passed" and result["steps"][0]["result"] == "opened"
    plain = run_scenario(scenario(step("hook", "invoke", target="Game.QA.Hooks.Open")), Adapter(tmp_path), tmp_path / "plain")
    assert plain["status"] == "failed" and "NotImplementedError" in plain["steps"][0]["error"]


class SequenceAdapter(Adapter):
    def capture_sequence(self, name, row, deadline):
        folder = self.root / name
        folder.mkdir(parents=True)
        count = row["frames"] - (1 if row.get("target") == "short" else 0)
        frames = [dict(index=i, frame=10 + i, time=i / row.get("fps", 60), unscaledDeltaTime=1 / row.get("fps", 60),
                       file=f"frame-{i:05d}.png") for i in range(count)]
        return dict(name=name, fps=row.get("fps", 60), requestedFrames=row["frames"], click=row.get("target"), frames=frames,
                    intervals=dict(expected=1 / 60), folder=str(folder))


def test_capture_sequence_step(tmp_path):
    doc = scenario(step("open", "capture-sequence", frames=6, fps=60, target="Root/Button", crop=[0, 0, 100, 200]))
    result = run_scenario(doc, SequenceAdapter(tmp_path / "a"), tmp_path / "out")
    row = result["steps"][0]
    assert result["status"] == "passed" and row["sequence"]["frames"] == 6 and row["sequence"]["click"] == "Root/Button"
    short = run_scenario(scenario(step("open", "capture-sequence", frames=3, target="short")), SequenceAdapter(tmp_path / "b"), tmp_path / "out2")
    assert short["status"] == "failed" and "ended early" in short["steps"][0]["error"]
    missing = run_scenario(scenario(step("open", "capture-sequence", frames=3)), Adapter(tmp_path), tmp_path / "out3")
    assert missing["status"] == "failed" and "NotImplementedError" in missing["steps"][0]["error"]


@pytest.mark.parametrize("change", [
    {"frames": 0}, {"frames": 3601}, {"frames": 1.5}, {"fps": 0}, {"fps": 500}, {"crop": [0, 0, 10]},
    {"crop": [10, 0, 5, 5]}, {"target": ""}, {"startFrames": 0}, {"extra": 1},
])
def test_capture_sequence_validation(change):
    row = step("seq", "capture-sequence", frames=10)
    row.update(change)
    with pytest.raises(ValueError):
        validate(scenario(row))


def test_capture_sequence_state_fields():
    row = step("seq", "capture-sequence", frames=10, track=["Root/Window"], members=["Mover.Speed"], images=False,
               timeScale=1, pace=True, unscaledClock="dotween")
    validate(scenario(row))


@pytest.mark.parametrize("change", [
    {"track": []}, {"track": "Root"}, {"members": [""]}, {"images": False}, {"images": "no", "track": ["R"]},
    {"timeScale": 0}, {"pace": 1}, {"unscaledClock": "spine"}, {"invoke": 3}, {"invoke": "A.B", "target": "X"},
    {"invoke": "A.B", "invokeArgs": [1]},
])
def test_capture_sequence_state_validation(change):
    row = step("seq", "capture-sequence", frames=10)
    row.update(change)
    with pytest.raises(ValueError):
        validate(scenario(row))
