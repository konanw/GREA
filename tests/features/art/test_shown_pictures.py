"""Pictures loaded by name get their use from the windows that showed them in a test run."""

import json

import pytest

from grea.commands.interface import route
from grea.kernel.unity_version import PROJECT_VERSION_TEXT

from . import samples

LINE = "GREA-STEPS 2026-01-01T00:00:00Z case main "


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Game"
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "ProjectSettings/ProjectVersion.txt").write_text(PROJECT_VERSION_TEXT)
    for name, size in {"Art/hero": (200, 100), "Art/coin": (40, 40), "Art/unseen": (50, 50), "One/same": (60, 60), "Two/same": (60, 60), "Art/frame": (80, 80)}.items():
        samples.put(root, f"Assets/Game/{name}.png", samples.draw(name, size))
    for feature in ("Mail", "Shop"):
        samples.put(root, f"Assets/Game/UI/{feature}/{feature}Window.prefab", samples.prefab("Assets/Game/Art/frame.png"))
    return root


def run(root, *lines, contract="grea-qa-progression-results/1"):
    (root / "runs/one").mkdir(parents=True)
    (root / "runs/one/player.log").write_text("\n".join(("Other line", *lines)) + "\n", encoding="utf-8")
    (root / "results.json").write_text(json.dumps(dict(contract=contract, cases=[dict(id="one", runDir="runs/one", scenario="x")])), encoding="utf-8")
    return root


def listed(capsys, project, shown, output):
    code = route(["art", "inventory", "--project", str(project), "--shown", str(shown), "--output", str(output)])
    receipt = json.loads(capsys.readouterr().out)
    if not output.is_dir():
        return receipt["error"], code, None
    document = json.loads((output / "inventory.json").read_text(encoding="utf-8"))
    return document, code, {item["files"][0]["path"].removeprefix("Assets/Game/").removesuffix(".png"): item for item in document["items"]}


def test_shown_pictures_join_the_feature_of_their_window(tmp_path, project, capsys):
    shown = run(tmp_path / "suite", LINE + "pictures window=MailWindow list=coin@40x40|hero@100x50|same@60x60|missing@1x1",
                LINE + "pictures window=/Canvas/Layer/ShopWindow/List/Item list=coin@40x40", LINE + "pictures window=/Canvas/Effects list=unseen@50x50")
    document, code, items = listed(capsys, project, shown, tmp_path / "list")
    assert code == 0
    # Half the size is the same picture under an import limit; two windows make it half shared.
    assert (items["Art/hero"]["use"]["windows"], items["Art/hero"]["batch"]) == (["MailWindow"], "feature:Mail")
    assert (items["Art/coin"]["use"]["features"], items["Art/coin"]["batch"]) == (["Mail", "Shop"], "semi-shared")
    assert "hints" not in items["Art/coin"]
    # One name, two pictures: a clue on both, a use on neither.
    for name in ("One/same", "Two/same"):
        assert "windows" not in items[name]["use"] and items[name]["hints"]["windows"] == ["MailWindow"]
    assert "windows" not in items["Art/unseen"]["use"]
    assert next(row for row in document["followUps"] if row["code"] == "ART_SHOWN")["count"] == 2


def test_a_name_of_another_shape_is_another_picture(tmp_path, project, capsys):
    shown = run(tmp_path / "suite", LINE + "pictures window=MailWindow list=hero@100x100|coin@400x400")
    _, _, items = listed(capsys, project, shown, tmp_path / "list")
    assert "windows" not in items["Art/hero"]["use"] and "windows" not in items["Art/coin"]["use"]


def test_a_run_without_the_log_says_so(tmp_path, project, capsys):
    document, code, _ = listed(capsys, project, run(tmp_path / "suite"), tmp_path / "list")
    assert code == 0 and next(row for row in document["followUps"] if row["code"] == "ART_SHOWN_MISSING")["count"] == 1
    error, code, _ = listed(capsys, project, run(tmp_path / "other", contract="x"), tmp_path / "no")
    assert (code, error["code"]) == (3, "ART_SHOWN")
