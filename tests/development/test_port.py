"""Writing a game again system by system: inventory, checks, runs of both clients, their comparison and the order of steps."""
from concurrent.futures import ThreadPoolExecutor
import json
import shutil
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from grea.contracts.port import SECTIONS
from grea.development.port import check, compare, inventory, ledger, original, player_log
from grea.host.browser import find_browser
from grea.kernel.errors import DevelopmentError
from grea.kernel.unity_prefab_refs import node_paths

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/port"
SCENARIO = ROOT / "tools/unity/fixtures/step-runner/scenarios/record.json"

PREFAB = """%YAML 1.1
--- !u!1 &1
GameObject:
  m_Name: MailWindow
--- !u!224 &2
RectTransform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
--- !u!1 &3
GameObject:
  m_Name: "\\u5217\\u8868"
--- !u!224 &4
RectTransform:
  m_GameObject: {fileID: 3}
  m_Father: {fileID: 2}
--- !u!1 &5
GameObject:
  m_Name: Close
--- !u!224 &6
RectTransform:
  m_GameObject: {fileID: 5}
  m_Father: {fileID: 4}
"""


def refused(code, action, *arguments, **options):
    with pytest.raises(DevelopmentError) as error:
        action(*arguments, **options)
    assert error.value.code == code, str(error.value)
    return error.value.message


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def game(tmp_path):
    """A project with two pilots and one more system, all ready to be compared."""
    systems = {}
    for name in ("mail", "hero", "shop"):
        code = f"Assets/Game/Scripts/{name}"
        save(tmp_path / f"unity/{code}/{name}.cs", f"class {name} {{ }}\n")
        save(tmp_path / f"unity/Assets/Game/UI/{name}.prefab", PREFAB)
        save(tmp_path / f"port/specs/{name}.md", "".join(f"## {title}\n\n有内容。\n\n" for title in SECTIONS))
        scenario = json.loads(SCENARIO.read_text(encoding="utf-8"))
        save(tmp_path / f"port/scenarios/{name}.json", dict(scenario, note=name))
        systems[name] = dict(title=name, phase=1, characters=10000, code=[code], messages=[f"{name}.buy"], spec=f"specs/{name}.md",
                             scenarios=[f"scenarios/{name}.json"], prefabs={f"Assets/Game/UI/{name}.prefab": ["列表/Close"]}, switch=name)
    save(tmp_path / "unity/Assets/Game/Scripts/Switches.cs", "enum Systems { mail, hero, shop }\n")
    plan = dict(contract="grea-port-plan/1", project="../unity", pilots=["mail", "hero"], switchFile="Assets/Game/Scripts/Switches.cs", systems=systems)
    save(tmp_path / "port/port.json", plan)
    return tmp_path


def change(game, action):
    path = game / "port/port.json"
    plan = json.loads(path.read_text(encoding="utf-8"))
    action(plan)
    save(path, plan)


# ---------- inventory ----------

def module(name, source, *dependencies, file="main.js"):
    return dict(file=file, name=name, source=source, dependencies=list(dependencies))


def test_inventory_shows_what_no_system_claims(tmp_path):
    rules = save(tmp_path / "rules.json", dict(
        contract="grea-port-inventory-rules/1", ignore=["*/engine.ts"],
        patterns=dict(messages=[r"send\((\d+)\)"], config=[r"table\('(\w+)'\)"], prefabs=[r"open\('(\w+)'\)"]),
        systems=dict(mail=dict(title="邮件", modules=["*/Mail*"]), bag=dict(title="背包", modules=["*/Bag*", "*/Nothing*"]))))
    rows = [module("v:///_v/MailWindow.ts", "send(101); send(900); open('Mail'); table('mail')", "cc", "./BagData.ts", "./Tools.ts"),
            module("v:///_v/BagData.ts", "send(201); send(900)", "./Tools.ts"),
            module("v:///_v/Tools.ts", "// used by both"), module("v:///_v/Secret.ts", "send(301)"), module("v:///_v/engine.ts", "")]
    result = inventory.build(rows, rules, tmp_path / "out")
    assert result["ignored"] == 1 and result["unassigned"] == 2 and result["patternsWithoutModule"] == ["bag: */Nothing*"]
    full = json.loads((tmp_path / "out/inventory.json").read_text(encoding="utf-8"))
    assert full["systems"]["mail"]["uses"] == {"bag": 1} and full["systems"]["mail"]["prefabs"] == ["Mail"]
    assert full["contestedMessages"] == {"900": ["bag", "mail"]}
    assert [row["name"] for row in full["shared"]] == ["v:///_v/Tools.ts"] and full["shared"][0]["systems"] == ["bag", "mail"]
    assert {row["name"]: row["messages"] for row in full["unassigned"]}["v:///_v/Secret.ts"] == 1
    draft = json.loads((tmp_path / "out/port.json").read_text(encoding="utf-8"))
    assert draft["systems"]["mail"]["messages"] == ["101"], "a message two systems name is left to a person"
    (tmp_path / "out/unity").mkdir()
    assert ledger.status(tmp_path / "out/port.json")["stages"]["planned"] == 2


