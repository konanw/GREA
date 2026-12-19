"""The release steps must run every test that needs a real Unity: they are skipped by default and CI never runs them."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
SWITCH = re.compile(r"GREA_RUN_UNITY_(?:NATIVE|PLAYER)_TESTS")


def covered():
    """Switch -> test files the commands of the release steps select."""
    result = {}
    for line in (ROOT / 'docs/维护与发布.md').read_text(encoding='utf-8').splitlines():
        found = re.match(r'(GREA_RUN_UNITY_\w+)=1 uv run python -m pytest -q (.+)', line)
        if found:
            for pattern in found[2].split():
                paths = list(ROOT.glob(pattern))
                assert paths, f'{pattern} in the release steps selects nothing'
                for path in paths:
                    result.setdefault(found[1], set()).update(path.rglob('test_*.py') if path.is_dir() else [path])
    return result


def test_release_steps_run_every_test_that_needs_unity():
    steps = covered()
    shared = (ROOT / 'tests/recovery/creator_player.py').read_text(encoding='utf-8')
    player = SWITCH.search(shared)[0]
    missing = []
    for path in sorted((ROOT / 'tests').rglob('test_*.py')):
        if path == Path(__file__).resolve():
            continue
        text = path.read_text(encoding='utf-8')
        switches = set(SWITCH.findall(text)) | ({player} if 'requires_player' in text else set())
        missing += [f'{path.relative_to(ROOT).as_posix()}: {switch}' for switch in sorted(switches) if path not in steps.get(switch, ())]
    assert not missing, 'Add these to docs/维护与发布.md: ' + ', '.join(missing)
