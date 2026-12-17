"""Use physical temporary paths in tests of no-symlink input contracts, and split the suite for CI."""
import os
from pathlib import Path
import re
import tempfile

import pytest

TESTS = Path(__file__).parent
# Rough CI seconds (Linux, Windows) of the files that take half a minute or more on either system; every other file
# counts as DEFAULT. They only balance the shards. Source: the JUnit reports of three runs on 2026-12-17.
DEFAULT = (1, 2)
SLOW = {
    'development/test_rewrite_rename.py': (237, 296), 'recovery/test_creator38_modules.py': (71, 276),
    'recovery/code/js/test_typed_array_test262.py': (212, 232), 'repository/test_layout.py': (22, 168),
    'features/workflow/test_to_project.py': (31, 164), 'recovery/code/js/test_code_draft_values.py': (74, 104),
    'development/test_csharp.py': (101, 100), 'development/test_rewrite_round.py': (6, 97),
    'development/test_rewrite_unity_source.py': (75, 96), 'development/test_server_rewrite.py': (41, 91),
    'features/code/test_reviewed_bodies.py': (65, 81), 'recovery/test_package_modules.py': (8, 80),
    'recovery/test_stage_contracts.py': (8, 79), 'core/test_unity_generation.py': (19, 73),
    'development/test_rewrite_layer_move.py': (56, 70), 'recovery/test_native_transaction_recovery.py': (4, 62),
    'development/test_server_go.py': (39, 61), 'recovery/code/js/test_code_draft_library.py': (47, 61),
    'recovery/test_code_math.py': (12, 48), 'recovery/test_cocos34.py': (3, 46),
    'development/test_full_rewrite.py': (5, 45), 'recovery/test_structured.py': (3, 41),
    'recovery/code/js/test_code_draft_environment.py': (17, 40),
    'recovery/code/js/test_code_draft_compile.py': (30, 39), 'development/test_server_stack.py': (29, 37),
    'development/test_rewrite_diagnostics.py': (27, 37), 'recovery/test_cocos38.py': (6, 37),
    'features/code/test_corpus_replay.py': (27, 37), 'recovery/code/arm64/test_scalar_eh.py': (36, 4),
    'repository/test_release.py': (2, 35), 'development/test_rewrite_unity_checks.py': (30, 35),
    'recovery/test_creator_lts.py': (2, 34), 'recovery/code/js/test_code_postprocess.py': (10, 34),
    'features/code/test_corpus_closure.py': (28, 33), 'recovery/pipeline/test_package_launch_scene.py': (5, 33),
    'features/server/test_server_go_template.py': (33, 13), 'development/test_intake_consumer_selection.py': (5, 33),
    'development/test_source_refresh.py': (25, 31), 'recovery/code/js/test_native_methods.py': (22, 31),
    'recovery/code/arm64/test_class_init_boundary.py': (31, 1), 'recovery/test_orchestration.py': (2, 30),
}
# How skip reasons name an external tool. A job lists the tools it has installed in GREA_TEST_REQUIRED_TOOLS; a test
# that is still skipped for nothing but those tools then fails, so a whole group cannot stop running unnoticed.
TOOLS = {
    'dotnet': r'dotnet|\.NET\b|csc\.dll', 'unicorn': r'unicorn', 'node': r'\bnode(\.js)?\b|acorn|TypeScript',
    'go': r'\bGo\b', 'protoc': r'protoc\b|protobuf', 'wabt': r'WABT|wat2wasm|wasm2wat',
    'unitypy': r'UnityPy|ASTC|texture2ddecoder',
    # Tools that the workflow does not install. Naming them keeps the tests that need them skippable.
    'unity': r'Unity(?!Py)', 'ffmpeg': r'ffmpeg|ffprobe', 'shader': r'shader provider', 'docker': r'docker',
    'ilspy': r'ILSpy|ROUNDTRIP_DECOMPILER', 'protoc-gen-go': r'protoc-gen-go', 'babel': r'Babel',
    'clang': r'\bClang\b',
    # Tests that run only on request.
    'opt-in': r'\bset GREA_|^Explicit |--integration',
}


def required_tools():
    declared = set(filter(None, os.environ.get('GREA_TEST_REQUIRED_TOOLS', '').split(',')))
    if unknown := declared - set(TOOLS):
        raise pytest.UsageError('Unknown tool in GREA_TEST_REQUIRED_TOOLS: ' + ', '.join(sorted(unknown)))
    return declared


def missing_declared_tools(reason, declared):
    """The tools a skip reason names, if this job declares every one of them; otherwise nothing."""
    named = {tool for tool, pattern in TOOLS.items() if re.search(pattern, reason, re.IGNORECASE)}
    return named if named <= declared else set()


def reject_declared_skip(report, declared):
    if report.skipped and not hasattr(report, 'wasxfail') and isinstance(report.longrepr, tuple):
        path, line, reason = report.longrepr
        reason = reason.removeprefix('Skipped: ')
        if tools := missing_declared_tools(reason, declared):
            report.outcome = 'failed'
            report.longrepr = (f'{path}:{line}: {reason}\nThis job declares {", ".join(sorted(tools))} in '
                               'GREA_TEST_REQUIRED_TOOLS, so the test must run here.')


@pytest.hookimpl(wrapper=True, trylast=True)
def pytest_runtest_makereport(item):
    report = yield
    reject_declared_skip(report, item.config.grea_required_tools)
    return report


@pytest.hookimpl(wrapper=True, trylast=True)
def pytest_make_collect_report(collector):
    report = yield
    reject_declared_skip(report, collector.config.grea_required_tools)
    return report


def shard_files(count):
    """Every test file in exactly one of `count` shards, the slowest files spread first."""
    def seconds(name):
        return SLOW.get(name, DEFAULT)[os.name == 'nt']
    files = sorted(p.relative_to(TESTS).as_posix() for p in TESTS.rglob('test_*.py'))
    shards, load = [set() for _ in range(count)], [0] * count
    for name in sorted(files, key=lambda f: (-seconds(f), f)):
        index = load.index(min(load))
        shards[index].add(name)
        load[index] += seconds(name)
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
    config.grea_required_tools = required_tools()
    if shard := os.environ.get('GREA_TEST_SHARD'):
        index, count = map(int, shard.split('/'))
        config.grea_shard = shard_files(count)[index - 1]


def pytest_ignore_collect(collection_path, config):
    selected = getattr(config, 'grea_shard', None)
    if selected is not None and collection_path.name.startswith('test_') and collection_path.suffix == '.py':
        return collection_path.relative_to(TESTS).as_posix() not in selected or None
    return None
