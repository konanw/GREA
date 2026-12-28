"""Every kind of damage has a small made-up project that shows it; the same project without the damage must be clean."""
import json
import subprocess
import sys

import pytest

from grea.development.merge_check import check
from grea.development.merge_check_text import structure
from grea.kernel.errors import DevelopmentError

HEAD = "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n"
GUIDS = {name: f"{number:032x}" for number, name in enumerate(("Assets/Ui", "Assets/Ui/Card.prefab", "Assets/Ui/Shelf.prefab", "Assets/Ui/Room.unity", "Assets/Ui/Red.mat",
                                                               "Assets/Ui/Shelf.cs", "Packages/com.demo.kit/package.json"), 0xA0)}
CARD, SHELF = GUIDS["Assets/Ui/Card.prefab"], GUIDS["Assets/Ui/Shelf.prefab"]

CARD_TEXT = HEAD + """--- !u!1 &100
GameObject:
  m_ObjectHideFlags: 0
  m_Component:
  - component: {fileID: 200}
  - component: {fileID: 300}
  m_Name: Card
--- !u!4 &200
Transform:
  m_GameObject: {fileID: 100}
  m_LocalPosition: {x: 0, y: 0, z: 0}
  m_Children: []
  m_Father: {fileID: 0}
--- !u!114 &300
MonoBehaviour:
  m_GameObject: {fileID: 100}
  m_Script: {fileID: 11500000, guid: 000000000000000000000000000000a5, type: 3}
  title: "A long text that Unity folds: it goes on
    title: here, and

    title: here"
  hint: 'It''s folded too

    hint: like this'
  pairs:
  - first:
      : Any
    second:
      enabled: 0
  - first:
      Editor: Editor
    second:
      enabled: 1
  - -3
  numbers:
    -1: 2
    1: 2
"""


def override(ident, guid, name, value):
    return f"""    - target: {{fileID: {ident}, guid: {guid}, type: 3}}
      propertyPath: {name}
      value: {value}
      objectReference: {{fileID: 0}}
"""


def instance(ident, guid, overrides):
    return f"""--- !u!1001 &{ident}
PrefabInstance:
  m_ObjectHideFlags: 0
  m_Modification:
    m_TransformParent: {{fileID: 0}}
    m_Modifications:
{overrides}    m_RemovedComponents: []
  m_SourcePrefab: {{fileID: 100100000, guid: {guid}, type: 3}}
"""


NAME, COLOR = override(100, CARD, "m_Name", "First"), override(300, CARD, "title", '"red: \\u7ea2"')
SHELF_TEXT = HEAD + instance(7000, CARD, NAME + COLOR)
# The Card inside the Shelf is reached with the instance ID combined with its own ID.
ROOM_TEXT = HEAD + instance(8000, SHELF, override(7000 ^ 100, SHELF, "m_IsActive", "0"))


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def replace(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert text.count(old) >= 1
    write(path, text.replace(old, new, 1))


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Game"
    files = {"Assets/Ui/Card.prefab": CARD_TEXT, "Assets/Ui/Shelf.prefab": SHELF_TEXT, "Assets/Ui/Room.unity": ROOM_TEXT,
             "Assets/Ui/Red.mat": HEAD + "--- !u!21 &2100000\nMaterial:\n  m_Name: Red\n", "Assets/Ui/Shelf.cs": "// <<<<<<< is how a conflict starts\nclass Shelf {}\n",
             "Packages/com.demo.kit/package.json": "{}\n"}
    for name, text in files.items():
        write(root / name, text)
    for name, guid in GUIDS.items():
        write(root / f"{name}.meta", f"fileFormatVersion: 2\nguid: {guid}\n{'folderAsset: yes' if name == 'Assets/Ui' else 'DefaultImporter:'}\n  userData: \n")
    write(root / "Packages/manifest.json", "{}\n")
    write(root / "ProjectSettings/TagManager.asset", HEAD + "--- !u!78 &1\nTagManager:\n  tags: []\n")
    write(root / "Assets/.hidden/x.txt", "=======\n")
    write(root / "Assets/Samples~/x.txt", "not imported\n")
    return root


def git(folder, *arguments):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false", *arguments],
                   check=True, capture_output=True)


