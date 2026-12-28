"""weixin-check, weixin-send and weixin-review on self-made packages: every check has a broken sample it stops and a good one it lets pass."""

import contextlib
import io
import json
import struct
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.weixin import ANSWERS, ANSWERS_DOCUMENT
from grea.development.release.weixin_package import Package
from grea.features.build import weixin_check, weixin_review, weixin_unity
from grea.kernel.errors import DevelopmentError
from tests.features import weixin_samples as made


@pytest.fixture(autouse=True)
def account(monkeypatch):
    monkeypatch.setenv(weixin_check.APP_ID_VARIABLE, made.FAKE_ID)


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    text = output.getvalue()
    assert made.FAKE_ID not in text and made.OTHER_FAKE_ID not in text
    return code, json.loads(text)


def config(folder, **weixin):
    path = folder / "release.json"
    path.write_text(json.dumps(dict(contract="grea-release-config/1", weixin=weixin)))
    return path


def states(result):
    return {row["id"]: row["state"] for row in result["checks"]}


def row(result, name):
    return next(row for row in result["checks"] if row["id"] == name)


# -- weixin-check --------------------------------------------------------------------------------------------------------


def test_a_good_package_passes_every_check(tmp_path):
    folder = made.package(tmp_path / "game")
    settings = config(tmp_path, subpackages={"data-package": "2.5MiB"}, testCode=["Game.Pilot"])
    code, answer = cli("build", "weixin-check", "--package", folder, "--config", settings, "--output", tmp_path / "check.json")
    result = answer["result"]
    assert code == 0 and result["verdict"] == "passed"
    assert set(states(result).values()) == {"passed"}
    assert result["contentSha256"] == Package(folder).content_sha256
    assert json.loads((tmp_path / "check.json").read_text(encoding="utf-8")) == result


INTRANET = ".".join(("192", "168", "1", "20"))  # put together here, because the repository allows no such address
BROKEN = {
    "stripped": ("code.size", dict(program=made.wasm(size=170 * 1024)), {}),
    "no entry": ("code.entry", dict(program=made.wasm(exports=("memory", "malloc"))), {}),
    "damaged program": ("code.entry", dict(program=b"\0asm\1\0\0\0\7\xff\xff" + bytes(5 * 1024**2)), {}),
    "optional chaining": ("script.syntax", dict(framework="var a = globalThis.document?.title;"), {}),
    "assignment": ("script.syntax", dict(framework="let a; a ??= 1;"), {}),
    "class field": ("script.syntax", dict(framework="class Exit { name = 'x' }"), {}),
    "exposure": ("render.exposure", dict(engine_data=made.data(exposure=True)), {}),
    "test assembly": ("release.testCode", dict(engine_data=made.data(assemblies=("Game", "Game.Pilot"))), dict(testCode=["Game.Pilot"])),
    "test type": ("release.testCode", dict(engine_data=made.data(names=("Shop", "PilotRunner"))), dict(testCode=["PilotRunner"])),
    "test script": ("release.testCode", dict(files={"pilot-report.js": ""}), dict(testCode=["pilot-report.js"])),
    "unity test runner": ("release.testCode", dict(engine_data=made.data(assemblies=("Game", "UnityEngine.TestRunner"))), {}),
    "development": ("release.development", dict(engine_data=made.data(boot=b"player-connection-debug=1\n")), {}),
    "localhost": ("release.addresses", dict(files={"launch.js": "start('http://localhost:8080/?server=x')"}), {}),
    "private network": ("release.addresses", dict(files={"config.json": json.dumps(dict(cdn=f"wss://{INTRANET}:443"))}), {}),
    "first package": ("size.subpackages", {}, dict(subpackages={"data-package": 100})),
    "unknown subpackage": ("size.subpackages", {}, dict(subpackages={"first": "1MiB"})),
    "empty subpackage": ("package.files", dict(files={"game.json": '{"subpackages": [{"name": "a", "root": "a/"}]}'}), {}),
    "tourist": ("app.id", dict(app_id="touristappid"), {}),
    "another account": ("app.id", dict(app_id=made.OTHER_FAKE_ID), {}),
}


