"""The sample game examples/firefly-ferry without Unity: its tables, its test scenarios, and whether it can be played from start to end."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re

import pytest

from grea.commands.interface import route
from grea.development.battle import simulate
from grea.development.configuration_v3 import generate, validate

from dotnet_sdk import require_sdk

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples/firefly-ferry"
PROJECT = EXAMPLE / "Project"
CONTENT = PROJECT / "Assets/Game/Content"


def script(name):
    spec = importlib.util.spec_from_file_location("firefly_ferry_" + name, EXAMPLE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def sdk():
    chosen = require_sdk()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(simulate, "resolve_toolchain", lambda: chosen.tools)
        yield


def test_tables_are_correct_and_the_classes_belong_to_the_schema(tmp_path):
    schema = json.loads((PROJECT / "Tools/Config/game.schema.json").read_text(encoding="utf-8"))
    text = script("config").joined(PROJECT)
    assert validate(schema, text.encode())["diagnostics"] == []
    generate(PROJECT / "Tools/Config/game.schema.json", tmp_path / "made", "framework")
    assert (tmp_path / "made/ConfigurationDtos.g.cs").read_bytes() == (PROJECT / "Assets/Game/Scripts/Domain/Config/GameConfig.g.cs").read_bytes(), "run examples/firefly-ferry/config.py"
    wrong = text.replace('"mist": "toad"', '"mist": "nobody"')
    assert wrong != text and validate(schema, wrong.encode())["diagnostics"]


def test_players_who_upgrade_finish_the_game_and_the_levels_get_harder(sdk):
    result = script("campaign").play(PROJECT, 60)
    first = [row["firstTry"] for row in result["levels"]]
    assert result["finished"] == 60
    assert min(first[:3]) >= 95, first
    assert 35 <= first[9] <= 85 and first[9] < first[5], first
    assert all(25 <= row["seconds"] <= 150 for row in result["levels"]), result["levels"]


def test_purchases_and_advertisements_leave_the_game_of_everybody_else_as_it_was(sdk):
    """Nobody has to pay: these are the first-try shares of the first release, before there was anything to buy."""
    play = script("campaign").play
    first = lambda *extras: [row["firstTry"] for row in play(PROJECT, 400, extras=extras)["levels"]]
    free = first()
    assert free == [100, 100, 100, 94, 82.5, 91.5, 89.8, 84.5, 79.8, 77.5]
    assert all(more >= less for extras in (("ads",), ("pack",)) for more, less in zip(first(*extras), free))


def test_growth_is_needed(sdk):
    assert script("campaign").play(PROJECT, 12, spend=False)["finished"] == 0


def test_battle_simulation_runs_from_its_specification(sdk, tmp_path):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route(["qa", "battle-simulate", "--project", str(PROJECT), "--spec", "Tools/Battle/battle.json", "--output", str(tmp_path / "out"), "--level", "1..2", "--battles", "20"])
    assert code == 0, output.getvalue()[:2000]


def test_step_scenarios_are_valid():
    with contextlib.redirect_stdout(io.StringIO()) as output:
        code = route(["qa", "steps-check", "--scenarios", str(PROJECT / "Tools/QA/scenarios"), "--extension", str(PROJECT / "Tools/QA/steps-extension.json")])
    assert code == 0, output.getvalue()[:2000]


def test_every_asset_has_its_meta_file_and_no_meta_is_left_over():
    files = [path for path in (PROJECT / "Assets").rglob("*") if path.name != ".DS_Store"]
    missing = [path for path in files if path.suffix != ".meta" and not path.with_name(path.name + ".meta").exists()]
    assert missing == []
    left = [path for path in files if path.suffix == ".meta" and not path.with_suffix("").exists()]
    assert left == []


def test_every_sound_the_game_asks_for_is_there():
    code = "\n".join(path.read_text(encoding="utf-8") for path in (PROJECT / "Assets/Game/Scripts").rglob("*.cs"))
    asked = {*re.findall(r'(?:Sounds\.Play|Sounds\.Music)\("([a-z-]+)"\)', code), *re.findall(r'string (?:openSound|sound) = "([a-z-]+)"', code)}
    asked |= {"skill-" + one["pattern"] for one in json.loads((CONTENT / "Config/crew.json").read_text(encoding="utf-8"))}
    for name, takes in re.findall(r'\["([a-z-]+)"\] = (\d)', (PROJECT / "Assets/Game/Scripts/Services/Sounds.cs").read_text(encoding="utf-8")):
        asked |= {name, *(f"{name}-{take}" for take in range(2, int(takes) + 1))}
    there = {path.stem for path in (CONTENT / "Audio").glob("*.ogg")}
    assert asked <= there, asked - there
    assert len(there) == 44


def test_create_makes_a_project_with_the_framework(tmp_path):
    project = script("create").create(tmp_path / "Ferry", tests=True)
    assert (project / "Packages/com.grea.framework/package.json").is_file()
    assert (project / "Assets/Game/Tests/Player/GreaStepRunner.cs").is_file()
