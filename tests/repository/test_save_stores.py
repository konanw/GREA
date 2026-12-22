"""Games made from this repository repair an interrupted save before they read it."""
import subprocess

from grea.common import package_root


def test_every_game_that_opens_a_save_store_recovers_it_first():
    root = package_root()
    listed = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', '*.cs'], cwd=root, capture_output=True, text=True, check=True)
    stores = {}
    for name in listed.stdout.splitlines():
        if 'tests' in name.lower().split('/') or not (root / name).is_file():
            continue
        text = (root / name).read_text(encoding='utf-8-sig')
        if 'new FileSaveStore(' in text:
            stores[name] = 'Recover()' in text
    assert len(stores) >= 7 and all(stores.values()), stores
