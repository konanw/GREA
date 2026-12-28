"""Several players in one scene: who saw whom, who was lost, and that two scenes stay apart."""

import json
from pathlib import Path
import re
import sys

import pytest

from grea.contracts.qa_steps import WAIT_PLAYER_KEYS
from grea.development import qa_players, qa_progression, qa_steps

from tests.features.qa.test_progression_suite import requires_posix_processes, suite  # noqa: F401  (a fixture)

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "src/grea/development/targets/GreaStepPlayers.cs"
FIXTURE = ROOT / "tools/unity/fixtures/several-players"
GUEST = """
import json, os, sys, time
from pathlib import Path
name, others, end = sys.argv[1], sys.argv[2].split(","), sys.argv[3:]
own = open(Path(os.environ["GREA_PLAYERS"]) / (os.environ["GREA_PLAYER"] + ".jsonl"), "a", buffering=1)
def note(kind, **more): own.write(json.dumps(dict(at=time.time(), kind=kind, **more)) + "\\n")
assert Path(os.environ["CFFIXED_USER_HOME"]).is_dir() and json.loads(os.environ["SUITE_READY_JSON"])
if end == ["nothing"]: sys.exit()
note("here", **{"as": name})
if end and end[0].isdecimal(): sys.exit(int(end[0]))
note("sees", names=[one for one in others if one])
note("did", name="waved")
main = Path(os.environ["GREA_PLAYERS"]) / "main.jsonl"
while not (main.exists() and '"left"' in main.read_text()): time.sleep(0.02)
note("left")
"""


def here(name, *seen, at=0, end=9, did=()):
    return [dict(at=at, kind="here", **{"as": name}), dict(at=at, kind="sees", names=list(seen)),
            *(dict(at=at + 1, kind="did", name=one) for one in did), dict(at=end, kind="left")]


def judged(see=True, **files):
    return [(one["kind"], one["player"]) for one in full(files, dict(seeEachOther=see))[0]]


def full(files, rules, server=None):
    return qa_players.judge({name: (rows, None) for name, rows in files.items()}, list(files), rules, None if server is None else (server, None))


# ---------- the verdict ----------

def test_three_players_who_see_each_other_are_fine():
    assert judged(main=here("Mia", "Ben", "Cleo"), ben=here("Ben", "Cleo", "Mia"), cleo=here("Cleo", "Ben", "Mia")) == []


def test_one_who_is_not_seen_is_named_with_the_one_who_missed_it():
    files = dict(main=here("Mia", "Ben", "Cleo"), ben=here("Ben", "Mia"), cleo=here("Cleo", "Ben", "Mia"))
    assert judged(**files) == [("unseen", "ben")] and judged(see=False, **files) == []
    text = full(files, {})[0][0]["text"]
    assert text == "ben never saw cleo (Cleo); it saw Mia"


def test_it_is_enough_to_have_seen_somebody_once():
    rows = [*here("Mia", "Ben")[:-1], dict(at=3, kind="sees", names=[]), dict(at=9, kind="left")]
    assert judged(main=rows, ben=here("Ben", "Mia")) == []


def test_silence_is_no_success():
    quiet = [row for row in here("Ben", "Mia") if row["kind"] != "sees"]
    assert judged(main=here("Mia", "Ben"), ben=quiet) == [("silent", "ben")]
    assert judged(main=here("Mia"), ben=[]) == [("absent", "ben")]
    assert judged(main=[], ben=[]) == [("absent", "main"), ("absent", "ben")]


def test_players_who_missed_each_other_and_a_name_used_twice():
    assert judged(main=here("Mia", at=0, end=2), ben=here("Ben", at=5)) == [("apart", "ben")]
    assert judged(main=here("Mia", "Mia"), ben=here("Mia", "Mia")) == [("record", None)]


def test_a_lost_player_is_named_once_with_what_it_did_last():
    rows = [*here("Ben", did=["waved"])[:-1], dict(at=3, kind="gone", code=3)]
    found = qa_players.judge({"main": (here("Mia", at=4), None), "ben": (rows, None)}, ["main", "ben"], {})[0]
    assert [(one["kind"], one["text"]) for one in found] == [("gone", "ben ended with code 3 before it had finished; last: did waved")]


# ---------- a target they work on together ----------

STONE = dict(targets=[dict(target="stone", by=["main", "ben"], owners=["ben"])])


