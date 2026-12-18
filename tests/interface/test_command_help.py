"""Public command help is shared by CLI discovery and the MCP catalog."""

import contextlib
import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from grea.commands.interface import inventory, route
from grea.contracts.project_layout import VERSION
from grea.recovery.layout.standard import VERSION as RECOVERY_LAYOUT


# ! marks a historically required parameter with blank help. Lower the ceiling when removing allowances.
MAX_HELP_DEBT = 1420
DEBT_FILE = Path(__file__).with_name("command-help-debt.json")


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route(args)
    return code, output.getvalue()


@pytest.mark.parametrize(
    "module, action, terms",
    [
        ("project", "adopt-plan", ("First adoption", "adoption-plan.json", "adopt-apply")),
        ("code", "rewrite-plan", ("--source unity", "Cocos", "rewrite-status")),
        ("code", "rewrite-apply", ("serializedTypes.edits", "journal.json", "before/after", "--expect-plan")),
        ("source", "convert", ("Unity container", "Creator bundle", "Image resources", "--recipe", "--resume")),
    ],
)
def test_help_and_catalog_share_prerequisites(module, action, terms):
    _, direct = cli(module, action, "--help")
    _, lookup = cli("commands", module, action)
    _, machine = cli("commands", module, action, "--json")
    _, tool = cli("system", "command-catalog", "--module", module, "--action", action)
    data = json.loads(machine)["commands"][0]
    assert json.loads(tool)["result"]["result"]["commands"] == [data]
    assert direct == lookup
    assert " ".join(data["description"].split()) in " ".join(direct.split())
    for key in ("conditions", "inputs", "effects", "nextSteps"):
        assert data[key]
        for entry in data[key]:
            assert " ".join(entry.split()) in " ".join(direct.split())
    for term in terms:
        assert term in " ".join(direct.split())
    assert all(field.get("help", "").strip() for field in data["parameters"])


def test_parent_help_is_the_child_description_for_public_cli():
    data = inventory("source", "inspect-unity")["commands"][0]
    _, output = cli("source", "inspect-unity", "--help")
    assert data["description"] in " ".join(output.split())


def test_layout_help_uses_the_current_layout_contract():
    data = inventory("source", "convert")["commands"][0]
    fields = {field["name"]: field["help"] for field in data["parameters"] if field.get("help")}
    assert VERSION == RECOVERY_LAYOUT
    assert VERSION in fields["layout"]
    assert VERSION in fields["format"]


@pytest.mark.parametrize(
    "flags, missing",
    [
        ([], "--source, --target and --out"),
        (["--source-family", "unity"], "--target unity6"),
        (["--source-family", "unity", "--target", "unity6"], "--source and --out"),
        (["--target", "unity6"], "--source or --input-set"),
        (["--source-family", "egret", "--target", "unity6"], "--source or --input-set"),
        (["--recipe", "recipe.json"], "--recipe requires --out"),
    ],
)
def test_convert_reports_missing_inputs_without_creating_output(tmp_path, monkeypatch, flags, missing):
    monkeypatch.chdir(tmp_path)
    code, output = cli("source", "convert", *flags)
    receipt = json.loads(output)
    assert (code, receipt["status"], receipt["result"]) == (2, "error", None)
    assert missing in receipt["diagnostics"]
    assert not list(tmp_path.iterdir())


def test_freeze_unity_handoff_describes_all_required_inputs():
    data = inventory("source", "freeze-unity-handoff")["commands"][0]
    _, output = cli("source", "freeze-unity-handoff", "--help")
    required = {field["name"]: field.get("help", "") for field in data["parameters"] if field["required"]}
    assert set(required) == {"candidate", "texture-cache", "source-manifest", "source-root", "expected-manifest", "output"}
    for help_text in required.values():
        assert help_text.strip()
        assert " ".join(help_text.split()) in " ".join(output.split())


