#!/usr/bin/env python3
"""Split a contiguous range of statements of one function into phase functions (mechanical, behavior-preserving).

    python scripts/refactor/split_phases.py REPO_ROOT CONFIG.py [--verbose]

The file is rewritten in place; run it on a scratch copy first and compare behavior before and after (see README.md).

Config (a Python file defining CONFIG = dict(...)):
  file          module path, relative to REPO_ROOT
  function      'name' (module-level function) or 'Class.method'
  container     index path from the function to the statement list: [] (function body), [12, 'body'] (the body of
                the function's statement 12, e.g. a try or a loop)
  phases        [(name, first statement index, docstring)], contiguous, covering [first, end)
  end           index after the last statement of the range (default: end of the container)
  owner         class that receives the phase methods (appended at its end); None: module-level phase functions
                placed after the function
  state         'self' (shared names become attributes of the object the function holds as `self`) or a name such
                as 'cs' (a per-call object `<state> = <state_class>()` made at function start; none when nothing
                is shared)
  state_class   class of a non-self state, with __slots__ = the shared names; state_doc is its docstring
  params        names passed as arguments to the phases that use them (loop targets, options never stored)
  param_attrs   function parameters the state already holds under the same name (read through an entry alias)
  attr_aliases  locals that are entry aliases of the same-named attribute (`rows = self.rows`)
  loop_body     the container is the body of a loop at function level: a loop-level `continue` ends the iteration
  bare_return_ends_function  a bare `return` in a phase becomes `return PHASE_DONE`, checked by the caller
  value_returns `return x` in a phase becomes `return <return_name>(x)`; the caller returns `.value`
                (return_name default 'Return'; return_define defines that class here; return_import imports it)
  result_var    the caller's variable for a phase result (default 'flow')
  reviewed      names whose flagged reads were checked by hand (correlated guards); they stay local
  clash_files   other modules whose `self.<attr>` and method names a new attribute must not reuse
  replace_outer_lines / drop_outer_lines   exact outer lines to rewrite or drop after the move
  call_prefix   receiver used to call phases (default 'self.' for methods, '' for module-level phases)

Rules that keep behavior unchanged:
- A name is shared when some read in some unit (a phase, or the function's code outside the range) may run before
  an assignment in that unit (definite assignment). Shared names live on the state everywhere; a phase that only
  reads one, and that every path into it has assigned, takes an entry alias instead. Other names stay plain locals.
- A name a closure (nested def or lambda) reads and that a later phase, or code after the range, reassigns is shared,
  since the closure reads it when called. An entry alias is refused when a closure of that phase reads it and it is
  reassigned later.
- Every `return` in a phase, at any loop depth, is turned into the phase signal; `continue`/`break` only at loop
  level. Imports in the function body are repeated in each phase that uses them (modules are cached). A nested def
  used by later phases stays in its phase and is stored on the state right after it.
- Text is edited in place by AST positions; moved lines are re-indented except the interior lines of multi-line
  strings; new classes go above the function's decorators.
"""
import ast
import io
import runpy
import textwrap
import sys
import tokenize
from pathlib import Path

from definite import DA
from scopes import build, char_col, import_insert_line, resolve, wrap_edits

ROOT = Path(sys.argv[1])
CFG = runpy.run_path(sys.argv[2])['CONFIG']
VERBOSE = '--verbose' in sys.argv[3:]
PATH = ROOT / CFG['file']
src = PATH.read_text()
lines = src.split('\n')
tree = ast.parse(src)
state = CFG['state']
params = list(CFG.get('params', []))
loop_body = CFG.get('loop_body', False)

if '.' in CFG['function']:
    cname, fname = CFG['function'].split('.')
    holder = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cname)
    func = next(n for n in holder.body if isinstance(n, ast.FunctionDef) and n.name == fname)
else:
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == CFG['function'])
container = func.body
for step in CFG['container']:
    container = container[step] if isinstance(step, int) else getattr(container, step)
