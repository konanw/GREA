"""The two guides a converted project opens with: README.md and Docs/START-HERE.md (#22)."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from grea.kernel.unity_version import UNITY_EDITOR
from grea.recovery.layout.records import MORE, add_note, start_here

ROOT = Path(__file__).resolve().parents[2]
# Written by the import that the guide tells the reader to run next.
AFTER_IMPORT = {"Analysis/Readback/"}
_CODE = re.compile(r"`([^`]+)`")


def named_paths(text):
    """Project paths a guide names in code spans: no spaces, a folder or a file with an extension."""
    return {span for span in _CODE.findall(text)
            if " " not in span and "<" not in span and ("/" in span or re.search(r"\.\w+$", span))
            and not span.startswith(("-", "grea"))}


def assert_guides(project):
    readme = (project / "README.md").read_text(encoding="utf-8")
    start = (project / "Docs/START-HERE.md").read_text(encoding="utf-8")
    assert "下一步" in readme and "Docs/START-HERE.md" in readme
    for heading in ("## 这是什么", "## 下一步", "## 还没完成", "## 详细报告"):
        assert heading in start
    for text in (readme, start):
        assert "PROJECT-SPEC" not in text and "grea-recovery docs" not in text and str(ROOT) not in text
    missing = sorted(path for path in named_paths(start) - AFTER_IMPORT if not (project / path).exists())
    assert missing == []
    return start


@pytest.fixture(scope="module")
def converted(tmp_path_factory):
    out = tmp_path_factory.mktemp("shop") / "out"
    run = subprocess.run([sys.executable, "-m", "grea.cli", "source", "convert", "--source", "examples/cocos-shop",
                          "--target", "unity6", "--output", str(out)], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8")
    assert json.loads(run.stdout)["status"] in ("ok", "partial"), run.stdout[-2000:]
    return out / "UnityProject"


def test_the_example_project_says_what_it_is_and_what_to_do_next(converted):
    start = assert_guides(converted)
    assert f"Unity {UNITY_EDITOR}" in start and "Tools > GreaRecovery > Import Candidate" in start
    assert "grea workflow to-project --source 原包 --output 新目录" in start
    # The drafts note is added by a later stage under one shared heading.
    assert start.count(MORE) == 1 and "`Docs/CSHARP-DRAFTS.md`" in start


def test_later_stages_add_their_notes_under_one_heading(tmp_path):
    start_here(tmp_path, ["这是什么。"], ["打开。"], ["没完成。"], [("Docs/START-HERE.md", "本文件")])
    guide = (tmp_path / "Docs/START-HERE.md").read_bytes()
    guide = add_note(add_note(guide, "第一条。"), "第二条。").decode("utf-8")
    assert guide.endswith(f"{MORE}\n\n- 第一条。\n- 第二条。\n") and guide.count(MORE) == 1
    assert named_paths(guide) == {"Docs/START-HERE.md"}