def test_inventory_refuses_unclear_rules(tmp_path):
    rows = [module("Mail", "")]
    two = dict(contract="grea-port-inventory-rules/1", systems=dict(a=dict(title="a", modules=["M*"]), b=dict(title="b", modules=["*l"])))
    assert "more than one system" in refused("PORT_RULES", inventory.build, rows, save(tmp_path / "two.json", two), tmp_path / "out")
    group = dict(contract="grea-port-inventory-rules/1", patterns=dict(messages=[r"send\(\d+\)"]))
    assert "one group" in refused("PORT_RULES", inventory.build, rows, save(tmp_path / "group.json", group), tmp_path / "out")
    refused("PORT_MODULES", inventory.build, rows * 2, save(tmp_path / "same.json", dict(contract="grea-port-inventory-rules/1")), tmp_path / "out")


# ---------- static checks ----------

def test_prefab_paths_with_escaped_names(tmp_path):
    assert node_paths(save(tmp_path / "a.prefab", PREFAB)) == ({"列表", "列表/Close"}, False)


def test_a_complete_system_passes(game):
    assert check.check(game / "port/port.json")["status"] == "passed"


def test_nothing_to_check_is_not_a_pass(game):
    change(game, lambda plan: [system.pop("code") for system in plan["systems"].values()])
    assert check.check(game / "port/port.json")["status"] == "not_checked"


@pytest.mark.parametrize("code, kind", [
    ("SourceServices.Current.Call(x);", "forbidden"), ("var context = new JSContext();", "forbidden"), ("greaStateValue12 = 1;", "forbidden"),
    ("node.AddComponent<Image>();", "interface-in-code"), ("node.AddComponent(typeof(UnityEngine.UI.Text));", "interface-in-code")])
def test_code_that_does_not_belong_into_the_new_client(game, code, kind):
    save(game / "unity/Assets/Game/Scripts/mail/mail.cs", "class Mail\n{\n    void Run() { " + code + " }\n}\n")
    found = check.check(game / "port/port.json", ["mail"])
    assert found["status"] == "failed" and [(row["kind"], row["line"]) for row in found["findings"]] == [(kind, 3)]


def test_an_exception_needs_a_reason_and_names_one_pattern(game):
    save(game / "unity/Assets/Game/Scripts/mail/mail.cs", "node.AddComponent<Image>();")
    change(game, lambda plan: plan.update(rules=dict(allowed=[dict(path="*/mail.cs", pattern=check.BUILT_UI, reason="拖动时的影子")])))
    assert check.check(game / "port/port.json", ["mail"])["status"] == "passed"


def test_missing_parts_are_all_named(game):
    save(game / "port/specs/mail.md", "## 范围\n\n待填\n\n## 消息\n")
    change(game, lambda plan: plan["systems"]["mail"].update(prefabs={"Assets/Game/UI/mail.prefab": ["列表/Open"], "Assets/none.prefab": []}, switch="post"))
    found = [row["found"] for row in check.check(game / "port/port.json", ["mail"])["findings"]]
    assert "section 消息 is empty" in found and "no section 状态归属" in found and "1 places still say 待填" in found
    assert "no node 列表/Open" in found and "missing" in found and "post is not chosen in the switch file" in found


