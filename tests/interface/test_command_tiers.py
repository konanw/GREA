"""The default listing shows common commands by task. Everything a program reads stays complete and unchanged."""

import contextlib
import io
import json
import subprocess
import sys

import pytest

from grea.application import dispatch
from grea.commands.catalog import commands
from grea.commands.interface import route
from grea.common import package_root
from grea.features.catalog import MODULES
from grea.features.common_commands import COMMON

ENTRIES = [entry for _, entries in COMMON for entry in entries]


def text(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route(["commands", *args])
    assert code == 0
    return output.getvalue()


def committed():
    return json.loads((package_root() / "schemas/commands.json").read_text(encoding="utf-8"))


def overview():
    """The module lines that were the whole default output before common commands were listed."""
    return [f"{module:10} {sum(key[0] == module for key in commands()):3}  {label}" for module, label in MODULES.items()]


def test_every_common_command_exists_once_and_has_a_short_description():
    names = [(module, action) for module, action, _ in ENTRIES]
    assert not set(names) - commands().keys(), "Remove or rename these in grea.features.common_commands"
    assert len(names) == len(set(names)) and len({task for task, _ in COMMON}) == len(COMMON)
    for module, action, description in ENTRIES:
        assert description.strip() == description and 0 < len(description) <= 45 and "\n" not in description, (module, action)
    # A default list that keeps growing is no longer a default list.
    assert len(names) <= 80


def test_retired_commands_are_not_recommended():
    from grea.development.server_go import RETIRED

    assert not {("server", action) for action in RETIRED} & {(module, action) for module, action, _ in ENTRIES}


def test_default_listing_shows_the_flows_first_and_only_common_commands():
    lines = text().splitlines()
    shown = [line.split()[1:3] for line in lines if line.startswith("  grea ")]
    assert shown == [[module, action] for module, action, _ in ENTRIES]
    assert [action for module, action in shown if module == "workflow"][:4] == ["to-project", "run-status", "run-resume", "run-stop"]
    assert all(module == "workflow" for module, _ in shown[:4])
    tasks = [task for task, _ in COMMON]
    assert [line for line in lines if line in tasks] == tasks
    assert f"全部模块（共 {len(commands())} 个命令）" in lines


def test_default_listing_keeps_the_previous_module_lines():
    lines = text().splitlines()
    start = lines.index(overview()[0])
    assert lines[start:start + len(MODULES)] == overview()


def test_all_lists_every_command_below_its_module():
    lines = text("--all").splitlines()
    assert [line for line in lines if not line.startswith("  ")] == overview()
    assert sorted(line.strip() for line in lines if line.startswith("  ")) == sorted(
        f"grea {module} {action}" for module, action in commands())


@pytest.mark.parametrize("module", MODULES)
def test_module_listings_stay_complete(module):
    expected = [f"usage: grea {module} ACTION [parameters]",
                *(f"grea {module} {action}" for owner, action in sorted(commands()) if owner == module)]
    assert text(module).splitlines() == text(module, "--all").splitlines() == expected


def test_one_command_can_be_inspected_whether_common_or_not():
    common = {(module, action) for module, action, _ in ENTRIES}
    for key in (("source", "convert"), ("code", "rewrite-cut")):
        assert text(*key) == commands()[key].format_help()
    assert ("source", "convert") in common and ("code", "rewrite-cut") not in common


def test_machine_readable_catalogs_are_complete_and_carry_no_tier():
    catalog = committed()
    assert json.loads(text("--json")) == json.loads(text("--all", "--json")) == catalog
    assert len(catalog["commands"]) == len(commands())
    assert dispatch("command_catalog", {})["result"] == catalog
    one = json.loads(text("source", "convert", "--json"))["commands"]
    assert one == [row for row in catalog["commands"] if (row["module"], row["action"]) == ("source", "convert")]


@pytest.mark.parametrize("processors", [1, 128])
def test_the_catalog_is_the_same_on_every_computer(processors):
    """A default worked out from the computer would make the committed catalog wrong everywhere else."""
    code = f"import os, json; os.cpu_count = lambda: {processors}; from grea.commands.interface import inventory; print(json.dumps(inventory()))"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(done.stdout)["commands"] == committed()["commands"]


def test_the_listing_is_printed_by_the_installed_entry_point():
    run = subprocess.run([sys.executable, "-m", "grea.cli", "commands"], capture_output=True, encoding="utf-8",
                         check=True)
    assert run.stdout == text() and not run.stderr


def test_input_without_a_field_is_refused_in_words(tmp_path, capsys):
    from grea.commands.interface import run_command
    (tmp_path / "ledger.json").write_text('{"methods": []}', encoding="utf-8")
    assert run_command("code", "bindings-index", ["--ledger", str(tmp_path / "ledger.json"), "--output", str(tmp_path / "out")]) == 2
    told = json.loads(capsys.readouterr().out)
    assert told["status"] == "error" and told["diagnostics"].startswith("The input has no 'mappings'")
