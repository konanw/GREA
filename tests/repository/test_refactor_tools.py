"""The mechanical refactoring tools in scripts/refactor keep behavior: each test rewrites a small synthetic module and
compares the original and the rewritten code on the same inputs."""
import ast
import importlib
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / 'scripts/refactor'


def run_tool(name, *args):
    done = subprocess.run([sys.executable, str(TOOLS / name), *map(str, args)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout + done.stderr


def load(root, module):
    sys.path.insert(0, str(root))
    try:
        for name in [m for m in sys.modules if m == module.split('.')[0] or m.startswith(module.split('.')[0] + '.')]:
            del sys.modules[name]
        return importlib.import_module(module)
    finally:
        sys.path.remove(str(root))


def outcome(fn, *args, **kwargs):
    try:
        return 'ok', fn(*args, **kwargs)
    except Exception as error:  # the same exception type and message must come out
        return 'raise', type(error).__name__, str(error)


def package(root, name, files):
    (root / name).mkdir(parents=True)
    (root / name / '__init__.py').write_text('')
    for file, text in files.items():
        (root / name / file).write_text(textwrap.dedent(text).lstrip())


def config(path, **values):
    path.write_text('CONFIG = ' + repr(values) + '\n')
    return path


TO_CLASS = '''
from functools import lru_cache


def compute(items, scale=2):
    total = 0
    seen = []

    @lru_cache(maxsize=None)
    def weight(x):
        return x * scale

    def add(x):
        nonlocal total
        total += weight(x)
        seen.append(x)

    for x in items:
        add(x)
    return total, seen
'''


def test_to_class_keeps_results_and_per_call_caches(tmp_path):
    package(tmp_path / 'a', 'orig', {'mod.py': TO_CLASS})
    package(tmp_path / 'b', 'conv', {'mod.py': TO_CLASS})
    run_tool('to_class.py', tmp_path / 'b/conv/mod.py', 'compute', '_Compute')
    converted = (tmp_path / 'b/conv/mod.py').read_text()
    assert 'class _Compute' in converted and 'self = _Compute()' in converted
    before, after = load(tmp_path / 'a', 'orig.mod'), load(tmp_path / 'b', 'conv.mod')
    for args in [([1, 2, 3],), ([], 5), ([4, 4], 3)]:
        assert outcome(before.compute, *args) == outcome(after.compute, *args)


PHASES = '''
import functools


def deco(f):
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        return ('wrapped', f(*args, **kwargs))
    return wrapper


@deco
def process(data, limit=3):
    import math
    out = []
    count = 0

    def scaled(v):
        return v * factor
    factor = 2
    for v in data:
        if v < 0:
            return 'negative'
        out.append(scaled(v))
        count += 1
    factor = 10
    extra = [scaled(v) for v in data[:limit]]
    if not extra:
        return 'empty'
    root = math.sqrt(len(out))
    total = sum(out) + sum(extra) + count
    return total, round(root, 3)
'''


def test_split_phases_keeps_closures_loop_returns_imports_and_decorators(tmp_path):
    package(tmp_path / 'a', 'orig', {'mod.py': PHASES})
    package(tmp_path / 'b', 'pkg', {'mod.py': PHASES})
    cfg = config(tmp_path / 'cfg.py', file='pkg/mod.py', function='process', container=[], owner=None, state='st',
                 state_class='_ProcessLocals', params=['data', 'limit'], value_returns=True, result_var='phase_result',
                 return_name='_Result', return_define=True,
                 phases=[('_gather', 0, 'Collect scaled values.'), ('_extend', 6, 'Extend with a new factor.'),
                         ('_finish', 10, 'Totals.')])
    report = run_tool('split_phases.py', tmp_path / 'b', cfg)
    shared = report.split('crossing:', 1)[1].split('\n', 1)[0]
    assert "'factor'" in shared   # the closure must see the factor a later phase assigns
    text = (tmp_path / 'b/pkg/mod.py').read_text()
    tree = ast.parse(text)
    process = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'process')
    assert [ast.unparse(d) for d in process.decorator_list] == ['deco']
    assert {'_gather', '_extend', '_finish'} <= {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    before, after = load(tmp_path / 'a', 'orig.mod'), load(tmp_path / 'b', 'pkg.mod')
    for args in [([1, 2, 3],), ([1, -1],), ([],), ([5, 6, 7, 8], 2), ([2.5, 'x'],)]:
        assert outcome(before.process, *args) == outcome(after.process, *args), args
    assert run_tool('check_names.py', tmp_path / 'b/pkg/mod.py')
    run_tool('check_returns.py', tmp_path / 'b/pkg/mod.py', '_Result', '_gather', '_extend', '_finish=raw')


CHAIN = '''
class Machine:
    def run(self, program):
        pc = 0
        acc = 0
        out = []
        while pc < len(program):
            op, arg = program[pc]
            if op == 'add':
                acc += arg
            elif op == 'jmp':
                pc = arg
                continue
            elif op == 'out' and (shown := str(acc)):
                out.append(shown)
            elif op == 'halt':
                return acc, out
            elif op == 'neg':
                acc = -acc
            else:
                raise ValueError(op)
            pc += 1
        return acc, out
'''


def test_split_chain_keeps_dispatch_order_continue_return_and_errors(tmp_path):
    package(tmp_path / 'a', 'orig', {'machine.py': CHAIN})
    package(tmp_path / 'b', 'pkg', {'machine.py': CHAIN})
    cfg = config(tmp_path / 'cfg.py', file='pkg/machine.py', cls='Machine', method='run', base_pkg='pkg', relative=True,
                 state_class='_RunState', signals_module='signals',
                 groups=[('machine_flow', 'FlowSteps', 'flow_step', 0, 'Arithmetic and jumps.'),
                         ('machine_output', 'OutputSteps', 'output_step', 2, 'Output, halt and the rest.')])
    run_tool('split_chain.py', tmp_path / 'b', cfg)
    before, after = load(tmp_path / 'a', 'orig.machine'), load(tmp_path / 'b', 'pkg.machine')
    programs = [[('add', 2), ('out', 0), ('neg', 0), ('out', 0), ('halt', 0)],
                [('add', 1), ('jmp', 3), ('add', 100), ('out', 0)],
                [('add', 0), ('out', 0)],
                [('bad', 0)]]
    for program in programs:
        assert outcome(before.Machine().run, program) == outcome(after.Machine().run, program), program


def test_definite_assignment_flags_only_reads_that_may_come_first():
    sys.path.insert(0, str(TOOLS))
    try:
        from definite import DefiniteAssignment
    finally:
        sys.path.remove(str(TOOLS))

    def flagged(code, names):
        da = DefiniteAssignment(set(names))
        da.block(ast.parse(textwrap.dedent(code)).body, set())
        return da.flagged

    assert flagged('if c:\n    x = 1\nelse:\n    x = 2\ny = x\n', ['x']) == set()
    assert flagged('if c:\n    x = 1\ny = x\n', ['x']) == {'x'}
    assert flagged('if c:\n    x = 1\nelse:\n    raise E\ny = x\n', ['x']) == set()
    assert flagged('if a and (m := f()) and m.ok:\n    use(m)\n', ['m']) == set()
    assert flagged('r = [m for b in bs if (m := g(b)) for z in [m]]\n', ['m', 'z']) == set()
    assert flagged('for i in xs:\n    v = i\nuse(v)\n', ['v']) == {'v'}


MOVES = '''
import math


def area(r):
    return math.pi * r * r


class Shape:
    def __init__(self, r):
        self.r = r

    def size(self):
        return area(self.r)

    def ratio(self):
        return self.size() / max(1, self.r)
'''


def test_move_toplevel_and_methods_keep_imports_working(tmp_path):
    package(tmp_path / 'b', 'pkg', {'shapes.py': MOVES})
    run_tool('move_toplevel.py', tmp_path / 'b', 'pkg/shapes.py', 'shape_math', 'Area helpers.', 'area')
    cfg = config(tmp_path / 'cfg.py', file='pkg/shapes.py', cls='Shape', base_pkg='pkg', relative=True,
                 modules=[('shape_ratios', 'RatioMethods', 'Ratios of a shape.', ['ratio'], [])])
    run_tool('move_methods.py', tmp_path / 'b', cfg)
    mod = load(tmp_path / 'b', 'pkg.shapes')
    assert mod.area(1) == pytest.approx(3.14159, rel=1e-5)   # still importable from the original module
    assert mod.Shape(2).ratio() == pytest.approx(mod.area(2) / 2)
    assert 'def ratio' not in (tmp_path / 'b/pkg/shapes.py').read_text()


def test_check_returns_reports_a_return_that_bypasses_the_signal(tmp_path):
    path = tmp_path / 'phases.py'
    path.write_text('def step(st):\n    for x in st:\n        return x\n')
    done = subprocess.run([sys.executable, str(TOOLS / 'check_returns.py'), str(path), 'Signal', 'step'],
                          capture_output=True, text=True)
    assert done.returncode == 1 and 'line 3' in done.stdout
    path.write_text('def step(st):\n    return Signal(st, 1)\n')
    done = subprocess.run([sys.executable, str(TOOLS / 'check_returns.py'), str(path), 'Signal', 'step'],
                          capture_output=True, text=True)
    assert done.returncode == 1 and 'must wrap one value' in done.stdout