def test_a_switch_folder_has_one_file_for_every_system(game):
    for name in ("mail", "hero"):
        save(game / f"unity/Assets/Game/Scripts/Switches/{name}.cs", f"class {name}System {{ const string Name = \"{name}\"; }}\n")
    change(game, lambda plan: plan.update(switchFile="Assets/Game/Scripts/Switches"))
    result = str(check.check(game / "port/port.json"))
    assert "shop is not chosen in the switch file" in result
    assert "mail is not chosen" not in result and "hero is not chosen" not in result


def test_a_file_and_a_message_have_one_owner(game):
    change(game, lambda plan: plan["systems"]["hero"].update(code=["Assets/Game/Scripts/mail/mail.cs"], messages=["mail.buy"]))
    found = check.check(game / "port/port.json")["findings"]
    assert [row["found"] for row in found if row["kind"] == "ownership"] == ["file also belongs to mail", "message mail.buy also belongs to mail"]


def test_requests_alone_do_not_show_the_players_way(game):
    save(game / "port/steps.json", dict(contract="grea-steps-extension/1", stepKeys=["request"]))
    change(game, lambda plan: plan.update(stepsExtension="steps.json"))
    save(game / "port/scenarios/mail.json", dict(id="mail", steps=[dict(root="Main", click="Open"), dict(root="Main", request=dict(id=1))]))
    found = check.check(game / "port/port.json", ["mail"])["findings"]
    assert [row["found"] for row in found] == ["no scenario that clicks through the system without direct requests"]
    change(game, lambda plan: plan.pop("stepsExtension"))
    assert any("declare the key" in row["found"] for row in check.check(game / "port/port.json", ["mail"])["findings"])


@pytest.mark.parametrize("code, action", [
    ("PORT_PILOT", lambda plan: plan["systems"]["mail"].update(phase="later", reason="以后")),
    ("PORT_SCOPE", lambda plan: plan["systems"]["shop"].update(phase="out")),
    ("PORT_DEPENDENCY", lambda plan: plan["systems"]["shop"].update(dependsOn=["bag"])),
    ("PORT_PLAN", lambda plan: plan.update(pilots=["mail"]))])
def test_a_plan_that_contradicts_the_method(game, code, action):
    change(game, action)
    refused(code, check.check, game / "port/port.json")


# ---------- runs and comparison ----------

def player(folder, out, scenario=SCENARIO, text=None, **options):
    """The log a real Unity 6000.7 Player of the step runner fixture wrote, with pictures in this folder."""
    pictures = folder / "captures"
    pictures.mkdir(exist_ok=True)
    for index in (0, 3):
        Image.new("RGB", (75, 133), "#4d4033").save(pictures / f"step-{index:02d}.png")
    text = (FIXTURE / "player-log.txt").read_text(encoding="utf-8") if text is None else text
    log = save(folder / "player.log", text.replace("/captures/", pictures.as_posix() + "/"))
    result = player_log.convert(log, scenario, out, start="empty", build="fixture", **options)
    return result, json.loads((out / "run.json").read_text(encoding="utf-8"))


def as_original(run, out, **changes):
    save(out / "run.json", dict(run, client="original", system=None, codeSha256=None, steps=[{key: value for key, value in row.items() if key != "picture"} for row in run["steps"]], **changes))
    return out


def test_a_player_log_becomes_a_run(tmp_path):
    result, run = player(tmp_path, tmp_path / "new")
    assert result["status"] == "passed" and result["done"] == 6 and run["viewport"] == [750, 1334] and run["state"] == {"sold": [3]}
    assert [(row["step"], row["direction"], row["id"], row["body"]) for row in run["messages"]] == [
        (2, "send", "shop.buy", {"item": 3, "count": 1}), (3, "receive", "shop.sold", {"item": 3})]
    assert "已售罄：礼包 3" in run["steps"][3]["texts"] and (tmp_path / "new" / run["steps"][3]["picture"]).is_file()


def test_a_player_that_ended_early_did_not_pass(tmp_path):
    whole = (FIXTURE / "player-log.txt").read_text(encoding="utf-8")
    result, run = player(tmp_path, tmp_path / "new", text=whole[:whole.index("operate step=3 ")])
    assert result["status"] == "failed" and "log ends" in result["failure"] and "failure" in run["steps"][3]
    refused("PORT_PLAYER_LOG", player, tmp_path, tmp_path / "none", text="nothing\n")