def pushed(owner="Ben", ben="Ben", hits=("main", "ben"), fell=("main", "ben")):
    files = {}
    for ident, name, other in (("main", "Mia", "Ben"), ("ben", "Ben", "Mia")):
        files[ident] = here(name, other)
        files[ident][2:2] = [*([dict(at=2, kind="hit", target="stone")] if ident in hits else []),
                             *([dict(at=3, kind="fell", target="stone", owners=[ben if ident == "ben" else owner])] if ident in fell else [])]
    return files


def fell(owner, hits=("Mia", "Ben")):
    return [dict(at=3, kind="fell", target="stone", owners=[owner], hits=list(hits))]


def test_everybody_took_part_and_the_owner_is_the_one_of_the_server():
    assert full(pushed(), STONE, fell("Ben")) == ([], [])


def test_without_the_server_the_report_says_that_only_the_players_were_compared():
    found, unchecked = full(pushed(), STONE)
    assert found == [] and unchecked == ["stone fell and its owner was only compared between the players, not with the server"]


def test_players_who_agree_on_a_wrong_owner_do_not_pass():
    together = [one["text"] for one in full(pushed("Mia", "Mia"), {}, fell("Ben"))[0]]
    assert together == ["main was shown that stone belongs to main, but the server gave it to ben", "ben was shown that stone belongs to main, but the server gave it to ben"]
    # The server may be wrong with them; then only the rule of the case tells.
    assert full(pushed("Mia", "Mia"), {}, fell("Mia"))[0] == []
    assert "by the rules of this case it belongs to ben" in full(pushed("Mia", "Mia"), STONE, fell("Mia"))[0][0]["text"]
    assert "Everybody was shown" in full(pushed("Mia", "Mia"), STONE)[0][0]["text"]


def test_players_who_were_shown_different_owners():
    assert "main ben, ben main" in full(pushed("Ben", "Mia"), {})[0][0]["text"]
    assert [one["player"] for one in full(pushed("Ben", "Mia"), {}, fell("Ben"))[0]] == ["ben"]


def test_a_part_that_was_not_done_or_not_counted():
    assert [one["text"] for one in full(pushed(hits=("ben",)), STONE)[0]] == ["main took no part in stone"]
    assert [one["text"] for one in full(pushed(), STONE, fell("Ben", hits=("Ben",)))[0]] == ["main hit stone, but the server does not count it"]
    assert [one["text"] for one in full(pushed(fell=("ben",)), STONE, fell("Ben"))[0]] == ["main hit stone, but was never shown that it fell"]
    assert [one["text"] for one in full(pushed(fell=()), STONE)[0]] == ["stone never fell; it was hit by ben, main"]
    assert "the server never wrote" in full(pushed(), STONE, [])[0][0]["text"]


def test_a_target_needs_a_name_of_its_own():
    files = pushed()
    files["ben"].insert(4, dict(at=4, kind="fell", target="stone", owners=[]))
    assert [(one["kind"], one["player"]) for one in full(files, {}, fell("Ben"))[0]] == [("record", "ben")]


# ---------- a lost connection ----------

RETURN = dict(comeBack=dict(players=["ben"], keep=dict(x=1, health=0), stillSeen=True, settleSeconds=1))


def dropped(after=None, back=6, sights=()):
    """Ben is away from 3 to 6 and Mia writes what she sees then."""
    ben = [dict(at=0, kind="here", **{"as": "Ben"}), dict(at=0, kind="sees", names=["Mia"]), dict(at=3, kind="state", values=dict(x=5, health=80)), dict(at=3, kind="away")]
    if back:
        # A client that connects again may write "here" once more.
        ben += [dict(at=back, kind="here", **{"as": "Ben"}), dict(at=back, kind="back"), dict(at=back, kind="state", values=after or dict(x=5, health=80))]
    main = [*here("Mia", "Ben")[:-1], *(dict(at=at, kind="sees", names=list(names)) for at, names in sights), dict(at=20, kind="left")]
    return dict(main=main, ben=[*ben, dict(at=20, kind="left")])


def state(**values):
    return [dict(at=6, kind="state", of="Ben", values=values)]


def test_a_player_who_comes_back_as_it_was():
    assert full(dropped(), RETURN, state(x=5, health=80)) == ([], [])
    found, unchecked = full(dropped(), RETURN)
    assert found == [] and unchecked == ["the state of ben after its return was only compared with what it had before, not with the server"]


