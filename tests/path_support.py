"""Host-native paths and invocation helpers for synthetic test fixtures."""
from pathlib import Path
import sys


def fixture_path(name=''):
    return str(Path(__file__).resolve().parent / 'synthetic-fixture' / name)


def python_fixture_call(call, *scripts):
    """Run only the named Python fixtures through the current interpreter."""
    paths = {str(script) for script in scripts}

    def invoke(argv, *args, **kwargs):
        if isinstance(argv, (list, tuple)) and argv and str(argv[0]) in paths:
            argv = [sys.executable, *argv]
        return call(argv, *args, **kwargs)

    return invoke