def test_the_last_try_in_a_log_counts(tmp_path):
    whole = (FIXTURE / "player-log.txt").read_text(encoding="utf-8")
    result, run = player(tmp_path, tmp_path / "new", text=whole[:whole.index("operate step=3 ")] + "\n" + whole)
    assert result["status"] == "passed" and len(run["messages"]) == 2


def test_equal_runs_pass_and_say_what_was_not_compared(tmp_path):
    _, run = player(tmp_path, tmp_path / "new")
    result = compare.compare(as_original(run, tmp_path / "old"), tmp_path / "new", tmp_path / "out")
    assert result["status"] == "passed" and result["messagesCompared"] == 1 and result["gaps"] == ["no step has a picture of both"]


def test_differences_are_named_where_they_are(tmp_path):
    _, run = player(tmp_path, tmp_path / "new")
    messages = [dict(run["messages"][0], body=dict(item=3, count=2, time=5)), dict(step=4, direction="send", id="shop.close", body=None), run["messages"][1]]
    steps = [dict(row, texts=["<color=#fff>确定</color>", "取消"] if row["index"] == 1 else row["texts"]) for row in run["steps"]]
    result = compare.compare(as_original(dict(run, steps=steps), tmp_path / "old", messages=messages, state=dict(sold=[4])), tmp_path / "new", tmp_path / "out")
    found = [{key: row.get(key) for key in ("kind", "message", "field", "original", "new") if key in row} for row in result["findings"]]
    assert result["status"] == "failed" and found == [
        dict(kind="message", message="shop.buy", field="/count", original="2", new="1"),
        dict(kind="message", message="shop.buy", field="/time", original="5", new='"(missing)"'),
        dict(kind="message", message="shop.close", original="null", new="(not sent)"),
        dict(kind="text", original=["取消"], new=[]), dict(kind="state", field="/sold/0", original="4", new="3")]


def test_the_plan_says_what_may_differ(game, tmp_path):
    _, run = player(tmp_path, tmp_path / "new")
    messages = [dict(run["messages"][0], body=dict(item=3, count=1, time=5)), dict(step=4, direction="send", id="heart", body=None)]
    change(game, lambda plan: plan.update(compare=dict(ignoreMessages=["heart"], ignoreFields=["shop.*/time"], ignoreState=["seen/*/at"], ignoreTexts=["^\\d+$"])))
    steps = [dict(row, texts=[*row["texts"], "17"]) for row in run["steps"]]
    old = as_original(dict(run, steps=steps), tmp_path / "old", messages=messages, state=dict(sold=[3.0]))
    assert compare.compare(old, tmp_path / "new", tmp_path / "out", plan_path=game / "port/port.json")["findings"] == []


def test_rows_outside_the_list_may_be_missing_on_one_side(tmp_path):
    _, run = player(tmp_path, tmp_path / "new")
    first = dict(run["steps"][0], texts=[*run["steps"][0]["texts"], "第 99 行"])
    for hidden, status in ((["第 99 行"], "passed"), ([], "failed")):
        old = as_original(dict(run, steps=[dict(first, hidden=hidden), *run["steps"][1:]]), tmp_path / f"old-{status}")
        assert compare.compare(old, tmp_path / "new", tmp_path / f"out-{status}")["status"] == status


def test_the_save_on_the_server_can_be_given_later(tmp_path):
    _, run = player(tmp_path, tmp_path / "new")
    old = as_original(run, tmp_path / "old")
    states = [save(tmp_path / f"{name}.json", dict(gold=gold)) for name, gold in (("a", 5), ("b", 6))]
    refused("PORT_STATE", compare.compare, old, tmp_path / "new", tmp_path / "none", states=(states[0], None))
    result = compare.compare(old, tmp_path / "new", tmp_path / "out", states=states)
    assert [(row["field"], row["original"], row["new"]) for row in result["findings"]] == [("/gold", "5", "6")]


def test_another_save_is_not_comparable(tmp_path):
    _, run = player(tmp_path, tmp_path / "new")
    old = as_original(run, tmp_path / "old", start="other")
    assert "another starting save" in refused("PORT_NOT_COMPARABLE", compare.compare, old, tmp_path / "new", tmp_path / "out")
    assert json.loads((tmp_path / "out/comparison.json").read_text(encoding="utf-8"))["status"] == "not_comparable"
    assert "first" in refused("PORT_RUN", compare.compare, tmp_path / "new", old, tmp_path / "turned")