def commit(project):
    if not (project / ".git").exists():
        git(project, "init", "-q")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "x")


def rows(result):
    return [(row["rule"], row["file"], row["line"]) for row in result["problems"]]


def test_a_good_project_is_clean_and_not_changed(project):
    before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
    result = check(project)
    assert (result["status"], result["problems"], result["skipped"]) == ("ok", [], {})
    assert before == {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}


def test_windows_line_ends_are_clean(project):
    for path in project.rglob("*"):
        if path.is_file():
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert check(project)["problems"] == []


@pytest.mark.parametrize("file, old, new, expected", [
    ("Card.prefab", "  m_Children: []\n", "  m_Children: []\n  m_Children: []\n", [("duplicate-field", 15)]),
    ("Card.prefab", "      enabled: 0\n", "      enabled: 0\n      enabled: 0\n", [("duplicate-field", 32)]),
    ("Red.mat", "  m_Name: Red\n", "  m_Name: Red\n--- !u!21 &2100000\nMaterial:\n  m_Name: Blue\n", [("duplicate-id", 6)]),
    ("Red.mat", "Material:\n  m_Name: Red\n", "", [("broken-structure", 3)]),
    ("Red.mat", "  m_Name: Red\n", "  m_Name: Red\n, type: 3}\n", [("broken-structure", 6)]),
    ("Card.prefab", "  - component: {fileID: 200}\n", "  - component: {fileID: 201}\n", [("missing-object", 7)]),
    ("Card.prefab", "  - component: {fileID: 300}\n", "  - component: {fileID: 200}\n", [("missing-object", 8)]),
    ("Card.prefab", "  m_Father: {fileID: 0}\n", "  m_Father: {fileID: 9}\n", [("missing-object", 15)]),
    ("Shelf.prefab", "      value: First\n", "", [("torn-override", 9)]),
    ("Shelf.prefab", "      value: First\n", "      value: First\n      value: Second\n", [("torn-override", 9)]),
    ("Shelf.prefab", NAME, NAME + NAME.replace("First", "Second"), [("duplicate-override", 13)]),
    ("Red.mat", "  m_Name: Red\n", "<<<<<<< ours\n  m_Name: Red\n=======\n  m_Name: Blue\n>>>>>>> theirs\n", [("conflict", 5)]),
    ("Red.mat", "  m_Name: Red\n", "  m_Name: Red\n=======\n", [("conflict", 6)]),
    ("Shelf.cs", "class", "<<<<<<< ours\nclass", [("conflict", 2)]),
    # Git writes longer markers for a conflict inside the common ancestor.
    ("Card.prefab.meta", "guid: ", "<<<<<<<<< ours:a.meta\nguid: ", [("conflict", 2)]),
    ("Red.mat.meta", "DefaultImporter:\n", f"guid: {'e' * 32}\nDefaultImporter:\n", [("duplicate-field", 3)]),
    ("Red.mat.meta", "guid: ", "guid: x", [("broken-meta", 1)]),
])
def test_each_kind_of_damage_inside_one_file(project, file, old, new, expected):
    replace(project / "Assets/Ui" / file, old, new)
    result = check(project)
    assert rows(result) == [(rule, f"Assets/Ui/{file}", line) for rule, line in expected]
    assert result["status"] == "partial" and all(row["reason"] and row["fix"] for row in result["problems"])


def test_values_are_never_taken_for_fields():
    assert structure(CARD_TEXT) == []
    assert structure("Map:\n  data:\n    first: 1\n  data:\n    first: 2\n") == []  # Unity 4 maps


def test_an_override_of_a_deleted_object(project):
    replace(project / "Assets/Ui/Card.prefab", "&300", "&301")
    replace(project / "Assets/Ui/Card.prefab", "fileID: 300", "fileID: 301")
    result = check(project)
    assert rows(result) == [("stale-override", "Assets/Ui/Shelf.prefab", 13)]
    assert "Card.prefab" in result["problems"][0]["reason"] and "title" in result["problems"][0]["reason"]