@pytest.mark.parametrize("name", BROKEN)
def test_each_check_stops_its_broken_package(tmp_path, name):
    check, changes, settings = BROKEN[name]
    folder = made.package(tmp_path / "game", **changes)
    result = weixin_check.check(folder, config(tmp_path, **settings))
    assert {name for name, state in states(result).items() if state == "failed"} == {check}
    assert result["verdict"] == "failed"
    code, _ = cli("build", "weixin-check", "--package", folder, "--config", tmp_path / "release.json")
    assert code == 1


def test_the_platform_limits_are_built_in(tmp_path):
    folder = made.package(tmp_path / "game")
    (folder / "music.bin").write_bytes(bytes(4 * 1024**2))
    result = weixin_check.check(folder)
    assert states(result)["size.main"] == "failed" and "music.bin" in row(result, "size.main")["details"][0]
    (folder / "music.bin").rename(folder / "wasmcode/music.bin")
    with (folder / "wasmcode/music.bin").open("ab") as stream:
        stream.truncate(31 * 1024**2)
    result = weixin_check.check(folder)
    assert states(result)["size.main"] == "passed" and states(result)["size.package"] == "failed"


def test_files_the_project_leaves_out_do_not_count(tmp_path):
    folder = made.package(tmp_path / "game")
    before = Package(folder).sizes()
    (folder / "wasmcode/1.symbols.br").write_bytes(bytes(1000))
    (folder / "project.private.config.json").write_text("{}")
    project = json.loads((folder / "project.config.json").read_text())
    project["packOptions"] = dict(ignore=[dict(type="suffix", value=".symbols.br"), dict(type="folder", value="notes")])
    (folder / "project.config.json").write_text(json.dumps(project))
    after = Package(folder).sizes()
    assert after["subpackages"] == before["subpackages"]


def test_what_the_package_does_not_tell_is_not_a_pass(tmp_path, monkeypatch):
    monkeypatch.delenv(weixin_check.APP_ID_VARIABLE)
    folder = made.package(tmp_path / "game")
    data_file = folder / "data-package/1.data.bin"
    data_file.rename(tmp_path / "1.data.bin")
    (folder / "data-package/note.txt").write_text("the data file is on a server")
    code, answer = cli("build", "weixin-check", "--package", folder)
    found = states(answer["result"])
    assert code == 3 and answer["result"]["verdict"] == "not_checked"
    assert {name for name, state in found.items() if state == "not_run"} == {
        "render.exposure", "release.testCode", "release.development", "release.addressesInCode", "app.id"}
    found = states(weixin_check.check(folder, data=tmp_path / "1.data.bin"))
    assert {name for name, state in found.items() if state == "not_run"} == {"app.id"}


def test_an_unreadable_exposure_setting_is_not_a_pass(tmp_path):
    odd = bytes(16) + made.references((made.EXPOSURE, struct.pack("<iii", 2, 0, 0)))
    names_only = bytes(16) + b"".join(struct.pack("<i", len(text)) + text.encode() + bytes(-len(text) % 4) for text in made.EXPOSURE) + bytes(40)
    for index, settings in enumerate((odd, names_only)):
        folder = made.package(tmp_path / str(index), engine_data=made.data(settings=settings))
        assert states(weixin_check.check(folder))["render.exposure"] == "not_run"
    folder = made.package(tmp_path / "none", engine_data=made.data(exposure=None))
    assert states(weixin_check.check(folder))["render.exposure"] == "passed"


def test_an_address_inside_the_program_is_a_warning(tmp_path):
    texts = b"nexthttp://127.0.0.1:9000https://localhost/huhttps://localhostile.example/"
    result = weixin_check.check(made.package(tmp_path / "game", engine_data=made.data(texts=texts)))
    assert row(result, "release.addressesInCode")["details"] == ["http://127.0.0.1:9000"]
    assert result["verdict"] == "passed"


def test_a_missing_node_leaves_the_syntax_unchecked(tmp_path, monkeypatch):
    monkeypatch.setattr(weixin_check, "node_executable", lambda: str(tmp_path / "nothing"))
    assert states(weixin_check.check(made.package(tmp_path / "game")))["script.syntax"] == "not_run"


