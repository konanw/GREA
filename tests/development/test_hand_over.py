"""Files that Git ignores move between two working copies of a project."""
import json
from pathlib import Path
import subprocess

import pytest

from grea.development import hand_over as module
from grea.development.hand_over import hand_over
from grea.kernel.errors import DevelopmentError


def git(root, *arguments):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.autocrlf=false", *arguments], cwd=root, check=True, capture_output=True)


def put(root, name, text, guid=None):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if guid:
        path.with_name(path.name + ".meta").write_text(f"fileFormatVersion: 2\nguid: {guid * 32}\n", encoding="utf-8", newline="\n")
    return path


@pytest.fixture
def copies(tmp_path):
    """The main copy, and a second one with a town whose pictures stay out of Git."""
    main, work = tmp_path / "main", tmp_path / "work"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    put(main, ".gitignore", "/Assets/Art/\n/Library/\n")
    put(main, "Assets/Code/Town.cs", "class Town {}", "a")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "start")
    git(main, "worktree", "add", "-q", "-b", "town", str(work))
    put(work, "Assets/Art/Town/roof.png", "roof", "b")
    put(work, "Assets/Art/Town/wall.png", "wall", "c")
    put(work, "Assets/Art/Other/tree.png", "tree", "d")
    put(work, "Library/cache", "cache")
    return main, work


def test_first_the_list_then_the_files(copies, tmp_path):
    main, work = copies
    told = hand_over(work, main, ["Assets/Art/Town"], tmp_path / "list")
    assert told["status"] == "ok" and not told["applied"] and told["counts"] == dict(new=4, differs=0, same=0)
    assert not (main / "Assets/Art").exists()
    told = hand_over(work, main, ["Assets/Art/Town"], tmp_path / "copy", apply=True)
    assert told["applied"] and (main / "Assets/Art/Town/roof.png.meta").is_file()
    assert not (main / "Assets/Art/Other").exists() and not (main / "Library").exists()
    assert hand_over(work, main, ["Assets/Art/Town"], tmp_path / "again", apply=True)["counts"] == dict(new=0, differs=0, same=4)


def test_the_code_comes_first(copies, tmp_path):
    main, work = copies
    put(work, "Assets/Code/Town.cs", "class Town { int roofs; }")
    with pytest.raises(DevelopmentError) as error:
        hand_over(work, main, ["Assets/Art/Town"], tmp_path / "one")
    assert error.value.code == "HAND_OVER_UNCOMMITTED"
    git(work, "commit", "-qam", "roofs")
    with pytest.raises(DevelopmentError) as error:
        hand_over(work, main, ["Assets/Art/Town"], tmp_path / "two")
    assert error.value.code == "HAND_OVER_NOT_MERGED"
    git(main, "merge", "-q", "town")
    assert hand_over(work, main, ["Assets/Art/Town"], tmp_path / "three", apply=True)["applied"]


def test_what_is_there_is_replaced_only_when_asked_and_kept(copies, tmp_path):
    main, work = copies
    put(main, "Assets/Art/Town/roof.png", "old roof", "b")
    put(main, "Assets/Art/Town/gone.png", "gone")
    told = hand_over(work, main, ["Assets/Art/Town"], tmp_path / "one", apply=True)
    assert told["status"] == "needs_action" and told["problems"][0]["code"] == "DIFFERS" and told["differs"] == ["Assets/Art/Town/roof.png"]
    assert not (main / "Assets/Art/Town/wall.png").exists()
    told = hand_over(work, main, ["Assets/Art/Town"], tmp_path / "two", apply=True, replace=True)
    assert told["applied"] and (main / "Assets/Art/Town/roof.png").read_text() == "roof"
    assert (tmp_path / "two/before/Assets/Art/Town/roof.png").read_text() == "old roof"
    assert told["onlyHere"] == ["Assets/Art/Town/gone.png"] and (main / "Assets/Art/Town/gone.png").is_file()


@pytest.mark.parametrize("name, guid, code", [("Assets/Art/Town/roof.png", "e", "GUID_CHANGED"), ("Assets/Art/Old/roof.png", "b", "GUID_MOVED"), ("Assets/Art/Other/tree.png", "b", "GUID_TWICE")])
def test_a_guid_that_belongs_to_another_file_stops_everything(copies, tmp_path, name, guid, code):
    main, work = copies
    put(main, name, "roof", guid)
    told = hand_over(work, main, ["Assets/Art/Town"], tmp_path / "out", apply=True, replace=True)
    assert told["status"] == "needs_action" and code in {row["code"] for row in told["problems"]}
    assert not (main / "Assets/Art/Town/wall.png").exists()
    assert not json.loads((tmp_path / "out/hand-over.json").read_text(encoding="utf-8"))["applied"]


def test_files_that_git_keeps_are_not_taken(copies, tmp_path):
    main, work = copies
    with pytest.raises(DevelopmentError) as error:
        hand_over(work, main, ["Assets/Art/Town", "Assets/Code"], tmp_path / "out")
    assert error.value.code == "HAND_OVER_NOTHING" and error.value.location == "Assets/Code"


def test_a_copy_that_breaks_off_is_taken_back(copies, tmp_path, monkeypatch):
    main, work = copies
    put(main, "Assets/Art/Town/roof.png", "old roof", "b")
    copy, count = module.shutil.copy2, []

    def breaks(old, new):
        if Path(new).name == "wall.png":
            count.append(new)
            raise OSError("disk full")
        return copy(old, new)

    monkeypatch.setattr(module.shutil, "copy2", breaks)
    with pytest.raises(OSError):
        hand_over(work, main, ["Assets/Art/Town"], tmp_path / "out", apply=True, replace=True)
    assert count and (main / "Assets/Art/Town/roof.png").read_text() == "old roof" and not (main / "Assets/Art/Town/wall.png").exists()


@pytest.mark.parametrize("path", ["../other", "/etc", ":(top)"])
def test_paths_stay_inside(copies, tmp_path, path):
    main, work = copies
    with pytest.raises(DevelopmentError) as error:
        hand_over(work, main, [path], tmp_path / "out")
    assert error.value.code == "HAND_OVER_PATH"