def test_the_server_knows_what_happened_while_a_player_was_away():
    files = dropped(after=dict(x=5, health=60))
    assert full(files, RETURN, state(x=5, health=60))[0] == []      # somebody hit Ben meanwhile
    assert [one["text"] for one in full(files, RETURN)[0]] == ["ben came back with health 60, but it was 80"]
    assert [one["text"] for one in full(dropped(), RETURN, state(x=9, health=80))[0]] == ["ben came back with x 5, but the server has 9"]


def test_whether_the_others_see_a_player_who_is_away():
    # Mia meets Ben again a moment before Ben's own game is ready.
    gone = dropped(sights=[(3.2, []), (5.9, ["Ben"])])
    assert [(one["kind"], one["player"]) for one in full(gone, RETURN)[0]] == [("sight", "main")]
    hidden = dict(comeBack=dict(RETURN["comeBack"], stillSeen=False))
    assert full(gone, hidden)[0] == [] and [one["kind"] for one in full(dropped(), hidden)[0]] == ["sight"]
    assert any("main did not see it" in one for one in full(gone, dict(comeBack=dict(players=["ben"], settleSeconds=1)))[1])
    never_again = dropped(sights=[(6.2, [])])
    assert [one["text"] for one in full(never_again, RETURN)[0]] == ["main no longer sees ben after its return"]


def test_who_has_not_looked_yet_says_nothing_about_a_lost_connection():
    # The game shows the others in a window, and Mia opens it once Ben is back, or long after that.
    for first in (6.5, 9):
        files = dropped()
        files["main"] = [dict(at=0, kind="here", **{"as": "Mia"}), dict(at=first, kind="sees", names=["Ben"]), dict(at=20, kind="left")]
        found, unchecked = full(files, RETURN, state(x=5, health=80))
        assert found == [] and unchecked == ["whether main saw ben while it was away: the first look around came later"]
    # Somebody else who did look is still judged.
    files["cleo"] = [*here("Cleo", "Ben", "Mia")[:-1], dict(at=3.2, kind="sees", names=["Mia"]), dict(at=6.2, kind="sees", names=["Ben", "Mia"]), dict(at=20, kind="left")]
    files["main"][1]["names"] = files["ben"][1]["names"] = ["Ben", "Cleo", "Mia"]
    found, unchecked = full(files, RETURN, state(x=5, health=80))
    assert [(one["kind"], one["player"]) for one in found] == [("sight", "cleo")] and len(unchecked) == 1
    # First looked while Ben was back already and did not find Ben.
    files = dropped()
    files["main"] = [dict(at=0, kind="here", **{"as": "Mia"}), dict(at=6.5, kind="sees", names=[]), dict(at=9, kind="sees", names=["Ben"]), dict(at=20, kind="left")]
    assert [one["text"] for one in full(files, RETURN)[0]] == ["main no longer sees ben after its return"]


def test_a_return_that_was_not_tested_is_no_success():
    assert [one["text"] for one in full(dropped(back=None), RETURN)[0]] == ["ben lost its connection and never came back"]
    assert "never did" in full(dict(main=here("Mia", "Ben"), ben=here("Ben", "Mia")), RETURN)[0][0]["text"]
    assert "needed 3.0 s" in full(dropped(), dict(comeBack=dict(RETURN["comeBack"], withinSeconds=2)))[0][0]["text"]
    unchecked = full(dropped(back=3.5), dict(comeBack=dict(players=["ben"], settleSeconds=1)))[1]
    assert len(unchecked) == 2 and "comeBack.keep" in unchecked[0] and "back within 1 s" in unchecked[1]
    silent = dropped()
    silent["ben"] = [row for row in silent["ben"] if row["kind"] != "state"]
    assert "wrote no state" in full(silent, RETURN)[0][0]["text"]


# ---------- the lines ----------

@pytest.mark.parametrize("line", ["{", "[]", '{"kind":"here","as":"x"}', '{"at":1,"kind":"sees"}', '{"at":1,"kind":"did"}', '{"at":1,"kind":"other"}',
                                  '{"at":1,"kind":"fell","target":"a","owners":"Ben"}', '{"at":1,"kind":"state","values":{"x":"1"}}',
                                  '{"at":1,"kind":"fell","target":"a","owners":[],"hits":{"Ben":1}}'])
def test_a_line_that_says_nothing_is_a_finding(tmp_path, line):
    path = tmp_path / "ben.jsonl"
    path.write_text(line + "\n", encoding="utf-8")
    rows, problem = qa_players.read(path)
    assert rows == [] and problem.startswith("line 1 ")
    assert ("record", "ben") in [(one["kind"], one["player"]) for one in qa_players.judge({"ben": (rows, problem)}, ["ben"], {})[0]]