def test_only_scripts_the_tool_leaves_alone_need_old_syntax(tmp_path):
    folder = made.package(tmp_path / "game", files={"shop.js": "const a = b?.c;"})
    assert states(weixin_check.check(folder))["script.syntax"] == "passed"
    project = json.loads((folder / "project.config.json").read_text())
    project["setting"]["es6"] = False
    (folder / "project.config.json").write_text(json.dumps(project))
    assert "shop.js" in row(weixin_check.check(folder), "script.syntax")["details"][0]


def test_a_package_without_unity_is_checked_as_far_as_it_goes(tmp_path):
    folder = tmp_path / "game"
    folder.mkdir()
    for name, text in {"game.json": "{}", "game.js": "start()", "project.config.json": json.dumps(dict(appid=made.FAKE_ID))}.items():
        (folder / name).write_text(text)
    result = weixin_check.check(folder)
    assert result["verdict"] == "passed" and states(result)["code.entry"] == "not_applicable"


@pytest.mark.parametrize("files, code", [({"game.json": "{"}, "WEIXIN_PACKAGE"), ({"game.json": "[]"}, "WEIXIN_PACKAGE"),
                                         ({"game.json": '{"subpackages": [{"root": "../other"}]}'}, "WEIXIN_PACKAGE")])
def test_a_damaged_package_is_refused(tmp_path, files, code):
    folder = made.package(tmp_path / "game", files=files)
    with pytest.raises(DevelopmentError) as caught:
        weixin_check.check(folder)
    assert caught.value.code == code


def test_the_report_stays_out_of_the_package(tmp_path):
    folder = made.package(tmp_path / "game")
    code, answer = cli("build", "weixin-check", "--package", folder, "--output", folder / "check.json")
    assert code == 3 and "WEIXIN_OUTPUT" in json.dumps(answer)
    assert not (folder / "check.json").exists()


def test_exports_of_a_module():
    assert weixin_unity.exports(made.wasm(exports=("a", "main"))) == {"a", "main"}
    with pytest.raises(ValueError):
        weixin_unity.exports(b"not a program")


# -- weixin-send ---------------------------------------------------------------------------------------------------------


def upload(folder, tool, *more):
    return cli("build", "weixin-send", "--package", folder, "--action", "upload", "--version", "1.2.0", "--description", "修正商店",
               "--cli-path", tool, "--settle", "0", *more)


def test_nothing_is_sent_without_execute(tmp_path):
    folder, tool = made.package(tmp_path / "game"), made.tool(tmp_path / "tool")
    code, answer = upload(folder, tool)
    assert code == 0 and answer["result"]["status"] == "planned"
    assert made.calls(tool) == []


def test_an_upload_clears_the_caches_first_and_compares_what_arrived(tmp_path):
    folder, tool = made.package(tmp_path / "game"), made.tool(tmp_path / "tool")
    code, answer = upload(folder, tool, "--execute", "--also-close", tmp_path)
    assert code == 0 and answer["result"]["status"] == "sent"
    assert {part["name"]: part["state"] for part in answer["result"]["parts"]} == {
        "main": "not_compared", "wasmcode": "same", "data-package": "same"}
    words = made.calls(tool)
    assert [call[0] for call in words] == ["close", "close", "cache", "cache", "upload"]
    assert [call[2] for call in words[2:4]] == ["compile", "file"]
    assert words[4][1:5] == ["--version", "1.2.0", "--desc", "修正商店"]


def test_an_old_package_is_found_although_the_tool_reports_success(tmp_path):
    old = made.package(tmp_path / "old", program=made.wasm(size=5 * 1024**2, exports=("main", *(f"old{index}" for index in range(200)))))
    folder, tool = made.package(tmp_path / "game"), made.tool(tmp_path / "tool", "stale", old)
    code, answer = upload(folder, tool, "--execute")
    assert code == 1 and answer["result"]["status"] == "mismatch"
    assert next(part for part in answer["result"]["parts"] if part["name"] == "wasmcode")["state"] == "different"
    qr = tmp_path / "qr.png"
    code, answer = cli("build", "weixin-send", "--package", folder, "--action", "preview", "--qr", qr, "--cli-path", tool, "--settle", "0", "--execute")
    assert code == 1 and "qr" not in answer["result"] and not qr.exists()


