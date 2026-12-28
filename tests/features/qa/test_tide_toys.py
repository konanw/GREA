"""The sample game examples/tide-toys without Cocos Creator: its rules, tables and texts, whether it can be played to the end, and whether its files belong together."""

import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / 'examples/tide-toys'
ASSETS = EXAMPLE / 'Project/assets'


def node(*arguments):
    program = shutil.which('node')
    if not program:
        pytest.skip('Node.js is not installed')
    version = tuple(map(int, subprocess.run([program, '-p', 'process.versions.node'], capture_output=True, text=True, check=True).stdout.split('.')[:2]))
    if version < (22, 18):
        pytest.skip('Node.js is older than 22.18, which cannot run TypeScript')
    return subprocess.run([program, *map(str, arguments)], capture_output=True, text=True, encoding='utf-8', timeout=300)


def test_tables_texts_pictures_and_font_are_complete():
    done = node(EXAMPLE / 'check.mjs')
    assert done.returncode == 0, done.stderr


def test_rules_and_save():
    done = node('--test', EXAMPLE / 'rules.test.mjs')
    assert done.returncode == 0, done.stdout[-3000:]


@pytest.mark.parametrize('save', [None, 'phase-1-finished'])
def test_the_coast_can_be_finished_at_a_steady_pace(save):
    done = node(EXAMPLE / 'campaign.mjs', '--players', 40, '--json', *(['--save', EXAMPLE / f'saves/{save}.txt'] if save else []))
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result['stuck'] == result['withoutOrders'] == 0
    areas = {row['id']: row for row in result['areas']}
    assert list(areas) == (['market', 'bay'] if save else ['harbor', 'market', 'bay'])
    for row in areas.values():
        # Few players ever wait longer than three minutes between two deliveries.
        assert row['longestGapMinutes'][1] < 2.5 and row['playersOver3'] <= 10
    if not save:
        assert 2.5 < areas['harbor']['finishedOnDay'][1] < 4
        assert 9 < result['days'][1] < 13


def metas():
    return {path: json.loads(path.read_text(encoding='utf-8')) for path in ASSETS.rglob('*.meta')}


def compressed(uuid):
    """The form in which scenes and prefabs name a script: five digits, the others in Base64."""
    digits = uuid.replace('-', '')
    return digits[:5] + base64.b64encode(bytes.fromhex('000' + digits[5:])).decode()[-18:]


def test_every_file_has_its_meta_file_and_every_reference_a_target():
    known = metas()
    files = {path for path in ASSETS.rglob('*') if path.suffix != '.meta' and path.name != '.DS_Store'}
    assert {path.with_name(path.name + '.meta') for path in files} == set(known)
    uuids = [meta['uuid'] for meta in known.values()]
    assert len(set(uuids)) == len(uuids)
    ids = set(uuids) | {sub['uuid'] for meta in known.values() for sub in meta['subMetas'].values()}
    scripts = {compressed(meta['uuid']): path.name for path, meta in known.items() if path.name.endswith('.ts.meta')}
    used = set()
    for path in files:
        if path.suffix not in ('.scene', '.prefab', '.anim'):
            continue
        parts = json.loads(path.read_text(encoding='utf-8'))
        for part in parts:
            kind = part['__type__']
            if not kind.startswith('cc.') and kind != 'CCPropertyOverrideInfo':
                assert kind in scripts, f'{path.name}: unknown script {kind}'
                used.add(scripts[kind])
        text = json.dumps(parts)
        for uuid in re.findall(r'"__uuid__": "([^"]+)"', text):
            assert uuid in ids, f'{path.name}: {uuid} is not in the project'
        for number in re.findall(r'"__id__": (\d+)', text):
            assert int(number) < len(parts), path.name
    assert {'Boot.ts.meta', 'BoardScreen.ts.meta', 'PierScreen.ts.meta', 'Area.ts.meta', 'MapWindow.ts.meta'} <= used


def test_the_rules_do_not_know_the_engine():
    for folder in ('core', 'app'):
        for path in (ASSETS / 'scripts' / folder).glob('*.ts'):
            assert not re.search(r"from '(cc|\.\./(view|boot))", path.read_text(encoding='utf-8')), path.name


def test_pictures_and_fonts_are_the_registered_ones():
    book = json.loads((ROOT / 'scripts/self-made-images.json').read_text(encoding='utf-8'))
    binary = {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in EXAMPLE.rglob('*') if path.suffix in ('.png', '.jpg', '.ttf', '.ogg', '.mp3') and 'node_modules' not in path.parts}
    assert binary == {name: digest for name, digest in book.items() if name.startswith('examples/tide-toys/')}
    assert sum(path.stat().st_size for path in EXAMPLE.rglob('*') if path.is_file()) < 15 * 1024 * 1024