def test_a_line_that_is_being_written_waits(tmp_path):
    path = tmp_path / "ben.jsonl"
    path.write_text('{"at":1,"kind":"left"}\n{"at":2,"ki', encoding="utf-8")
    assert [row["kind"] for row in qa_players.read(path)[0]] == ["left"]
    qa_players._stamp(path, kind="gone", code=1)
    assert path.read_text(encoding="utf-8").splitlines()[1] == '{"at":2,"ki'


# ---------- the suite ----------

@pytest.fixture
def scene_of(suite, tmp_path):  # noqa: F811
    manifest, scene, case, execute, *_ = suite
    script = tmp_path / "guest.py"
    script.write_text(GUEST, encoding="utf-8")

    def add(ident, *guests, meets=None, **more):
        meets = meets or [dict(kind="here", **{"as": "Mia"}), dict(kind="sees", names=["Ben", "Cleo"]), dict(wait=guests[-1][0]), dict(kind="left")]
        case(ident, scenario=scene(ident, meets=meets, **more.pop("scene", {})),
             players=[dict(id=ident_, command=[sys.executable, str(script), *words]) for ident_, *words in guests], **more)
    return manifest, add, execute


BEN, CLEO = ("ben", "Ben", "Mia,Cleo"), ("cleo", "Cleo", "Mia,Ben")


@requires_posix_processes
def test_two_scenes_with_three_players_each_run_at_once_and_stay_apart(scene_of, suite, tmp_path):  # noqa: F811
    _, add, execute = scene_of
    add("one", BEN, CLEO)
    add("two", BEN, CLEO)
    suite[2]("alone")
    rows = execute("met")
    assert {name: row["status"] for name, row in rows.items()} == {"one": "passed", "two": "passed", "alone": "passed"}
    assert "players" not in rows["alone"] and "noAssertions" not in rows["one"]
    for name in ("one", "two"):
        folder = Path(rows[name]["runDir"]) / "players"
        assert {path.stem for path in folder.glob("*.jsonl")} == {"main", "ben", "cleo"} and (folder / "ben").is_dir()
        assert sum(row["kind"] == "here" for row in qa_players.read(folder / "ben.jsonl")[0]) == 1
        page = Path(rows[name]["players"]["page"]).read_text(encoding="utf-8")
        assert "Nothing was found." in page and "| cleo | did waved |" in page
    assert "## Several players" in (tmp_path / "met/summary.md").read_text(encoding="utf-8")


@requires_posix_processes
@pytest.mark.parametrize("guest,kind,words", [
    (("cleo", "Cleo", "Mia"), "unseen", "cleo never saw ben (Ben)"), (("cleo", "Cleo", "Mia,Ben", "7"), "gone", "cleo ended with code 7"),
    (("cleo", "Cleo", "-", "nothing"), "absent", "cleo never wrote that it is in the game"),
])
def test_what_the_main_player_did_not_notice_still_fails_the_case(scene_of, guest, kind, words):
    _, add, execute = scene_of
    add("one", BEN, guest)
    row = execute("met")["one"]
    assert row["status"] == "failed" and [one["kind"] for one in row["players"]["findings"]] == [kind]
    assert words in row["blockingLines"][0]["text"] and row["playerExit"] == 0


@requires_posix_processes
def test_a_main_player_that_fails_keeps_its_own_reason(scene_of):
    _, add, execute = scene_of
    line = "GREA-STEPS now one main blocked step=1 root=shop click= detail=waiting for player cleo to do waved; last: nothing yet"
    add("one", BEN, ("cleo", "Cleo", "Mia"), scene=dict(log=[line], exit=3))
    texts = [one["text"] for one in execute("met")["one"]["blockingLines"]]
    assert "cleo never saw ben" in texts[0] and texts[1] == line


@requires_posix_processes
def test_a_scene_nobody_can_run_is_refused_before_a_player_starts(scene_of, tmp_path):
    manifest, add, execute = scene_of
    add("one", BEN, ("ben", "Cleo", "Mia"))
    with pytest.raises(ValueError, match="same id"):
        execute("same")
    manifest["cases"][0]["players"][1].update(id="cleo", command=["guest", "{nowhere}"])
    with pytest.raises(ValueError, match="nowhere"):
        execute("place")
    manifest["cases"][0]["players"][1]["id"] = "main"
    with pytest.raises(ValueError, match="players"):
        execute("name")
    assert not (tmp_path / "same").exists()


