"""The first test of a project is made from what its Player showed at startup."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.qa_progression import MANIFEST
from grea.development import qa_starter, qa_steps


def button(name, since, reachable=True, text=""):
    return dict(root="Canvas", name=name, path="/" + name, text=text, reachable=reachable, since=since)


def seen(*buttons):
    return dict(contract="grea-steps-outline/1", roots=["Canvas"], buttons=list(buttons), texts=[])


def test_it_waits_for_the_button_that_was_there_longest(tmp_path):
    made = qa_starter.write(tmp_path / "first", seen(button("Behind", 1, False), button("Banner", 9), button("Start", 2, text="开始")), "/a/My.app", "750x1334")
    suite = json.loads(Path(made["suite"]).read_text(encoding="utf-8"))
    scenario = json.loads((tmp_path / "first/first.json").read_text(encoding="utf-8"))
    assert scenario["steps"][0]["visible"] == ["Start"] and scenario["steps"][0]["root"] == "Canvas"
    assert "click" not in scenario["steps"][0]  # Nobody can know yet what a button does.
    assert made["buttons"] == ["Banner", "Start（开始）"] and made["save"] is None
    assert suite["runner"]["app"] == "/a/My.app" and suite["runner"]["save"]["file"] == qa_starter.UNKNOWN_SAVE
    Draft202012Validator(MANIFEST).validate(suite)
    assert qa_steps.check([tmp_path / "first/first.json"])["status"] == "passed"


def test_files_of_the_project_stay_and_only_the_player_is_renewed(tmp_path):
    qa_starter.write(tmp_path, seen(), "/old/My.app", "750x1334")
    (tmp_path / "first.json").write_text('{"id": "mine", "steps": [{"root": "Canvas"}]}')
    qa_starter.write(tmp_path, seen(button("Start", 1)), "/new/My.app", "750x1334")
    assert json.loads((tmp_path / "first.json").read_text())["id"] == "mine"
    assert json.loads((tmp_path / "suite.json").read_text())["runner"]["app"] == "/new/My.app"


def test_the_save_is_named_only_when_it_is_clear(tmp_path):
    folder = tmp_path / "home/Library/Application Support/org.example.game"
    folder.mkdir(parents=True)
    (folder / "save.v1").write_text('grea-save:1\nchecksum\n{"coins": 1}')
    (folder / "picture.png").write_bytes(b"\x89PNG\xff")
    (folder.parent / "Unity").mkdir()
    (folder.parent / "Unity/values.json").write_text("{}")
    save = qa_starter.write(tmp_path / "a", seen(), "/My.app", "750x1334", tmp_path / "home")["save"]
    assert save == dict(file="Library/Application Support/org.example.game/save.v1", format="grea-save")
    (folder / "other.json").write_text('{"x": 1}')
    assert qa_starter.write(tmp_path / "b", seen(), "/My.app", "750x1334", tmp_path / "home")["save"] is None


def test_a_screen_without_names_is_no_outline(tmp_path):
    path = tmp_path / "outline.json"
    assert qa_starter.outline(None) is None and qa_starter.outline(path) is None
    path.write_text(json.dumps(dict(contract="grea-steps-outline/1", roots=[], buttons=[], texts=[])))
    assert qa_starter.outline(path) is None
    path.write_text(json.dumps(seen()))
    assert qa_starter.outline(path)["roots"] == ["Canvas"]