end = CFG.get('end', len(container))
cuts = [p[1] for p in CFG['phases']] + [end]
assert cuts == sorted(cuts) and len(set(cuts)) == len(cuts), cuts
phase_stmts = [container[cuts[i]:cuts[i + 1]] for i in range(len(CFG['phases']))]
for i in cuts[:-1]:
    if i > 0:
        assert container[i].lineno > container[i - 1].end_lineno, f'statement {i} shares a line with the previous one'
if end < len(container):
    assert container[end].lineno > container[end - 1].end_lineno
first_line_of_range = phase_stmts[0][0].lineno
last_line_of_range = phase_stmts[-1][-1].end_lineno


def phase_of(line):
    for i, ss in enumerate(phase_stmts):
        if ss[0].lineno <= line <= ss[-1].end_lineno:
            return i
    return 'out'


# ---- names of the function's own scope
root, scopes, owner_of, names = build(func)
uses = {}
for n in names:
    if resolve(owner_of[id(n)], n.id) is root:
        uses.setdefault(n.id, []).append(n)
fparams = {a.arg for a in func.args.posonlyargs + func.args.args + func.args.kwonlyargs}
for bad in (ast.Global, ast.Nonlocal):
    assert not [x for x in ast.walk(func) if isinstance(x, bad)], bad
for name in (state, CFG.get('result_var', 'flow')):
    if state != 'self':
        assert name not in uses, f'{name} already used in the function'
regions = {k: {phase_of(x.lineno) for x in v} for k, v in uses.items()}
stored = {}
for k, v in uses.items():
    for x in v:
        if isinstance(x.ctx, (ast.Store, ast.Del)):
            stored.setdefault(k, set()).add(phase_of(x.lineno))
special = {}  # names bound by statements that cannot bind attributes: import, def, except-as, walrus
for x in ast.walk(func):
    if x is func:
        continue
    if isinstance(x, (ast.Import, ast.ImportFrom)):
        for a in x.names:
            special.setdefault((a.asname or a.name).split('.')[0], set()).add((phase_of(x.lineno), x))
    elif isinstance(x, ast.FunctionDef):
        special.setdefault(x.name, set()).add((phase_of(x.lineno), x))
    elif isinstance(x, ast.ExceptHandler) and x.name:
        special.setdefault(x.name, set()).add((phase_of(x.lineno), x))
    elif isinstance(x, ast.NamedExpr):
        special.setdefault(x.target.id, set()).add((phase_of(x.lineno), x))
# only names of the function's scope matter (nested function's own imports/defs are not ours)
special = {k: v for k, v in special.items() if k in uses or any(isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef)) for _, n in v)}
for k, v in special.items():
    regions.setdefault(k, set()).update(p for p, _ in v)
    stored.setdefault(k, set()).update(p for p, _ in v)

# Names bound by imports directly in the function body: a phase that uses one repeats the import (modules are
# cached, so it binds the same object) instead of sharing the name.
replicable = {}
for s in func.body:
    if isinstance(s, (ast.Import, ast.ImportFrom)):
        for a in s.names:
            replicable[(a.asname or a.name).split('.')[0]] = (s, a)
tracked = (set(uses) | set(special)) - {'self'} - set(params) - set(replicable)
flagged = set()
phase_where = {}
for ss in phase_stmts:
    da = DA(tracked)
    da.block(ss, set())
    flagged |= da.flagged
    for k, v in da.where.items():
        phase_where.setdefault(k, set()).update(v)
# the function's code outside the range: before it, the range kills what phases assign, then after it
outer = DA(tracked)
d = set(fparams)
path_to = []
stmts = func.body
for step in CFG['container']:
    if isinstance(step, int):
        path_to.append(stmts[step])
        stmts = stmts[step]
    else:
        stmts = getattr(stmts, step)


