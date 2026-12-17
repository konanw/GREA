"""Use physical temporary paths in tests of no-symlink input contracts, and split the suite for CI."""
import os
from pathlib import Path
import tempfile

TESTS = Path(__file__).parent
# Rough seconds of the slowest files; every other file counts as one. They only balance the CI shards.
SLOW = {
    'development/test_rewrite_rename.py': 156, 'recovery/code/js/test_typed_array_test262.py': 139,
    'recovery/test_creator38_modules.py': 87, 'development/test_csharp.py': 66,
    'recovery/code/js/test_code_draft_values.py': 55, 'repository/test_layout.py': 50,
    'development/test_rewrite_unity_source.py': 49, 'features/code/test_reviewed_bodies.py': 39,
    'development/test_server_go.py': 37, 'development/test_rewrite_layer_move.py': 36,
    'recovery/code/js/test_code_draft_library.py': 31, 'recovery/test_stage_contracts.py': 24,
    'development/test_server_stack.py': 23, 'recovery/test_package_modules.py': 22,
    'development/test_rewrite_unity_checks.py': 20, 'core/test_unity_generation.py': 19,
    'recovery/code/js/test_code_draft_compile.py': 19, 'development/test_rewrite_diagnostics.py': 18,
    'features/code/test_corpus_replay.py': 18, 'development/test_source_refresh.py': 18,
    'features/code/test_corpus_closure.py': 17, 'development/test_server_rewrite.py': 17,
    'recovery/test_code_math.py': 15, 'recovery/code/js/test_native_methods.py': 15,
}


def shard_files(count):
    """Every test file in exactly one of `count` shards, the slowest files spread first."""
    files = sorted(p.relative_to(TESTS).as_posix() for p in TESTS.rglob('test_*.py'))
    shards, load = [set() for _ in range(count)], [0] * count
    for name in sorted(files, key=lambda f: (-SLOW.get(f, 1), f)):
        index = load.index(min(load))
        shards[index].add(name)
        load[index] += SLOW.get(name, 1)
    return shards


def pytest_configure(config):
    # On macOS the ordinary TMPDIR can have a symlink in a system-owned ancestor.
    tempfile.tempdir = str(Path(tempfile.gettempdir()).resolve())
    if os.name == 'nt':
        # Fixtures stand for files written by Unity and other tools with LF. Product code names its newline itself
        # (tests/architecture/test_portable_text_writes.py), so this default cannot hide a product defect.
        write_text = Path.write_text

        def write_lf(self, data, encoding=None, errors=None, newline=None):
            return write_text(self, data, encoding, errors, '\n' if newline is None else newline)
        Path.write_text = write_lf
    if shard := os.environ.get('GREA_TEST_SHARD'):
        index, count = map(int, shard.split('/'))
        config.grea_shard = shard_files(count)[index - 1]


def pytest_ignore_collect(collection_path, config):
    selected = getattr(config, 'grea_shard', None)
    if selected is not None and collection_path.name.startswith('test_') and collection_path.suffix == '.py':
        return collection_path.relative_to(TESTS).as_posix() not in selected or None
    return None
