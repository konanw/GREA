"""pytest plugin: statement coverage of a line range of one file, without coverage.py.

    COVER_FILE=src/.../module.py COVER_RANGE=100-400 PYTHONPATH=src:scripts/refactor python -m pytest TESTS -p line_cover

Use it to judge how much of a function the tests exercise before relying on a call trace alone.
"""
import ast
import os
import sys
import threading

FILE = os.path.realpath(os.environ['COVER_FILE'])
LO, HI = map(int, os.environ['COVER_RANGE'].split('-'))
hit = set()


def tracer(frame, event, arg):
    if os.path.realpath(frame.f_code.co_filename) != FILE:
        return None

    def local(frame, event, arg):
        if event == 'line' and LO <= frame.f_lineno <= HI:
            hit.add(frame.f_lineno)
        return local
    return local


sys.settrace(tracer)
threading.settrace(tracer)


def pytest_sessionfinish(session):
    tree = ast.parse(open(FILE).read())
    stmt_lines = {n.lineno for n in ast.walk(tree) if isinstance(n, ast.stmt) and LO <= n.lineno <= HI}
    covered = stmt_lines & hit
    print(f'\nLINE COVER {len(covered)}/{len(stmt_lines)} statements ({100 * len(covered) / max(1, len(stmt_lines)):.0f}%)')