def outside_block(stmts, d):
    """DA over statements, descending only into the statement chain that holds the range."""
    for s in stmts:
        if any(s is p for p in path_to):
            # header expressions of the enclosing statement (loop target / iter, try) are evaluated here
            if isinstance(s, ast.For):
                outer.expr(s.iter, d)
                d = d | outer.target(s.target, d)
            inner = container if s is path_to[-1] else None
            before = set(d)
            if inner is None:
                nxt = path_to[path_to.index(s) + 1]
                for field in ('body', 'orelse', 'handlers', 'finalbody'):
                    seq_ = getattr(s, field, None)
                    if isinstance(seq_, list) and any(x is nxt for x in seq_):
                        d = outside_block(seq_, d)
                        break
            else:
                d = outside_block(container, d)
            if isinstance(s, ast.Try):
                # a handler may run after any phase: it sees only what was assigned before the try, minus what
                # phases (re)assign
                killed = {k for k, v in stored.items() if v - {'out'}}
                for h in s.handlers:
                    outer.block(h.body, (before - killed) | ({h.name} if h.name else set()))
                outer.block(s.orelse, d)
                outer.block(s.finalbody, before - killed)
            continue
        if stmts is container and any(s is x for ss in phase_stmts for x in ss):
            if s is phase_stmts[0][0]:
                d = d - {k for k, v in stored.items() if v - {'out'}}
            continue
        d, done = outer.stmt(s, d)
        if done:
            d = set(tracked)
    return d


outside_block(func.body, d)
flagged |= outer.flagged

# Names reviewed by hand: every flagged read is under a guard implying an assignment in the same unit.
reviewed = set(CFG.get('reviewed', ()))
assert reviewed <= flagged, f'reviewed names that are not flagged: {sorted(reviewed - flagged)}'
flagged -= reviewed
crossing = set()
for k in tracked:
    r = regions.get(k, set())
    if len(r) > 1 and k in flagged:
        crossing.add(k)
    elif len(r) == 1 and k in flagged and (r - {'out'}) and loop_body:
        crossing.add(k)  # may be carried between calls of the same phase (loop iterations)
if VERBOSE:
    for k in sorted(crossing):
        print('  flagged reads', k, 'outside', sorted(outer.where.get(k, ()))[:6], 'phases',
              sorted(phase_where.get(k, ()))[:6], file=sys.stderr)
# Closures: a nested function (or lambda) reads its free names when it is called, which may be after another phase
# (or the code outside the range) reassigned them. Such a name must be shared through the state, never copied.
closure_promoted = set()
for node in ast.walk(func):
    if node is func or not isinstance(node, (ast.FunctionDef, ast.Lambda, ast.AsyncFunctionDef)):
        continue
    home = phase_of(node.lineno)
    inner_ids = {id(x) for x in ast.walk(node)}
    for k, xs in uses.items():
        if k in crossing or k in ('self', state):
            continue
        captured = any(id(x) in inner_ids and isinstance(x.ctx, ast.Load) for x in xs)
        if not captured:
            continue
        # only a reassignment that can run after the closure exists matters: a later phase, or code after the range
        later = set()
        for x in xs:
            if not isinstance(x.ctx, (ast.Store, ast.Del)) or id(x) in inner_ids:
                continue
            q = phase_of(x.lineno)
            if (q == 'out' and x.lineno > last_line_of_range and home != 'out') or (
                    isinstance(q, int) and isinstance(home, int) and q > home):
                later.add(q)
        if later:
            closure_promoted.add(k)
assert not (closure_promoted & set(special)), f'closure-captured def/import names reassigned elsewhere: {closure_promoted & set(special)}'
assert not (closure_promoted & set(params)), f'closure-captured parameters reassigned elsewhere: {closure_promoted & set(params)}'
print('promoted for closures:', sorted(closure_promoted))
crossing |= closure_promoted
for k, (s, _) in replicable.items():  # an import inside a phase must not feed code after the range
    if phase_of(s.lineno) != 'out':
        late = [x.lineno for x in uses.get(k, []) if phase_of(x.lineno) == 'out' and x.lineno > s.lineno]
        assert not late, f'{k} imported in a phase is used after the range at {late}'
