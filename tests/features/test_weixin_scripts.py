"""The scripts weixin-export puts into a package, run in Node.js with a stand-in for the phone: saves, missing interfaces, window size, safe area."""

import re
import subprocess
from pathlib import Path

import pytest

from grea.features.build.weixin_export import TARGETS
from grea.host.provider_tools import node_executable

HARNESS = Path(__file__).with_name("weixin_scripts.cjs")
CASES = re.findall(r"^  async '(.+)'\(\)", HARNESS.read_text(encoding="utf-8"), re.M)


def test_the_cases_are_found():
    assert len(CASES) == 9


@pytest.mark.parametrize("name", CASES)
def test_script(name, tmp_path):
    try:
        node = node_executable()
    except Exception:
        pytest.skip("needs Node.js")
    done = subprocess.run([node, str(HARNESS), str(TARGETS), str(tmp_path), name], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