def test_an_override_through_a_nested_prefab(project):
    for old, new in (("&100", "&101"), ("fileID: 100", "fileID: 101"), ("fileID: 100", "fileID: 101")):
        replace(project / "Assets/Ui/Card.prefab", old, new)
    assert rows(check(project)) == [("stale-override", "Assets/Ui/Room.unity", 9), ("stale-override", "Assets/Ui/Shelf.prefab", 9)]


def test_an_object_added_to_a_deleted_one(project):
    replace(project / "Assets/Ui/Shelf.prefab", "    m_RemovedComponents: []\n", f"""    m_RemovedComponents: []
    m_AddedGameObjects:
    - targetCorrespondingSourceObject: {{fileID: 999, guid: {CARD}, type: 3}}
      insertIndex: -1
      addedObject: {{fileID: 0}}
""")
    assert rows(check(project)) == [("stale-override", "Assets/Ui/Shelf.prefab", 19)]


def test_a_source_that_is_not_in_the_project_is_not_judged(project):
    (project / "Assets/Ui/Card.prefab").unlink()
    (project / "Assets/Ui/Card.prefab.meta").unlink()
    assert check(project)["problems"] == []


def test_a_source_saved_in_binary_form_is_not_judged(project):
    (project / "Assets/Ui/Card.prefab").write_bytes(b"\0\0\0\0binary")
    assert check(project)["problems"] == []
    write(project / "Assets/Ui/Card.prefab", "version https://git-lfs.example/spec/v1\nsize 5\n")
    assert check(project)["problems"] == []


def test_large_projects_are_read_by_several_processes(project, monkeypatch):
    replace(project / "Assets/Ui/Card.prefab", "&300", "&301")
    alone = check(project)
    monkeypatch.setattr("grea.development.merge_check.POOL_BYTES", 0)
    monkeypatch.setattr("grea.development.merge_check.WORKERS", 2)
    assert check(project)["problems"] == alone["problems"] != []


def test_lost_halves_and_shared_guids(project):
    (project / "Assets/Ui/Red.mat").unlink()
    (project / "Assets/Ui/Shelf.cs.meta").unlink()
    write(project / "Assets/Ui/Copy.txt", "x")
    write(project / "Assets/Ui/Copy.txt.meta", f"fileFormatVersion: 2\nguid: {CARD}\n")
    write(project / "Assets/Empty.meta", f"fileFormatVersion: 2\nguid: {'f' * 32}\nfolderAsset: yes\n")  # Git keeps no empty folder
    write(project / "Assets/New/a.txt", "x")
    result = check(project)
    assert rows(result) == [("duplicate-guid", "Assets/Ui/Copy.txt.meta", 2), ("meta-without-asset", "Assets/Ui/Red.mat.meta", None),
                            ("asset-without-meta", "Assets/New", None), ("asset-without-meta", "Assets/New/a.txt", None),
                            ("asset-without-meta", "Assets/Ui/Shelf.cs", None)]
    assert "Card.prefab" in result["problems"][0]["reason"] and result["skipped"] == {"metaOfEmptyFolder": 1}


def test_files_that_git_ignores_need_no_other_half(project):
    write(project / ".gitignore", "*.png\n/Assets/Made/*\n")
    write(project / "Assets/Ui/Big.png.meta", f"fileFormatVersion: 2\nguid: {'f' * 32}\n")
    write(project / "Assets/Made/a.txt", "x")
    commit(project)
    result = check(project)
    assert result["problems"] == [] and result["skipped"] == {"ignoredByGit": 3}
    git(project, "add", "-f", "Assets/Made/a.txt")  # kept in Git in spite of the rule, so its .meta is missing
    assert rows(check(project)) == [("asset-without-meta", "Assets/Made", None), ("asset-without-meta", "Assets/Made/a.txt", None)]


