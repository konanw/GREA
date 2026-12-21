"""Follow the tutorial of the sample game in a real Unity: make the window, build the game, press its buttons in the background.
Runs only with GREA_RUN_UNITY_PLAYER_TESTS=1 on macOS; it takes a few minutes."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from grea.features.workflow.editors import find_editor

from .test_ferry_tutorial import EXAMPLE, ROOT, load, tutorial


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_PLAYER_TESTS') != '1' or sys.platform != 'darwin', reason='needs GREA_RUN_UNITY_PLAYER_TESTS=1, macOS and Unity')
def test_a_reader_of_the_tutorial_gets_a_journal_that_works(tmp_path):
    project = tmp_path / 'my-ferry'
    load('ferry_create', EXAMPLE / 'create.py').create(project, tests=True)
    tutorial.apply(project)
    log = tmp_path / 'unity.log'
    done = subprocess.run([str(find_editor()), '-batchmode', '-quit', '-projectPath', str(project), '-executeMethod', 'Ferry.EditorTools.MakeJournal.Make', '-logFile', str(log)], timeout=900)
    assert done.returncode == 0, log.read_text(encoding='utf-8', errors='replace')[-3000:]
    results = tmp_path / 'edit.xml'
    subprocess.run([str(find_editor()), '-batchmode', '-projectPath', str(project), '-runTests', '-testPlatform', 'EditMode', '-assemblyNames', 'Ferry.Tests',
                    '-testResults', str(results), '-logFile', str(log)], timeout=900)
    assert 'result="Failed"' not in results.read_text(encoding='utf-8') and 'The_gift_is_given_once' in results.read_text(encoding='utf-8')
    done = subprocess.run([sys.executable, '-m', 'grea.cli', 'workflow', 'to-player', '--project', str(project), '--output', str(tmp_path / 'player'), '--define', 'FERRY_QA',
                           '--suite', str(project / 'Tools/QA/journal-suite.json')], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=1800)
    assert done.returncode == 0, done.stdout[-3000:]
    assert len(list(Path(tmp_path / 'player').rglob('captures/*.png'))) == 4