# ---------- the original in a browser ----------

@pytest.fixture
def site():
    handler = type("Quiet", (SimpleHTTPRequestHandler,), {"log_message": lambda *_: None})
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(handler, directory=FIXTURE))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()


def test_the_original_is_never_reached_outside_this_computer(tmp_path):
    for url in ("http://example.com/", "https://127.0.0.1/", "http://127.0.0.1.example.com/"):
        refused("PORT_ADDRESS", original.play, url, SCENARIO, tmp_path / "out", start="empty")


def test_a_step_the_original_cannot_do_is_refused(tmp_path):
    scenario = save(tmp_path / "a.json", dict(id="a", steps=[dict(root="Main", scrollTarget="List", wheel=2)]))
    assert "scrollTarget, wheel" in refused("PORT_SCENARIO", original.steps_of, scenario)
    refused("PORT_SCENARIO", original.steps_of, save(tmp_path / "b.json", dict(id="b", cases=[])))


@pytest.mark.skipif(not find_browser(), reason="No Chrome, Edge or Chromium is installed")
def test_both_clients_play_the_same_scenario(site, tmp_path):
    """A web page that behaves like the Unity fixture, played by real touches, against the log of the real Player."""
    adapter = [FIXTURE / "adapter.js"]
    player(tmp_path, tmp_path / "new")
    played = original.play(site, SCENARIO, tmp_path / "old", start="empty", adapters=adapter, first_seconds=30)
    assert played["status"] == "passed", played
    result = compare.compare(tmp_path / "old", tmp_path / "new", tmp_path / "out")
    assert result["status"] == "passed" and result["gaps"] == [] and len(result["pictures"]) == 2 and Path(result["page"]).is_file()
    original.play(site + "?wrong=1", SCENARIO, tmp_path / "wrong", start="empty", adapters=adapter, first_seconds=30)
    result = compare.compare(tmp_path / "wrong", tmp_path / "new", tmp_path / "out-wrong")
    assert [(row["message"], row["field"], row["original"], row["new"]) for row in result["findings"]] == [("shop.buy", "/count", "2", "1")]


@pytest.mark.skipif(not find_browser(), reason="No Chrome, Edge or Chromium is installed")
def test_failures_and_other_hosts_in_the_browser(site, tmp_path):
    port = site.rsplit(":", 1)[1].strip("/")
    # Chrome itself resolves every *.localhost to this computer, so only the rule of the recorder can refuse it.
    adapter = save(tmp_path / "net.js", f"greaOriginal.state = () => fetch('http://other.localhost:{port}/', {{mode: 'no-cors'}}).then(() => 'reached', () => 'refused');")
    scenario = save(tmp_path / "a.json", dict(id="a", steps=[dict(root="MainWindow", label="没有的按钮", click="Nothing", timeout=1), dict(root="MainWindow")]))
    result = original.play(site, scenario, tmp_path / "out", start="empty", adapters=[adapter], first_seconds=30)
    run = json.loads((tmp_path / "out/run.json").read_text(encoding="utf-8"))
    assert result["status"] == "failed" and "Nothing (0 found)" in result["failure"] and len(run["steps"]) == 1 and run["state"] == "refused"


# ---------- order of the steps ----------

def comparison(game, name, tag="a", **changes):
    _, run = player(game, game / f"runs/{name}-{tag}-new", scenario=game / f"port/scenarios/{name}.json",
                    plan_path=game / "port/port.json", system=name)
    compare.compare(as_original(dict(run, **changes), game / f"runs/{name}-{tag}-old"), game / f"runs/{name}-{tag}-new", game / f"runs/{name}-{tag}")
    return game / f"runs/{name}-{tag}"


def finish(game, name, hours=4):
    plan = game / "port/port.json"
    ledger.mark(plan, name, "started")
    ledger.mark(plan, name, "compared", evidence=[comparison(game, name)], hours=hours)
    ledger.mark(plan, name, "played", by="tester", note="两版一致")