def test_only_changed_files_and_the_prefabs_that_use_them(project):
    replace(project / "Assets/Ui/Red.mat", "  m_Name: Red\n", "  m_Name: Red\n  m_Name: Red\n")
    commit(project)
    clean = check(project, changed="HEAD")
    assert (clean["checkedFiles"], clean["problems"]) == (0, [])
    for old, new in (("&300", "&301"), ("fileID: 300", "fileID: 301")):
        replace(project / "Assets/Ui/Card.prefab", old, new)
    write(project / "Assets/Ui/New.txt", "x")
    expected = [("stale-override", "Assets/Ui/Shelf.prefab", 13), ("asset-without-meta", "Assets/Ui/New.txt", None)]
    assert rows(check(project, changed="HEAD")) == expected
    commit(project)
    assert rows(check(project, changed="HEAD^1")) == expected == rows(check(project, changed="HEAD^1..HEAD"))
    (project / "Assets/Ui/Shelf.cs").unlink()
    write(project / "Assets/Ui/Copy.txt", "x")
    write(project / "Assets/Ui/Copy.txt.meta", f"fileFormatVersion: 2\nguid: {SHELF}\n")
    assert rows(check(project, changed="HEAD")) == [("duplicate-guid", "Assets/Ui/Copy.txt.meta", 2), ("meta-without-asset", "Assets/Ui/Shelf.cs.meta", None)]


def test_a_merge_that_git_finished_without_a_conflict(project):
    """Both sides add the same field in another place of the object, so Git keeps both."""
    commit(project)
    card = project / "Assets/Ui/Card.prefab"
    git(project, "checkout", "-qb", "theirs")
    replace(card, "  title:", "  m_Enabled: 1\n  title:")
    commit(project)
    git(project, "checkout", "-qb", "ours", "HEAD^1")
    replace(card, "  numbers:\n", "  m_Enabled: 1\n  numbers:\n")
    commit(project)
    assert check(project)["problems"] == []
    git(project, "merge", "-q", "--no-edit", "theirs")
    result = check(project, changed="HEAD^1")
    assert [row[:2] for row in rows(result)] == [("duplicate-field", "Assets/Ui/Card.prefab")]
    assert "m_Enabled" in result["problems"][0]["reason"]


