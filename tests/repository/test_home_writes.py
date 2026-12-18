"""The installation check notices files outside the managed folder; `verify_plugin.py` runs it against a real plugin."""
import os
from pathlib import Path
import platform
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import home_writes

# The way a program finds the user's folders: a home write that nobody registered, and one that is registered.
PROGRAM = '''
import os, pathlib, sys
home = pathlib.Path.home()
for name in sys.argv[1:]:
    path = home / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("left behind")
'''


def leave(home, *names, env=None):
    env = home_writes.isolated(env or os.environ, home)
    subprocess.run([sys.executable, '-c', PROGRAM, *names], env=env, check=True)
    return env


def test_an_unregistered_write_into_the_home_folder_fails_and_is_named(tmp_path):
    home = tmp_path / 'home 目录'
    place = next(iter(home_writes.REGISTERED[platform.system()]))
    leave(home, f'{place}/kept', '.net/Program/native.library')
    with pytest.raises(ValueError, match=r'1 unregistered files .*~/\.net/Program/native\.library.*home_writes\.py') as caught:
        home_writes.verify(home)
    assert 'kept' not in str(caught.value)


def test_registered_places_are_counted_and_a_similar_name_is_not_one(tmp_path):
    home = tmp_path / 'home'
    place = next(iter(home_writes.REGISTERED[platform.system()]))
    leave(home, f'{place}/a', f'{place}/b/c')
    assert home_writes.verify(home) == {place: 2}
    leave(tmp_path / 'other', f'{place}-more/a')
    with pytest.raises(ValueError, match='1 unregistered'):
        home_writes.verify(tmp_path / 'other')


def test_only_windows_ignores_the_case_of_a_place(tmp_path):
    for system, name in (('Windows', 'AppData/Roaming/unityhub/Settings'), ('Linux', '.config/UnityHub/Settings')):
        file = tmp_path / system / name
        file.parent.mkdir(parents=True)
        file.touch()
    assert home_writes.verify(tmp_path / 'Windows', system='Windows') == {'AppData/Roaming/UnityHub': 1}
    with pytest.raises(ValueError, match='.config/UnityHub/Settings'):
        home_writes.verify(tmp_path / 'Linux', system='Linux')


def test_programs_unpacked_into_the_windows_temporary_folder_are_reported(tmp_path):
    (tmp_path / '.net/Cpp2IL').mkdir(parents=True)
    assert [path.name for path in home_writes.unpacked_programs(dict(TEMP=str(tmp_path)), 'Windows')] == ['Cpp2IL']
    (tmp_path / 'home').mkdir()
    with pytest.raises(ValueError, match='Cpp2IL'):
        home_writes.verify(tmp_path / 'home', unpacked={tmp_path / '.net/Cpp2IL'}, system='Windows')


def test_redirections_of_the_developer_do_not_hide_a_write(tmp_path):
    env = dict(os.environ, DOTNET_BUNDLE_EXTRACT_BASE_DIR='/elsewhere', TEST_TELEMETRY_DIR='/elsewhere', UV_CACHE_DIR='/shared')
    result = home_writes.isolated(env, tmp_path / 'home')
    assert not {'DOTNET_BUNDLE_EXTRACT_BASE_DIR', 'TEST_TELEMETRY_DIR'} & set(result)
    assert result['UV_CACHE_DIR'] == '/shared'


@pytest.mark.skipif(os.name != 'posix', reason='Creating links needs extra rights on Windows')
def test_links_are_listed_and_not_followed(tmp_path):
    (tmp_path / 'outside').mkdir()
    (tmp_path / 'outside/file').touch()
    (tmp_path / 'home').mkdir()
    (tmp_path / 'home/link').symlink_to(tmp_path / 'outside', target_is_directory=True)
    assert home_writes.written(tmp_path / 'home') == ['link']


@pytest.mark.parametrize('document', ['docs/安装与平台.md', 'docs/en/installation.md'])
def test_the_documents_list_every_registered_place(document):
    text = (ROOT / document).read_text(encoding='utf-8')
    for system, places in home_writes.REGISTERED.items():
        for place in places:
            shown = '%APPDATA%' + place.removeprefix('AppData/Roaming') if place.startswith('AppData/Roaming') else \
                '%LOCALAPPDATA%' + place.removeprefix('AppData/Local') if system == 'Windows' else '~/' + place
            assert f'`{shown.replace("/", chr(92)) if system == "Windows" else shown}`' in text, (document, system, shown)
