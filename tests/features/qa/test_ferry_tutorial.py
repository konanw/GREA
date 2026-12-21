"""The tutorial with the sample game: what it tells a reader to type exists, fits the sample and works.

The files in ferry_tutorial/ are the ones the tutorial shows. Here they are compared with the text and compiled without
Unity; test_ferry_tutorial_unity.py builds the changed game and plays it.
"""
import importlib.util
import json
from pathlib import Path
import re
import shlex
import shutil

import pytest

from grea.development.battle import simulate

from dotnet_sdk import require_sdk

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / 'examples/firefly-ferry'
PROJECT = EXAMPLE / 'Project'
SNIPPETS = Path(__file__).resolve().parent / 'ferry_tutorial'
CHAPTERS = {'docs/教程': sorted((ROOT / 'docs/教程').glob('*.md')), 'docs/en/tutorial': sorted((ROOT / 'docs/en/tutorial').glob('*.md'))}
DOCUMENTS = [ROOT / name for name in ('README.md', 'README.zh-CN.md', 'examples/firefly-ferry/README.md')] + sorted((ROOT / 'docs').rglob('*.md'))
BLOCK = re.compile(r'^ *```(\w*)\n(.*?)^ *```', re.S | re.M)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tutorial = load('ferry_tutorial_apply', SNIPPETS / 'apply.py')


@pytest.fixture(scope='module')
def changed(tmp_path_factory):
    """The sample's project after all chapters, without what only Unity can do."""
    project = tmp_path_factory.mktemp('tutorial') / 'Project'
    shutil.copytree(PROJECT, project)
    tutorial.apply(project)
    return project


@pytest.mark.parametrize('folder', CHAPTERS)
def test_the_tutorial_shows_the_files_that_are_tested(folder):
    texts = [path.read_text(encoding='utf-8') for path in CHAPTERS[folder]]
    assert len(texts) == 9
    for path in SNIPPETS.iterdir():
        if path.suffix in ('.cs', '.json'):
            assert any(path.read_text(encoding='utf-8').strip() in text for text in texts), path.name


@pytest.mark.parametrize('folder', CHAPTERS)
def test_single_lines_of_the_tutorial_are_lines_of_the_changed_sample(changed, folder):
    code = {line.strip() for path in (*(changed / 'Assets/Game/Scripts').rglob('*.cs'), *(changed / 'Assets/Game/Content').rglob('*.json'))
            for line in path.read_text(encoding='utf-8').splitlines()}
    code |= {line.strip() for path in (PROJECT / 'Tools/QA/scenarios').glob('*.json') for line in path.read_text(encoding='utf-8').splitlines()}
    whole = [path.read_text(encoding='utf-8').strip() for path in SNIPPETS.iterdir() if path.is_file()]
    checked = 0
    for path in CHAPTERS[folder]:
        for language, body in BLOCK.findall(path.read_text(encoding='utf-8')):
            if language not in ('csharp', 'json') or body.strip() in whole:
                continue
            for line in filter(None, map(str.strip, body.splitlines())):
                checked += 1
                # Two statements that the sample keeps on one line with others, and the last item of a list with its comma.
                assert line in code or line + ',' in code or any(line in one for one in code), f'{path.name}: {line}'
    assert checked > 20


def test_the_changed_game_compiles_and_the_scenarios_name_what_is_there(changed):
    chosen = require_sdk()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(simulate, 'resolve_toolchain', lambda: chosen.tools)
        assert load('ferry_campaign', EXAMPLE / 'campaign.py').play(changed, 5)['finished'] == 5
    for language in ('zh', 'en'):
        labels = json.loads((changed / f'Assets/Game/Content/Labels/{language}.json').read_text(encoding='utf-8'))
        assert {'journal.title', 'journal.short', 'journal.text', 'journal.take', 'common.close', 'refused.owned'} <= set(labels)
        if language == 'zh':
            shown = {text for name in ('journal.json', 'journal-restart.json') for step in json.loads((SNIPPETS / name).read_text(encoding='utf-8'))['steps'] for text in step.get('text', ())}
            assert shown <= {labels['journal.take'], labels['common.close'], labels['journal.text'].split('\n')[0].format(0)}
            known = {one for path in (PROJECT / 'Assets/Game/Content/Labels').glob('*.json') for value in json.loads(path.read_text(encoding='utf-8')).values() for one in value}
            assert set(''.join(labels.values())) - {'\n'} <= known, 'the font of the sample lacks a character of the tutorial'


def test_the_difficulty_table_is_the_one_the_sample_has():
    chosen = require_sdk()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(simulate, 'resolve_toolchain', lambda: chosen.tools)
        now = [row['firstTry'] for row in load('ferry_campaign', EXAMPLE / 'campaign.py').play(PROJECT, 400)['levels']]
    for folder in CHAPTERS:
        text = (ROOT / folder / CHAPTERS[folder][1].name).read_text(encoding='utf-8')
        shown = [float(value) for value in re.findall(r'^ +\d+ +([\d.]+)%', text, re.M)][:10]
        assert len(shown) == 10 and all(abs(a - b) < 1 for a, b in zip(shown, now)), (shown, now)


def example_commands():
    for path in DOCUMENTS:
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            for command in re.findall(r'(?:uv run python|python3) (examples/firefly-ferry/[^`|]+)', line):
                yield pytest.param(command, id=f'{path.relative_to(ROOT).as_posix()}:{number}')


@pytest.mark.parametrize('command', list(example_commands()))
def test_the_programs_of_the_sample_have_the_documented_options(command):
    name, *words = shlex.split(command)
    source = (ROOT / name).read_text(encoding='utf-8')
    declared = {found: rest for found, rest in re.findall(r"add_argument\('(--[a-z-]+)'(.*)", source)}
    assert {word for word in words if word.startswith('--')} <= set(declared)
    if '--only' in words:
        sections = re.search(r'^SECTIONS = \((.*)\)', source, re.M)[1]
        chosen = words[words.index('--only') + 1:]
        assert chosen and all(f"'{word}'" in sections for word in chosen if not word.startswith('--'))


def test_paths_of_the_sample_in_the_documents_exist(changed):
    """Places in the reader's own copy, and in the sample."""
    made = {'Assets/Game/Scripts/Bootstrap/FerryBootstrap.cs'}
    # Made while the tutorial is followed: by Unity, a build or the server.
    later = re.compile(r'Bundles/|LocalServer\.json|Library/')
    missing = []
    for path in [*sum(CHAPTERS.values(), []), *(ROOT / name for name in ('docs/教程.md', 'docs/en/tutorial.md'))]:
        for place in re.findall(r'`([\w./-]+/[\w./-]+)`', path.read_text(encoding='utf-8')):
            for prefix, base in (('outputs/my-ferry/', changed), ('examples/', ROOT / 'examples'), ('Assets/', changed / 'Assets'), ('Tools/', changed / 'Tools'),
                                 ('Release/', changed / 'Release'), ('Content/', changed / 'Assets/Game/Content'), ('Scripts/', changed / 'Assets/Game/Scripts')):
                if place.startswith(prefix):
                    rest = place[len(prefix):]
                    if not later.match(rest) and not (base / rest).exists():
                        missing.append(f'{path.name}: {place}')
                    break
    assert missing == [] and all((changed / place).is_file() for place in made)