def test_a_conflict_that_nobody_resolved(project):
    commit(project)
    picture = project / "Assets/Ui/Pic.bytes"
    write(project / "Assets/Ui/Pic.bytes.meta", f"fileFormatVersion: 2\nguid: {'f' * 32}\n")
    picture.write_bytes(b"\0a")
    commit(project)
    git(project, "branch", "other")
    picture.write_bytes(b"\0b")
    commit(project)
    git(project, "checkout", "-q", "other")
    picture.write_bytes(b"\0c")
    commit(project)
    assert subprocess.run(["git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "-"], capture_output=True).returncode
    assert rows(check(project)) == [("conflict", "Assets/Ui/Pic.bytes", None)]  # a binary file has no markers


@pytest.mark.parametrize("revision", ["no-such-revision", "--output=x"])
def test_unknown_revisions_are_refused(project, revision):
    commit(project)
    with pytest.raises(DevelopmentError, match="MERGE_CHECK_REVISION"):
        check(project, changed=revision)


def test_changed_needs_git(project):
    with pytest.raises(DevelopmentError, match="MERGE_CHECK_GIT"):
        check(project, changed="HEAD")


def test_accepted_findings_and_the_report(project, tmp_path):
    replace(project / "Assets/Ui/Red.mat", "  m_Name: Red\n", "  m_Name: Red\n  m_Name: Red\n")
    write(project / "Assets/Ui/New.txt", "x")
    config = tmp_path / "merge-check.json"
    config.write_text(json.dumps({"contract": "grea-merge-check/1", "ignore": [{"files": ["Assets/*.mat"], "rules": ["duplicate-field"], "reason": "sample"}]}))
    result = check(project, config=config, output=tmp_path / "out")
    assert rows(result) == [("asset-without-meta", "Assets/Ui/New.txt", None)] and result["accepted"] == 1
    assert json.loads((tmp_path / "out/merge-check.json").read_text())["problems"] == result["problems"]
    assert "Assets/Ui/New.txt" in (tmp_path / "out/merge-check.md").read_text(encoding="utf-8")


GENERATOR = """import pathlib
text = pathlib.Path("Game/Tools/words.txt").read_text().upper()
out = pathlib.Path("Game/Assets/Made"); out.mkdir(parents=True, exist_ok=True)
(out / "words.json").write_text(text)
"""


@pytest.fixture
def generated(project, tmp_path):
    write(project / "Tools/words.txt", "one\ntwo\n")
    write(project / "Tools/make.py", GENERATOR)
    write(project / "Assets/Made/words.json", "ONE\nTWO\n")
    for name, guid in (("Assets/Made", "b" * 32), ("Assets/Made/words.json", "c" * 32)):
        write(project / f"{name}.meta", f"fileFormatVersion: 2\nguid: {guid}\n")
    item = {"id": "words", "files": ["Game/Assets/Made/*.json"], "inputs": ["Game/Tools/*"], "command": [sys.executable, "Game/Tools/make.py"]}

    def run(changed=None, start=True, **values):
        config = tmp_path / "merge-check.json"
        config.write_text(json.dumps({"contract": "grea-merge-check/1", "generated": [{**item, **values}]}))
        return check(project, config=config, run_generators=start, changed=changed)
    return run


def test_generated_files_are_compared_only_when_asked(project, generated):
    write(project / "Assets/Made/words.json", "ONE\nold\n")
    result = generated(start=False)
    assert (result["status"], result["generatedNotChecked"]) == ("ok", ["words"])
    assert rows(generated()) == [("generated-differs", "Assets/Made/words.json", 2)]
    assert (project / "Assets/Made/words.json").read_text() == "ONE\nold\n"


def test_current_generated_files_are_clean(project, generated):
    assert generated()["problems"] == []
    (project / "Assets/Made/words.json").write_bytes(b"ONE\r\nTWO\r\n")  # checked out on Windows
    assert generated()["problems"] == []


def test_missing_and_left_over_generated_files(project, generated):
    (project / "Assets/Made/words.json").rename(project / "Assets/Made/old.json")
    (project / "Assets/Made/words.json.meta").rename(project / "Assets/Made/old.json.meta")
    assert [row[:2] for row in rows(generated())] == [("generated-differs", "Assets/Made/old.json"), ("generated-differs", "Assets/Made/words.json")]


def test_generators_that_cannot_be_trusted(project, generated):
    failed = generated(command=[sys.executable, "-c", "raise SystemExit('no table')"])
    assert failed["problems"][0]["rule"] == "generator-failed" and "no table" in failed["problems"][0]["reason"]
    assert "wrote none" in generated(command=[sys.executable, "-c", "pass"])["problems"][0]["reason"]
    assert generated(command=["no-such-program"])["problems"][0]["rule"] == "generator-failed"
    code = f"import pathlib; pathlib.Path({str(project / 'Assets/Made/words.json')!r}).write_text('X')\n" + GENERATOR
    assert "changed the project itself" in generated(command=[sys.executable, "-c", code])["problems"][0]["reason"]
    with pytest.raises(DevelopmentError, match="No file matches"):
        generated(inputs=["moved/*"])
    with pytest.raises(DevelopmentError, match="below root"):
        generated(files=["../*"])


def test_generators_run_only_when_their_files_changed(project, generated):
    commit(project)
    write(project / "Tools/words.txt", "one\nthree\n")
    assert rows(generated(changed="HEAD")) == [("generated-differs", "Assets/Made/words.json", 2)]
    commit(project)
    unchanged = generated(changed="HEAD")
    assert unchanged["problems"] == [] and unchanged["skipped"] == {"generatorsUnchanged": 1}
    (project / "Assets/Made/words.json").unlink()
    assert ("generated-differs", "Assets/Made/words.json", None) in rows(generated(changed="HEAD"))


def test_exit_codes_and_envelope(project, tmp_path):
    def run(*arguments):
        done = subprocess.run([sys.executable, "-m", "grea.cli", "project", "merge-check", *arguments], capture_output=True, text=True, encoding="utf-8")
        return done.returncode, json.loads(done.stdout)
    assert run("--project", str(project))[0] == 0
    write(project / "Assets/Ui/New.txt", "x")
    code, answer = run("--project", str(project))
    assert code == 1 and answer["result"]["data"]["byRule"] == {"asset-without-meta": 1}
    assert run("--project", str(tmp_path / "none"))[0] == 3
    assert run("--project", str(project), "--run-generators")[0] == 3
