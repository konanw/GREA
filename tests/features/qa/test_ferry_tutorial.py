"""The tutorial with the sample game: what it tells a reader to type exists, fits the sample and works.

The files in ferry_tutorial/ are the ones the tutorial shows. Here they are compared with the text and compiled without
Unity; test_ferry_tutorial_unity.py builds the changed game and plays it.
"""
import hashlib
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
            for command in re.findall(r'(?:uv run python|python3) (examples/[^`|]+)', line):
                yield pytest.param(command, id=f'{path.relative_to(ROOT).as_posix()}:{number}')


@pytest.mark.parametrize('command', list(example_commands()))
def test_the_programs_of_the_sample_have_the_documented_options(command):
    name, *words = shlex.split(command)
    source = (ROOT / name).read_text(encoding='utf-8')
    declared = {found: rest for found, rest in re.findall(r"""add_argument\(['"](--[a-z-]+)['"](.*)""", source)}
    assert {word for word in words if word.startswith('--')} <= set(declared)
    if '--only' in words:
        sections = re.search(r'^SECTIONS = \((.*)\)', source, re.M)[1]
        chosen = words[words.index('--only') + 1:]
        assert chosen and all(f"'{word}'" in sections for word in chosen if not word.startswith('--'))


def test_the_user_guide_uses_places_that_exist_or_that_it_made_before():
    """Every example file is in the repository, and every folder below outputs/ comes from an earlier command of the guide or the tutorial."""
    made = {'outputs/web-2'}     # A second build like the first one, to compare with.
    names = [path.relative_to(ROOT).as_posix() for path in (*CHAPTERS['docs/教程'], ROOT / 'docs/使用指南.md', ROOT / 'docs/专题/还原一个安装包.md')]
    commands = [line.strip() for name in names for _, body in BLOCK.findall((ROOT / name).read_text(encoding='utf-8')) for line in body.splitlines()]
    for command in commands:
        made |= {found.rstrip('/') for found in re.findall(r'--(?:output|out|store|native-out|log) (outputs/[\w./-]+)', command)}
        made |= {command.split()[-1]} if command.startswith(('cp ', 'git clone ')) or 'unpack-wxapkg' in command else set()
    used = {word for command in commands if not command.startswith('#') for word in re.findall(r'(?<![\w/])(?:outputs|examples)/[\w./-]+', command)}
    assert [word for word in used if word.startswith('examples/') and not (ROOT / word).exists()] == []
    assert sorted(word for word in used if word.startswith('outputs/') and not any(word == one or word.startswith(one + '/') for one in made)) == []


def test_the_art_example_belongs_to_the_sample():
    """The id in the purposes and in the guide is that of the cup, and the change contract names the current style and picture."""
    art, cup = ROOT / 'examples/art', PROJECT / 'Assets/Game/Content/Images/Icons/trophy.png'
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    contract = json.loads((art / 'change-contract.json').read_text(encoding='utf-8'))
    assert (contract['design']['sha256'], contract['baseline_sha256']) == (digest(art / 'style.md'), digest(cup))
    item, = json.loads((art / 'purposes.json').read_text(encoding='utf-8'))
    for name in ('docs/使用指南.md', 'docs/en/guide.md'):
        assert f'--item {item} ' in (ROOT / name).read_text(encoding='utf-8')
    from grea.features.art.inventory import inventory
    assert item in {row['id'] for row in inventory(PROJECT)['items']}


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