@requires_posix_processes
def test_the_referee_asks_the_server_before_it_ends(scene_of, tmp_path):
    manifest, add, execute = scene_of
    add("one", BEN, CLEO, targets=[dict(target="stone")])
    script = tmp_path / "referee.py"
    script.write_text("""
import json, os, sys, time
from pathlib import Path
os.kill(json.loads(os.environ["SUITE_READY_JSON"])["pid"], 0) if "pid" in json.loads(os.environ["SUITE_READY_JSON"]) else None
folder = Path(os.environ["GREA_PLAYERS"])
assert os.environ["GREA_PLAYER"] == "server" and Path(sys.argv[1]).is_dir() and '"left"' in (folder / "ben.jsonl").read_text()
if sys.argv[2] == "yes": (folder / "server.jsonl").write_text(json.dumps(dict(at=time.time(), kind="fell", target="stone", owners=["Ben"])) + "\\n")
""", encoding="utf-8")
    case = manifest["cases"][0]
    case["referee"] = dict(command=[sys.executable, str(script), "{data}", "yes"])
    row = execute("told")["one"]
    assert row["status"] == "passed" and "| server | stone fell and belongs to Ben |" in Path(row["players"]["page"]).read_text(encoding="utf-8")
    case["referee"]["command"][-1] = "no"
    assert "file was not written" in execute("silent")["one"]["blockingLines"][0]["text"]


@pytest.mark.parametrize("more,words", [
    (dict(targets=[dict(target="stone", owners=["mia"])]), "no player mia"), (dict(comeBack=dict(players=["zoe"])), "no player zoe"),
    (dict(targets=[dict(target="a"), dict(target="a")]), "same name"), (dict(referee=dict(command=["x", "{nowhere}"])), "nowhere"),
])
@requires_posix_processes
def test_rules_nobody_can_follow_are_refused(scene_of, more, words):
    _, add, execute = scene_of
    add("one", BEN, CLEO, **more)
    with pytest.raises(ValueError, match=words):
        execute("refused")


@requires_posix_processes
def test_rules_for_several_players_need_them(suite):  # noqa: F811
    _, _, case, execute, *_ = suite
    case("one", targets=[dict(target="stone")])
    with pytest.raises(ValueError, match="targets needs players"):
        execute("refused")


# ---------- the Player side ----------

def test_the_player_and_the_suite_share_one_set_of_names():
    source = RUNTIME.read_text(encoding="utf-8")
    assert tuple(re.findall(r'"(\w+)"', re.search(r"WaitPlayerKeys = \{(.*?)\}", source).group(1))) == WAIT_PLAYER_KEYS
    assert f'PlayersEnv = "{qa_players.ENV}"' in source and f'"{qa_players.EVERYBODY}"' in source and f'MainPlayer = "{qa_players.MAIN}"' in source
    assert set(re.findall(r'case "(\w+)":', source)) == qa_players.KINDS.keys() - {"failed", "state"}     # nobody waits for these
    assert set(re.findall(r'WriteOwn\("(\w+)"', source)) | {"sees", "here"} <= qa_players.KINDS.keys()
    assert "GreaStepPlayers.cs" in qa_steps.RUNTIMES


@pytest.mark.parametrize("wait,ok", [
    ({"player": "ben", "did": "waved"}, True), ({"player": "all", "sees": "main"}, True), ({"player": "ben", "did": "hit", "times": 3}, True),
    ({"player": "main", "did": "waved"}, False), ({"player": "ben"}, False), ({"player": "ben", "did": "a", "sees": "b"}, False),
    ({"player": "ben", "sees": "main", "times": 2}, False), ({"did": "waved"}, False),
])
def test_what_a_step_and_a_condition_may_wait_for(tmp_path, wait, ok):
    step = tmp_path / "step.json"
    step.write_text(json.dumps(dict(id="s", steps=[dict(root="Field", waitPlayer=wait, tell="ready")])))
    walk = tmp_path / "walk.json"
    walk.write_text(json.dumps(dict(id="w", walk=dict(way="idle", seconds=9, until=dict(waitPlayer=wait)))))
    assert [qa_steps.check([path])["status"] for path in (step, walk)] == [("passed" if ok else "failed")] * 2


def test_the_fixture_names_what_every_defect_is_found_by():
    manifest = qa_progression._manifest(FIXTURE / "suite.json")
    assert qa_steps.check([FIXTURE / "scenarios"])["status"] == "passed"
    readme = (FIXTURE / "README.md").read_text(encoding="utf-8")
    assert all(f"`{case['id']}`" in readme for case in manifest["cases"])