bad = {k for k in crossing if k in special}
# A nested function defined once at the top level of a phase may be shared: its home phase keeps the plain `def`
# and then stores it on the state; later phases read it through an entry alias.
shared_defs = {}
for k in sorted(bad):
    binds = special[k]
    if len(binds) == 1:
        (home_, node_), = binds
        if isinstance(node_, ast.FunctionDef) and isinstance(home_, int) and any(node_ is s for s in phase_stmts[home_]):
            stores_elsewhere = [x for x in uses.get(k, []) if isinstance(x.ctx, (ast.Store, ast.Del))]
            if not stores_elsewhere:
                shared_defs[k] = (home_, node_)
bad -= set(shared_defs)
assert not bad, f'crossing names bound by import/def/except/walrus: {sorted(bad)}'
# Function parameters the state already holds under the same name (e.g. _Prepare.__init__ stores args, spec):
# phases read them through an entry alias; the function itself keeps using its parameter.
param_attrs = set(CFG.get('param_attrs', ())) & crossing
for k in param_attrs:
    assert (k in fparams and not stored.get(k)) or k in CFG.get('attr_aliases', ()), f'{k} must be an unassigned parameter'
# Locals that are entry aliases of the same-named attribute (`rows = self.rows`) and that no phase reassigns.
attr_aliases = set(CFG.get('attr_aliases', ())) & crossing
for k in attr_aliases:
    assert stored.get(k, set()) <= {'out'}, f'{k} is reassigned inside a phase'
    for x in uses[k]:
        if isinstance(x.ctx, ast.Store):
            stmt_ = next(s for s in ast.walk(func) if isinstance(s, ast.Assign) and any(t is x or any(e is x for e in getattr(t, 'elts', [])) for t in s.targets))
            vals = stmt_.value.elts if isinstance(stmt_.value, ast.Tuple) else [stmt_.value]
            tgts = stmt_.targets[0].elts if isinstance(stmt_.targets[0], ast.Tuple) else [stmt_.targets[0]]
            pair = dict(zip([t.id for t in tgts], [ast.unparse(v) for v in vals]))
            assert pair.get(k) == f'self.{k}', f'{k} is assigned something other than self.{k}'
param_attrs |= attr_aliases
unknown_params = (crossing & fparams) - param_attrs
assert not unknown_params, f'parameters used by phases need param_attrs or params: {sorted(unknown_params)}'
if state == 'self':
    taken = set()
    others = [ast.parse((ROOT / f).read_text()) for f in CFG.get('clash_files', ())]
    for x in (n for t_ in [tree] + others for n in ast.walk(t_)):
        if isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name) and x.value.id == 'self':
            taken.add(x.attr)
        if isinstance(x, ast.FunctionDef):
            taken.add(x.name)
    clash = (crossing - param_attrs) & taken
    assert not clash, f'crossing names clash with existing self attributes or methods: {sorted(clash)}'

# entry definite sets for aliases
pipe = DA(tracked)
d = set(fparams)
entry = []
stmts_ = func.body
for node_ in path_to:  # statements before each enclosing statement, then its header bindings
    d, _ = pipe.block(stmts_[:next(k for k, x in enumerate(stmts_) if x is node_)], d)
    if isinstance(node_, ast.For):
        d = d | pipe.target(node_.target, d)
    nxt_ = path_to[path_to.index(node_) + 1] if node_ is not path_to[-1] else None
    stmts_ = container if nxt_ is None else next(getattr(node_, f) for f in ('body', 'orelse', 'handlers', 'finalbody')
                                                   if isinstance(getattr(node_, f, None), list) and any(x is nxt_ for x in getattr(node_, f)))