def test_other_systems_wait_for_the_pilots(game):
    plan = game / "port/port.json"
    assert "pilots" in refused("PORT_ROLLOUT", ledger.mark, plan, "shop", "started")
    finish(game, "mail")
    assert "hero" in refused("PORT_ROLLOUT", ledger.mark, plan, "shop", "started")
    assert ledger.status(plan)["estimate"]["known"] is False
    finish(game, "hero", hours=10)
    status = ledger.status(plan)
    assert status["rollout"]["open"] and status["estimate"] == dict(known=True, systems=1, withoutSize=[], hoursLow=4.0, hoursHigh=10.0)
    ledger.mark(plan, "shop", "started")
    ledger.mark(plan, "mail", "switched")
    assert ledger.status(plan)["stages"] == dict(planned=0, writing=1, compared=0, played=1, switched=1)


def test_what_a_pilot_needs_may_start_with_it(game):
    change(game, lambda plan: plan["systems"]["mail"].update(dependsOn=["shop"]))
    assert ledger.mark(game / "port/port.json", "shop", "started")["stage"] == "writing"


def test_marks_at_the_same_time_all_stay(game):
    plan, turns = game / "port/port.json", 12
    ledger.mark(plan, "mail", "started")
    start = threading.Barrier(turns)

    def rework(turn):
        start.wait()
        ledger.mark(plan, "mail", "rework", note=f"try {turn}")

    with ThreadPoolExecutor(turns) as pool:
        list(pool.map(rework, range(turns)))
    rows = json.loads((game / "port/port.state.json").read_text(encoding="utf-8"))["events"]
    assert sorted(row["note"] for row in rows[1:]) == sorted(f"try {turn}" for turn in range(turns))


def test_no_step_can_be_skipped(game):
    plan = game / "port/port.json"
    refused("PORT_ORDER", ledger.mark, plan, "mail", "compared", evidence=[comparison(game, "mail")])
    ledger.mark(plan, "mail", "started")
    refused("PORT_ORDER", ledger.mark, plan, "mail", "started")
    refused("PORT_EVIDENCE", ledger.mark, plan, "mail", "compared")
    refused("PORT_ORDER", ledger.mark, plan, "mail", "played", by="tester", note="好")
    refused("PORT_PERSON", ledger.mark, plan, "mail", "played", note="好")
    refused("PORT_NOTE", ledger.mark, plan, "mail", "rework")
    ledger.mark(plan, "mail", "compared", evidence=[comparison(game, "mail", "b")])
    refused("PORT_ORDER", ledger.mark, plan, "mail", "switched")


def test_evidence_has_to_fit_the_present_code_and_scenarios(game):
    plan = game / "port/port.json"
    ledger.mark(plan, "mail", "started")
    good, other = comparison(game, "mail"), comparison(game, "hero")
    assert "Made for hero" in refused("PORT_EVIDENCE", ledger.mark, plan, "mail", "compared", evidence=[other])
    bad = comparison(game, "mail", "bad", state=dict(sold=[]))
    assert "Not a passed" in refused("PORT_EVIDENCE", ledger.mark, plan, "mail", "compared", evidence=[bad])
    change(game, lambda plan: plan["systems"]["mail"]["scenarios"].append("scenarios/hero.json"))
    assert "scenarios/hero.json" in refused("PORT_EVIDENCE", ledger.mark, plan, "mail", "compared", evidence=[good])
    change(game, lambda plan: plan["systems"]["mail"]["scenarios"].pop())
    prefab = game / "unity/Assets/Game/UI/mail.prefab"
    prefab.write_text(PREFAB + "# edited\n", encoding="utf-8")
    assert "changed since this run" in refused("PORT_EVIDENCE", ledger.mark, plan, "mail", "compared", evidence=[good])
    save(prefab, PREFAB)
    ledger.mark(plan, "mail", "compared", evidence=[good])


def test_a_change_after_the_comparison_asks_for_a_new_one(game):
    plan = game / "port/port.json"
    ledger.mark(plan, "mail", "started")
    ledger.mark(plan, "mail", "compared", evidence=[comparison(game, "mail")])
    save(game / "unity/Assets/Game/Scripts/mail/mail.cs", "class mail { int changed; }\n")
    assert ledger.status(plan)["systems"]["mail"]["stale"]
    refused("PORT_STALE", ledger.mark, plan, "mail", "played", by="tester", note="好")
    ledger.mark(plan, "mail", "compared", evidence=[comparison(game, "mail", "b")])
    ledger.mark(plan, "mail", "played", by="tester", note="好")