def test_reuse_source_stages_help_explains_how_to_recompute():
    data = inventory("source", "convert")["commands"][0]
    help_text = next(field["help"] for field in data["parameters"] if field["name"] == "reuse-source-stages")
    _, output = cli("source", "convert", "--help")
    assert "names-v1" not in help_text
    assert "recompute" in help_text.lower()
    assert "omit this option" in help_text
    assert "new output directory" in help_text
    assert " ".join(help_text.split()) in " ".join(output.split())


@pytest.fixture
def optional_help_debt(tmp_path, monkeypatch):
    field = {"name": "scope", "required": False}
    data = {"commands": [{"module": "test", "action": "inspect",
                         "description": "Inspect inputs", "parameters": [field]}]}
    path = tmp_path / DEBT_FILE.name
    path.write_text(json.dumps({"test inspect": "scope"}), encoding="utf-8")
    monkeypatch.setitem(globals(), "inventory", lambda: data)
    monkeypatch.setitem(globals(), "DEBT_FILE", path)
    return field


@pytest.mark.parametrize(
    "change, message",
    [
        ({"help": "Paths to inspect."}, "Remove stale help allowances"),
        ({"required": True}, "Add help before making these parameters required"),
    ],
)
def test_help_debt_rejects_stale_allowance_and_required_upgrade(optional_help_debt, change, message):
    optional_help_debt.update(change)
    with pytest.raises(AssertionError, match=message):
        test_no_new_blank_command_help()


def test_help_debt_count_cannot_exceed_the_limit(optional_help_debt, monkeypatch):
    monkeypatch.setitem(globals(), "MAX_HELP_DEBT", 0)
    with pytest.raises(AssertionError, match="Help debt exceeds"):
        test_no_new_blank_command_help()


def allowance_entries(allowances):
    return [(action, field) for action, fields in allowances.items() for field in fields.split()]


def allowance_keys(entries):
    return {(action, field.removeprefix("!")) for action, field in entries}


def test_help_debt_only_removes_allowances_from_base():
    base = os.environ.get("GREA_HELP_DEBT_BASE")
    if not base and os.environ.get("GITHUB_BASE_REF"):
        base = f"origin/{os.environ['GITHUB_BASE_REF']}"
    if not base:
        pytest.skip("No target Git ref. Set GREA_HELP_DEBT_BASE to compare allowance identities.")
    root = DEBT_FILE.resolve().parents[2]
    previous = json.loads(subprocess.check_output(
        ["git", "show", f"{base}:tests/interface/{DEBT_FILE.name}"], cwd=root
    ))
    current = json.loads(DEBT_FILE.read_text(encoding="utf-8"))
    added = allowance_keys(allowance_entries(current)) - allowance_keys(allowance_entries(previous))
    assert not added, f"Add help instead of adding allowances to the baseline: {sorted(added)}"


def test_no_new_blank_command_help():
    entries = allowance_entries(json.loads(DEBT_FILE.read_text(encoding="utf-8")))
    recorded = allowance_keys(entries)
    recorded_required = {(action, field[1:]) for action, field in entries if field.startswith("!")}
    assert len(recorded) == len(entries), "Remove duplicate help allowances"
    assert len(recorded) <= MAX_HELP_DEBT, f"Help debt exceeds the limit of {MAX_HELP_DEBT}"

    blank = set()
    required = set()
    for row in inventory()["commands"]:
        action = f"{row['module']} {row['action']}"
        if not row["description"].strip():
            blank.add((action, "$description"))
        for field in row["parameters"]:
            if not field.get("help", "").strip():
                key = action, field["name"]
                blank.add(key)
                if field["required"]:
                    required.add(key)

    assert not blank - recorded, f"Add meaningful help for these new blanks: {sorted(blank - recorded)}"
    assert not recorded - blank, f"Remove stale help allowances: {sorted(recorded - blank)}"
    assert not required - recorded_required, (
        f"Add help before making these parameters required: {sorted(required - recorded_required)}"
    )
    assert not recorded_required - required, (
        f"Remove obsolete required markers: {sorted(recorded_required - required)}"
    )