d, _ = pipe.block(container[:cuts[0]], d)
for ss in phase_stmts:
    entry.append(set(d))
    d, done = pipe.block(ss, d)
attr, alias = {}, {}
for i in range(len(phase_stmts)):
    attr[i], alias[i] = set(), set()
for k in crossing:
    for p in regions[k]:
        if p == 'out':
            continue
        if k in shared_defs and p == shared_defs[k][0]:
            continue                      # the home phase keeps its own def
        if k in param_attrs:
            alias[p].add(k)
        elif k in shared_defs and k in entry[p] and p not in stored.get(k, set()):
            alias[p].add(k)
        elif p in stored.get(k, set()) or k not in entry[p]:
            attr[p].add(k)
        else:
            alias[p].add(k)
for p, names_ in alias.items():
    for k in names_:
        outside_after = any(isinstance(x.ctx, (ast.Store, ast.Del)) and phase_of(x.lineno) == 'out'
                            and x.lineno > first_line_of_range for x in uses.get(k, []))
        later = {q for q in stored.get(k, set()) if q != 'out' and q > p} | ({'out'} if outside_after else set())
        if not later:
            continue
        # a later reassignment only matters to a closure of this phase that keeps reading the alias
        closures_here = [n for n in ast.walk(func) if n is not func and isinstance(n, (ast.FunctionDef, ast.Lambda))
                         and phase_of(n.lineno) == p]
        captured_here = any(isinstance(x, ast.Name) and x.id == k and isinstance(x.ctx, ast.Load)
                            for n in closures_here for x in ast.walk(n))
        assert not captured_here, f'{k} is aliased in phase {p}, read by a closure there, and reassigned later in {later}'
print('crossing:', len(crossing), sorted(crossing))
use_state = state != 'self' and bool(crossing)   # no shared names: no state object at all
RET = CFG.get('return_name', 'Return')
for i, (name, *_) in enumerate(CFG['phases']):
    print(f'  {name:24} attr: {sorted(attr[i])}  alias: {sorted(alias[i])}')


# ---- edits
edits = []
for k in crossing - param_attrs:
    for x in uses.get(k, []):
        p = phase_of(x.lineno)
        if p == 'out' or k in attr[p]:
            i = x.lineno - 1
            edits.append((i, char_col(lines[i], x.col_offset), char_col(lines[i], x.end_col_offset), f'{state}.{k}'))
CONT = 'PHASE_CONTINUE'
single = len(phase_stmts) == 1