def test_code_of_another_system_has_to_be_compared_first(game):
    change(game, lambda plan: plan["systems"]["hero"].update(dependsOn=["mail"]))
    plan = game / "port/port.json"
    ledger.mark(plan, "hero", "started")
    assert "mail" in refused("PORT_DEPENDENCY", ledger.mark, plan, "hero", "compared", evidence=[comparison(game, "hero")])


def test_repeated_failures_stop_the_roll_out_until_the_method_was_looked_at(game):
    plan = game / "port/port.json"
    finish(game, "mail")
    finish(game, "hero")
    for _ in range(3):
        ledger.mark(plan, "mail", "rework", note="试玩发现漏了批量领取")
    ledger.mark(plan, "mail", "compared", evidence=[comparison(game, "mail", "b")])
    ledger.mark(plan, "mail", "played", by="tester", note="好")
    assert "look at the specification" in refused("PORT_ROLLOUT", ledger.mark, plan, "shop", "started")
    ledger.mark(plan, "mail", "resumed", by="tester", note="补了规格，继续")
    ledger.mark(plan, "shop", "started")


def test_a_system_can_go_back_to_the_original(game):
    plan = game / "port/port.json"
    finish(game, "mail")
    ledger.mark(plan, "mail", "switched")
    assert ledger.mark(plan, "mail", "reverted", note="领取后红点不消失")["stage"] == "writing"


def test_the_user_accepts_versions_not_systems(game):
    plan = game / "port/port.json"
    change(game, lambda plan: plan.update(versions=[dict(id="v1", title="试点", systems=["mail", "hero"]), dict(id="v2", title="商店", systems=["shop"])]))
    finish(game, "mail")
    finish(game, "hero")
    ledger.mark(plan, "mail", "switched")
    assert "hero" in refused("PORT_ORDER", ledger.version, plan, "v1", "delivered", build="1", note="邮件和英雄")
    ledger.mark(plan, "hero", "switched")
    assert ledger.status(plan)["versions"]["v1"]["stage"] == "ready"
    refused("PORT_BUILD", ledger.version, plan, "v1", "delivered", note="邮件和英雄")
    refused("PORT_ORDER", ledger.version, plan, "v1", "accepted", by="user", note="好")
    code = game / "unity/Assets/Game/Scripts/mail/mail.cs"
    before = code.read_text(encoding="utf-8")
    save(code, before + "// later\n")
    refused("PORT_STALE", ledger.version, plan, "v1", "delivered", build="1", note="邮件和英雄")
    save(code, before)
    ledger.version(plan, "v1", "delivered", build="1", note="邮件和英雄")
    ledger.mark(plan, "shop", "started")  # work goes on while the user tries the version
    refused("PORT_PERSON", ledger.version, plan, "v1", "accepted", note="好")
    refused("PORT_SYSTEM", ledger.version, plan, "v1", "rejected", by="user", note="红点不对", systems=["shop"])
    assert ledger.version(plan, "v1", "rejected", by="user", note="红点不对", systems=["mail"])["missing"] == ["mail"]
    status = ledger.status(plan)
    assert status["systems"]["mail"]["stage"] == "writing" and status["systems"]["mail"]["rework"] == 1 and not status["rollout"]["open"]
    ledger.mark(plan, "mail", "compared", evidence=[comparison(game, "mail", "b")])
    ledger.mark(plan, "mail", "played", by="tester", note="好")
    ledger.mark(plan, "mail", "switched")
    ledger.version(plan, "v1", "delivered", build="2", note="修好红点")
    assert ledger.version(plan, "v1", "accepted", by="user", note="可以")["stage"] == "accepted"


def test_a_system_belongs_to_one_version(game):
    change(game, lambda plan: plan.update(versions=[dict(id="v1", title="一", systems=["mail"]), dict(id="v2", title="二", systems=["mail"])]))
    refused("PORT_VERSION", ledger.status, game / "port/port.json")


def test_a_specification_comes_before_the_code(game):
    (game / "port/specs/mail.md").unlink()
    shutil.rmtree(game / "unity/Assets/Game/Scripts/mail")
    assert "missing: mail.md" in refused("PORT_SPECIFICATION", ledger.mark, game / "port/port.json", "mail", "started")