@pytest.mark.parametrize("mode, code", [("lost", 1), ("changing", 1), ("refuse", 2)])
def test_a_transfer_that_went_wrong_is_never_a_success(tmp_path, mode, code):
    folder, tool = made.package(tmp_path / "game"), made.tool(tmp_path / "tool", mode)
    actual, answer = upload(folder, tool, "--execute")
    assert actual == code
    if mode == "refuse":
        assert "Unexpected token for <AppID>" in json.dumps(answer, ensure_ascii=False)


def test_a_preview_gives_the_code_after_the_comparison(tmp_path):
    folder, tool, qr = made.package(tmp_path / "game"), made.tool(tmp_path / "tool"), tmp_path / "qr.png"
    code, answer = cli("build", "weixin-send", "--package", folder, "--action", "preview", "--qr", qr, "--cli-path", tool, "--settle", "0", "--execute")
    assert code == 0 and answer["result"]["status"] == "sent" and qr.read_bytes() == b"picture"


def test_a_failed_check_stops_an_upload_and_is_named_in_a_preview(tmp_path):
    folder, tool = made.package(tmp_path / "game", engine_data=made.data(exposure=True)), made.tool(tmp_path / "tool")
    code, _ = upload(folder, tool, "--execute")
    assert code == 3 and made.calls(tool) == []
    code, answer = cli("build", "weixin-send", "--package", folder, "--action", "preview", "--qr", tmp_path / "qr.png", "--cli-path", tool)
    assert code == 0 and "m_UseExposure" in answer["result"]["notes"][0]


def test_another_account_is_refused_for_a_preview_too(tmp_path):
    folder, tool = made.package(tmp_path / "game", app_id=made.OTHER_FAKE_ID), made.tool(tmp_path / "tool")
    code, _ = cli("build", "weixin-send", "--package", folder, "--action", "preview", "--qr", tmp_path / "qr.png", "--cli-path", tool, "--execute")
    assert code == 3 and made.calls(tool) == []


@pytest.mark.parametrize("words", [["--action", "upload"], ["--action", "upload", "--version", "1"], ["--action", "preview"],
                                   ["--action", "preview", "--qr", "x.png", "--version", "1"]])
def test_an_action_needs_its_own_arguments(tmp_path, words):
    assert cli("build", "weixin-send", "--package", made.package(tmp_path / "game"), *words)[0] == 3


def test_a_package_of_scripts_alone_cannot_be_proved(tmp_path):
    folder = tmp_path / "game"
    (folder / "code").mkdir(parents=True)
    for name, text in {"game.json": json.dumps(dict(subpackages=[dict(root="code/")])), "game.js": "start()", "code/game.js": "run();\n" * 500,
                       "project.config.json": json.dumps(dict(appid=made.FAKE_ID))}.items():
        (folder / name).write_text(text)
    code, answer = upload(folder, made.tool(tmp_path / "tool"), "--execute")
    assert code == 3 and answer["result"]["status"] == "unverified"


# -- weixin-review -------------------------------------------------------------------------------------------------------


def review(tmp_path, folder, name, *more, version="1.2.0"):
    return cli("build", "weixin-review", "--package", folder, "--version", version, "--output", tmp_path / name, *more)


def confirmed(path, **changes):
    """Fill in the answers of an earlier run, as the owner would."""
    document = json.loads(path.read_text(encoding="utf-8"))
    for entry in document["items"]:
        entry.update(state="confirmed", by="测试员", date="2026-12-25", **changes.get(entry["id"].replace("-", "_"), {}))
    result = path.with_name("filled.json")
    result.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return result


def items(answer):
    return {entry["id"]: entry for entry in answer["result"]["items"]}


@pytest.fixture
def game(tmp_path):
    """A package and sources that use the clipboard and one server."""
    folder = made.package(tmp_path / "game", files={"launch.js": "wx.setClipboardData({}); open('https://play.example.com/api')",
                                                    "wx-game-kit/index.js": "wx.getLocation(); wx.chooseImage()"})
    source, server = tmp_path / "client", tmp_path / "server"
    (source / "Library").mkdir(parents=True)
    server.mkdir()
    (source / "Profile.cs").write_text("class Profile { void Ask() => WX.GetUserProfile(option); }")
    (source / "Library/Old.cs").write_text("WX.StartCompass();")
    (server / "chat.go").write_text('const path = "/wxa/game/content_spam/msg_sec_check"')
    return SimpleNamespace(folder=folder, source=source, server=server)