def loop_level(stmts, kinds):
    found = []

    def visit(n, inner):
        if isinstance(n, (ast.FunctionDef, ast.Lambda, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        # a return leaves the function from any loop depth; break/continue only matter at the loop level itself
        if isinstance(n, kinds) and (not inner or isinstance(n, ast.Return)):
            found.append(n)
        for field, value in ast.iter_fields(n):
            nested = inner or (isinstance(n, (ast.For, ast.While)) and field in ('body', 'orelse'))
            for x in (value if isinstance(value, list) else [value]):
                if isinstance(x, ast.AST):
                    visit(x, nested)

    for s in stmts:
        visit(s, False)
    return found


returns_in = {}
for i, ss in enumerate(phase_stmts):
    for x in loop_level(ss, (ast.Break,)):
        raise SystemExit(f'loop-level break at line {x.lineno}')
    conts = loop_level(ss, (ast.Continue,))
    if conts and not loop_body:
        raise SystemExit(f'continue at line {conts[0].lineno} outside a loop body container')
    for x in conts:
        k = x.lineno - 1
        edits.append((k, char_col(lines[k], x.col_offset), char_col(lines[k], x.end_col_offset),
                      'return' if single else f'return {CONT}'))
    rets = loop_level(ss, (ast.Return,))
    returns_in[i] = rets
    if rets and not (i == len(phase_stmts) - 1 and isinstance(ss[-1], ast.Return)) and CFG.get('value_returns'):
        # A return ends the whole function with its value: the phase hands it back wrapped, None means go on.
        for r in rets:
            if r.value is None:
                k = r.lineno - 1
                edits.append((k, char_col(lines[k], r.col_offset), char_col(lines[k], r.end_col_offset), f'return {RET}(None)'))
            else:
                edits.extend(wrap_edits(lines, r.value, RET))
        returns_in[i] = 'value'
    elif rets and not (i == len(phase_stmts) - 1 and isinstance(ss[-1], ast.Return)):
        # A bare return ends the whole function, which returns None: the phase reports PHASE_DONE instead.
        if not (CFG.get('bare_return_ends_function') and all(r.value is None for r in rets)):
            raise SystemExit(f'return inside phase {CFG["phases"][i][0]} at line {rets[0].lineno}: unsupported')
        for r in rets:
            k = r.lineno - 1
            edits.append((k, char_col(lines[k], r.col_offset), char_col(lines[k], r.end_col_offset), 'return PHASE_DONE'))
        returns_in[i] = 'done'
new = list(lines)
for k, s, e, text in sorted(edits, key=lambda z: (z[0], z[1]), reverse=True):
    new[k] = new[k][:s] + text + new[k][e:]
# shared functions: the home phase stores its def on the state right after defining it
for k, (home_, node_) in shared_defs.items():
    new[node_.end_lineno - 1] += '\n' + ' ' * node_.col_offset + f'{state}.{k} = {k}'

# interior lines of multi-line strings must keep their text
string_interior = set()
for tok in tokenize.generate_tokens(io.StringIO(src).readline):
    if tok.type == tokenize.STRING and tok.end[0] > tok.start[0]:
        string_interior.update(range(tok.start[0] + 1, tok.end[0] + 1))  # 1-based lines after the first
indent = phase_stmts[0][0].col_offset
module_level = CFG.get('owner') is None   # phases become module-level functions
base = '' if module_level else '    '
shift = len(base) + 4 - indent


def reindent(k, text):  # k = 0-based line index
    if not text.strip():
        return ''
    if (k + 1) in string_interior:
        return text
    if shift >= 0:
        return ' ' * shift + text
    assert text[:-shift].strip() == '', text
    return text[-shift:]


def first_line(ss):
    k = ss[0].lineno - 1
    while k > 0 and new[k - 1].startswith(' ' * indent + '#'):
        k -= 1
    return k


methods = []
for i, (mname, _, doc) in enumerate(CFG['phases']):
    lo = first_line(phase_stmts[i])
    hi = first_line(phase_stmts[i + 1]) if i + 1 < len(phase_stmts) else phase_stmts[i][-1].end_lineno
    body = [reindent(k, part) for k in range(lo, hi) for part in new[k].split('\n')]
    while body and not body[-1].strip():
        body.pop()
    used_here = {x.id for s in phase_stmts[i] for x in ast.walk(s) if isinstance(x, ast.Name)}
    mparams = [p for p in params if p in used_here]
    sig = ([] if module_level else ['self']) + ([state] if use_state else []) + mparams
    head = [f'{base}def {mname}({", ".join(sig)}):']
    inner = base + '    '
    wrapped = textwrap.wrap(doc, 104)
    head += ([f'{inner}"""{doc}"""'] if len(wrapped) == 1 else
             [inner + '"""' + wrapped[0]] + [inner + w for w in wrapped[1:-1]] + [inner + wrapped[-1] + '"""'])
    own_imports = {id(s) for s in phase_stmts[i] if isinstance(s, (ast.Import, ast.ImportFrom))}
    by_stmt = {}
    for k in sorted(used_here & set(replicable)):
        s, a = replicable[k]
        if id(s) not in own_imports:
            by_stmt.setdefault(id(s), (s, []))[1].append(a)
    for s, aliases in sorted(by_stmt.values(), key=lambda v: v[0].lineno):
        names_ = ', '.join(a.name + (f' as {a.asname}' if a.asname else '') for a in aliases)
        head.append(inner + (f'import {names_}' if isinstance(s, ast.Import) else
                             f'from {"." * s.level}{s.module or ""} import {names_}'))
    al = sorted(alias[i])
    for c in range(0, len(al), 6):
        part = al[c:c + 6]
        if len(part) == 1:
            head.append(inner + f'{part[0]} = {"self" if part[0] in param_attrs else state}.{part[0]}')
        else:
            head.append(inner + ', '.join(part) + ' = ' +
                        ', '.join(f'{"self" if n in param_attrs else state}.{n}' for n in part))
    methods.append((mname, mparams, '\n'.join(head + body)))

# call site
pad = ' ' * indent
call = []
recv = CFG.get('call_prefix', '' if module_level else 'self.')
for i, (mname, mparams, _) in enumerate(methods):
    args = ', '.join(([state] if use_state else []) + mparams)
    expr = f'{recv}{mname}({args})'
    if returns_in[i] == 'done':
        call.append(pad + f'if {expr} is PHASE_DONE:')
        call.append(pad + '    return')
    elif returns_in[i] == 'value':
        rv = CFG.get('result_var', 'flow')
        call.append(pad + f'{rv} = {expr}')
        call.append(pad + f'if {rv} is not None:')
        call.append(pad + f'    return {rv}.value')
    elif i == len(methods) - 1 and returns_in[i]:
        call.append(pad + 'return ' + expr)
    elif loop_body and not single and loop_level(phase_stmts[i], (ast.Continue,)):
        call.append(pad + f'if {expr} is {CONT}:')
        call.append(pad + '    continue')
    else:
        call.append(pad + expr)
lo = first_line(phase_stmts[0])
hi = phase_stmts[-1][-1].end_lineno
# function-body imports outside the range whose names only the phases use: each phase now imports them itself
outer_imports = {}
for k_, (s, a) in replicable.items():
    if phase_of(s.lineno) == 'out':
        outer_imports.setdefault(id(s), (s, []))[1].append((k_, a))
for s, entries in outer_imports.values():
    still = [a for k_, a in entries if any(phase_of(x.lineno) == 'out' for x in uses.get(k_, []))]
    if len(still) == len(entries):
        continue
    assert s.lineno == s.end_lineno, 'multi-line import outside the range'
    k = s.lineno - 1
    if not still:
        new[k] = None
    else:
        names_ = ', '.join(a.name + (f' as {a.asname}' if a.asname else '') for a in still)
        new[k] = new[k][:len(new[k]) - len(new[k].lstrip())] + (
            f'import {names_}' if isinstance(s, ast.Import) else f'from {"." * s.level}{s.module or ""} import {names_}')
out = [x for x in new[:lo] if x is not None] + call + [x for x in new[hi:] if x is not None]
for old_, new_ in CFG.get('replace_outer_lines', {}).items():
    hits = [k for k, line_ in enumerate(out) if line_.strip() == old_]
    assert len(hits) == 1, f'replace_outer_lines: {old_!r} matched {len(hits)} times'
    out[hits[0]] = out[hits[0]][:len(out[hits[0]]) - len(out[hits[0]].lstrip())] + new_
drop = set(CFG.get('drop_outer_lines', ()))
before_drop = len(out)
out = [line_ for line_ in out if line_.strip() not in drop]
assert before_drop - len(out) == len(drop), 'drop_outer_lines did not match exactly once each'
# state object at function start (non-self state)
if use_state:
    body0 = func.body[0]
    has_doc = isinstance(body0, ast.Expr) and isinstance(getattr(body0, 'value', None), ast.Constant) and isinstance(body0.value.value, str)
    at = (body0.end_lineno if has_doc else body0.lineno - 1)
    k = at
    out.insert(k - (0 if has_doc else 0), ' ' * func.body[0].col_offset + f'{state} = {CFG["state_class"]}()')
text = '\n'.join(out)
# append methods to the owner class, or the functions after the split function
t2 = ast.parse(text)
if module_level:
    holder_node = next(n for n in t2.body if isinstance(n, ast.FunctionDef) and n.name == CFG['function'])
    anchor = f'\ndef {CFG["function"]}('
    sep = ['', '']
else:
    holder_node = next(n for n in t2.body if isinstance(n, ast.ClassDef) and n.name == CFG['owner'])
    anchor = f'\nclass {CFG["owner"]}'
    sep = ['']
def insert_before_holder(text_, block):
    """Insert `block` (module-level code) before the split function or the owner class, above its decorators and
    the comment lines directly preceding them."""
    t_ = ast.parse(text_)
    if module_level:
        node_ = next(n for n in t_.body if isinstance(n, ast.FunctionDef) and n.name == CFG['function'])
    else:
        node_ = next(n for n in t_.body if isinstance(n, ast.ClassDef) and n.name == CFG['owner'])
    lines_ = text_.split('\n')
    k_ = min([node_.lineno] + [d.lineno for d in node_.decorator_list]) - 1
    while k_ > 0 and lines_[k_ - 1].lstrip().startswith('#'):
        k_ -= 1
    lines_[k_:k_] = block.rstrip('\n').split('\n') + ['', '']
    return '\n'.join(lines_)


tl = text.split('\n')
insert_at = holder_node.end_lineno
tl = tl[:insert_at] + sep + [line for m in methods for line in (m[2].split('\n') + sep)] + tl[insert_at:]
text = '\n'.join(tl)
if use_state:
    slots = sorted(crossing)
    rows, row = [], '       '
    for s_ in slots:
        piece = f' {s_!r},'
        if len(row) + len(piece) > 116:
            rows.append(row)
            row = '       '
        row += piece
    rows.append(row)
    cls_text = '\n'.join([f'class {CFG["state_class"]}:', f'    """{CFG.get("state_doc", "Names the phases share.")}"""',
                          '    __slots__ = ('] + rows + ['    )', '', ''])
    text = insert_before_holder(text, cls_text)
if any(v == 'done' for v in returns_in.values()) and 'PHASE_DONE =' not in src:
    text = text.replace(f'\nclass {CFG["state_class"] if state != "self" else CFG["owner"]}',
                        "\n# A phase that ends the whole function early (a bare return) returns this.\n"
                        "PHASE_DONE = type('PhaseDone', (), {'__repr__': lambda self: 'PHASE_DONE'})()\n\n\n"
                        f'class {CFG["state_class"] if state != "self" else CFG["owner"]}', 1)
if loop_body and not single and 'PHASE_CONTINUE' not in src:
    text = text.replace(f'\nclass {CFG["owner"]}', "\n# A phase that ends its loop iteration early returns this.\n"
                        "PHASE_CONTINUE = type('PhaseContinue', (), {'__repr__': lambda self: 'PHASE_CONTINUE'})()\n\n\n"
                        f'class {CFG["owner"]}', 1)
if any(v == 'value' for v in returns_in.values()) and CFG.get('return_define') and f'class {RET}:' not in text:
    text = insert_before_holder(text, '\n'.join([
        f'class {RET}:',
        '    """A phase returned from the split function: `value` is what the function returns."""',
        "    __slots__ = ('value',)",
        '',
        '    def __init__(self, value):',
        '        self.value = value',
        '', '']))
if any(v == 'value' for v in returns_in.values()) and CFG.get('return_import') and CFG['return_import'] not in text:
    t4 = ast.parse(text)
    last_imp = import_insert_line(t4)
    tl = text.split('\n')
    tl[last_imp:last_imp] = [CFG['return_import']]
    text = '\n'.join(tl)
while '\n\n\n\n' in text:
    text = text.replace('\n\n\n\n', '\n\n\n')
ast.parse(text)
PATH.write_text(text)
print('wrote', PATH, len(text.split('\n')), 'lines')
