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
    return [(one["kind"], one["player"]) for one in qa_players.judge({name: (rows, None) for name, rows in files.items()}, list(files), see)]


# ---------- the verdict ----------

def test_three_players_who_see_each_other_are_fine():
    assert judged(main=here("Mia", "Ben", "Cleo"), ben=here("Ben", "Cleo", "Mia"), cleo=here("Cleo", "Ben", "Mia")) == []


def test_one_who_is_not_seen_is_named_with_the_one_who_missed_it():
    files = dict(main=here("Mia", "Ben", "Cleo"), ben=here("Ben", "Mia"), cleo=here("Cleo", "Ben", "Mia"))
    assert judged(**files) == [("unseen", "ben")] and judged(see=False, **files) == []
    text = qa_players.judge({name: (rows, None) for name, rows in files.items()}, list(files), True)[0]["text"]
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
    found = qa_players.judge({"main": (here("Mia", at=4), None), "ben": (rows, None)}, ["main", "ben"], True)
    assert [(one["kind"], one["text"]) for one in found] == [("gone", "ben ended with code 3 before it had finished; last: did waved")]


@pytest.mark.parametrize("line", ["{", "[]", '{"kind":"here","as":"x"}', '{"at":1,"kind":"sees"}', '{"at":1,"kind":"did"}', '{"at":1,"kind":"other"}'])
def test_a_line_that_says_nothing_is_a_finding(tmp_path, line):
    path = tmp_path / "ben.jsonl"
    path.write_text(line + "\n", encoding="utf-8")
    rows, problem = qa_players.read(path)
    assert rows == [] and problem.startswith("line 1 ")
    assert ("record", "ben") in [(one["kind"], one["player"]) for one in qa_players.judge({"ben": (rows, problem)}, ["ben"], True)]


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


# ---------- the Player side ----------

def test_the_player_and_the_suite_share_one_set_of_names():
    source = RUNTIME.read_text(encoding="utf-8")
    assert tuple(re.findall(r'"(\w+)"', re.search(r"WaitPlayerKeys = \{(.*?)\}", source).group(1))) == WAIT_PLAYER_KEYS
    assert f'PlayersEnv = "{qa_players.ENV}"' in source and f'"{qa_players.EVERYBODY}"' in source and f'MainPlayer = "{qa_players.MAIN}"' in source
    assert set(re.findall(r'case "(\w+)":', source)) == qa_players.KINDS - {"failed"}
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