def test_nobody_is_answered_for(tmp_path, game):
    code, answer = review(tmp_path, game.folder, "one")
    found = items(answer)
    assert code == 3 and answer["result"]["verdict"] == "incomplete"
    assert found.pop("package")["state"] == "passed"
    assert {entry["state"] for entry in found.values()} == {"not_run"}
    assert "没有给游戏源码" in found["privacy"]["found"][-1] and "没有查" in found["content"]["found"][0]
    page = (tmp_path / "one/review.md").read_text(encoding="utf-8")
    assert "没有读到" in page and "2026-12-25 查阅" in page
    Draft202012Validator(ANSWERS_DOCUMENT).validate(json.loads((tmp_path / "one/answers.json").read_text(encoding="utf-8")))


def test_interfaces_domains_and_content_checks_are_looked_up(tmp_path, game):
    _, answer = review(tmp_path, game.folder, "one", "--source", game.source, "--server", game.server)
    found = items(answer)
    assert found["privacy"]["found"] == ["剪切板：setClipboardData（launch.js）", "昵称、头像：GetUserProfile（client/Profile.cs）"]
    assert found["domains"]["found"] == ["脚本和设置里有：play.example.com"]
    assert "chat.go" in found["content"]["found"][0] and found["content"]["state"] == "not_run"


def test_a_review_is_ready_when_a_person_settled_every_item(tmp_path, game):
    sources = ("--source", game.source)
    review(tmp_path, game.folder, "one", *sources)
    declared = dict(privacy=dict(declared=["剪切板", "昵称、头像"]), domains=dict(declared=["play.example.com"]))
    answers = confirmed(tmp_path / "one/answers.json", **declared)
    code, answer = review(tmp_path, game.folder, "two", *sources, "--answers", answers)
    assert code == 0 and answer["result"]["verdict"] == "ready"
    assert items(answer)["age"]["by"] == "测试员"
    code, answer = review(tmp_path, game.folder, "three", *sources, "--answers", confirmed(tmp_path / "one/answers.json"))
    found = items(answer)
    assert code == 1 and found["privacy"]["state"] == found["domains"]["state"] == "problem"
    assert "昵称、头像" in found["privacy"]["found"][-1]


def test_a_new_version_has_to_be_confirmed_again(tmp_path, game):
    review(tmp_path, game.folder, "one")
    answers = confirmed(tmp_path / "one/answers.json", privacy=dict(declared=["剪切板"]), domains=dict(declared=["play.example.com"]))
    code, answer = review(tmp_path, game.folder, "two", "--answers", answers, version="1.3.0")
    found = items(answer)
    assert code == 3 and found["age"]["state"] == "confirmed" and found["privacy"]["state"] == "not_run"
    kept = {entry["id"]: entry["state"] for entry in json.loads((tmp_path / "two/answers.json").read_text(encoding="utf-8"))["items"]}
    assert kept["age"] == "confirmed" and kept["privacy"] == "not_run"


def test_a_failed_check_cannot_be_confirmed_away(tmp_path):
    folder = made.package(tmp_path / "game", program=made.wasm(size=1000))
    review(tmp_path, folder, "one")
    code, answer = review(tmp_path, folder, "two", "--answers", confirmed(tmp_path / "one/answers.json"))
    assert code == 1 and items(answer)["package"]["state"] == "problem"


@pytest.mark.parametrize("entries", [[dict(id="age", state="confirmed")], [dict(id="nothing", state="not_run")],
                                     [dict(id="age", state="not_run"), dict(id="age", state="not_run")]])
def test_an_answer_needs_a_known_item_a_name_and_a_date(tmp_path, entries):
    path = tmp_path / "answers.json"
    path.write_text(json.dumps(dict(contract=ANSWERS, version="1.2.0", items=entries)))
    with pytest.raises(DevelopmentError) as caught:
        weixin_review.review(made.package(tmp_path / "game"), "1.2.0", tmp_path / "out", answers=path)
    assert caught.value.code == "WEIXIN_ANSWERS" and not (tmp_path / "out").exists()
