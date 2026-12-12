#!/usr/bin/env python3
"""Split the if/elif chain of an instruction loop (one method of a class) into handler methods in mixin modules.

    python scripts/refactor/split_chain.py REPO_ROOT CONFIG.py

CONFIG = dict(
  file, cls, method, base_pkg, relative, groups=[(module, class, method, first branch, doc)],
  state_class, signals_module, reviewed=[names], reexport=[...])

Each group of consecutive branches becomes `def <method>(self, st)` with the same if/elif chain. A branch that
finishes returns None (the loop goes on with the statements after the chain), a loop-level `continue` becomes
`return OP_CONTINUE`, `return X` becomes `return Return(X)`, and a group whose conditions all fail returns
OP_UNHANDLED so the next group is tried; conditions keep their order.

Names: the method's locals that handlers share with it or with each other live on a per-call state object (`st.x`).
A shared name a handler only reads and the loop surely binds before the dispatch is handed over just before it
and read through an entry alias. A name one group rebinds (including by walrus) but nobody reads afterwards is also
handed over: the handler rebinds its own copy. Names whose every read in every unit follows an assignment in the
same unit stay plain locals.

Not checked by this tool (verify by hand or by a before/after trace): a nested function defined in a branch and kept
for later, after the loop has reassigned what it reads. Branch-local helpers passed as callbacks that run at once
(as in the existing users) are fine. The method must be a `while` or `for` loop whose body holds the chain directly.
"""
import ast
import runpy
import sys
import textwrap
from pathlib import Path

from definite import DA
from scopes import build, char_col, import_insert_line, resolve, wrap_edits

ROOT = Path(sys.argv[1])
CFG = runpy.run_path(sys.argv[2])['CONFIG']
PATH = ROOT / CFG['file']
PKG = PATH.parent
BASE = CFG['base_pkg']
GROUPS = CFG['groups']
src = PATH.read_text()
lines = src.split('\n')
tree = ast.parse(src)
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == CFG['cls'])
meth = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == CFG['method'])
loop = next(s for s in meth.body if isinstance(s, (ast.While, ast.For)))
chain = max((s for s in loop.body if isinstance(s, ast.If)), key=lambda s: s.end_lineno - s.lineno)

branches = []  # (test or None, body, header line)
node = chain
while True:
    branches.append((node.test, node.body, node.lineno))
    nxt = node.orelse
    if len(nxt) == 1 and isinstance(nxt[0], ast.If) and lines[nxt[0].lineno - 1].lstrip().startswith('elif'):
        node = nxt[0]
        continue
    if nxt:
        else_line = next(i for i in range(nxt[0].lineno, node.body[-1].end_lineno, -1) if lines[i - 1].strip().startswith('else'))
        branches.append((None, nxt, else_line))
    break
starts = [b[2] for b in branches] + [chain.end_lineno + 1]
group_of_branch = []
for gi, g in enumerate(GROUPS):
    end = GROUPS[gi + 1][3] if gi + 1 < len(GROUPS) else len(branches)
    group_of_branch += [gi] * (end - g[3])
assert len(group_of_branch) == len(branches), (len(group_of_branch), len(branches))


def region_of(line):
    if not (chain.lineno <= line <= chain.end_lineno):
        return 'seq'
    for i in range(len(branches)):
        if starts[i] <= line < starts[i + 1]:
            return group_of_branch[i]
    raise AssertionError(line)


root, scopes, owner, names = build(meth)
uses = {}
for n in names:
    if n.id not in ('self',) and resolve(owner[id(n)], n.id) is root:
        uses.setdefault(n.id, []).append(n)
params = [a.arg for a in meth.args.args[1:]]
for p in params:
    uses.setdefault(p, [])
for name in ('st', 'flow'):
    assert name not in uses, f'{name} already used in the method'
regions = {k: {region_of(n.lineno) for n in v} for k, v in uses.items()}
stored_in = {k: {region_of(n.lineno) for n in v if isinstance(n.ctx, (ast.Store, ast.Del))} for k, v in uses.items()}
walrus_targets = {}
for x in ast.walk(meth):
    if isinstance(x, ast.NamedExpr):
        walrus_targets.setdefault(x.target.id, []).append(x)
        stored_in.setdefault(x.target.id, set()).add(region_of(x.lineno))
import_bound = {}
for imp in [x for x in ast.walk(meth) if isinstance(x, (ast.Import, ast.ImportFrom))]:
    for a in imp.names:
        nm = (a.asname or a.name).split('.')[0]
        import_bound.setdefault(nm, []).append(imp)
        regions.setdefault(nm, set()).add(region_of(imp.lineno))
        stored_in.setdefault(nm, set()).add(region_of(imp.lineno))
assert not [x for x in ast.walk(meth) if isinstance(x, (ast.Global, ast.Nonlocal))], 'global/nonlocal in the method'

tracked = (set(uses) | set(import_bound)) - set()
flagged, where = set(), {}
for bi, (test, body, _) in enumerate(branches):
    da = DA(tracked)
    da.line = branches[bi][2]
    if test is not None:
        da.block(body, da.cond_true(test, set()))
    else:
        da.block(body, set())
    flagged |= da.flagged
    for k, v in da.where.items():
        where.setdefault(k, set()).update(v)
seq_da = DA(tracked)
seq_units = [s for s in meth.body if s is not loop] + [s for s in loop.body if s is not chain]
for s in seq_units:
    seq_da.stmt(s, set())
seq_da.expr(loop.test if isinstance(loop, ast.While) else loop.iter, set())
flagged |= seq_da.flagged
reviewed = set(CFG.get('reviewed', ()))
assert reviewed <= flagged, sorted(reviewed - flagged)
flagged -= reviewed

bound_at_dispatch = set(params)


def assigned_names(stmt):
    out = set()
    if isinstance(stmt, ast.Assign):
        for t in stmt.targets:
            out |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
    elif isinstance(stmt, (ast.AugAssign, ast.AnnAssign)) and isinstance(stmt.target, ast.Name):
        out.add(stmt.target.id)
    return out


for s in meth.body:
    if s is loop:
        break
    bound_at_dispatch |= assigned_names(s)
if isinstance(loop, ast.For):
    bound_at_dispatch |= {x.id for x in ast.walk(loop.target) if isinstance(x, ast.Name)}
for s in loop.body:
    if s is chain:
        break
    bound_at_dispatch |= assigned_names(s)

st_names, alias = set(), {gi: set() for gi in range(len(GROUPS))}
for name, r in regions.items():
    groups = {x for x in r if x != 'seq'}
    if not groups or name not in flagged:
        continue
    stored_groups = groups & stored_in.get(name, set())
    if name in import_bound:
        raise SystemExit(f'import-bound {name} is shared')
    # handed over and privately rebound: one group, read by nobody after it (other groups never use it; the
    # loop's own reads are satisfied by its own assignments)
    private = (len(groups) == 1 and name in bound_at_dispatch and name not in seq_da.flagged)
    if 'seq' in r and (not stored_groups or private) and name in bound_at_dispatch:
        for g in groups:
            alias[g].add(name)
        continue
    if name in walrus_targets:
        raise SystemExit(f'walrus target {name} would be shared through the state: {sorted(r, key=str)}; '
                         f'unassigned reads at {sorted(set(where.get(name, ())) | set(seq_da.where.get(name, ())))}')
    st_names.add(name)
print('shared through st:', len(st_names), sorted(st_names))
print('handed over:', {GROUPS[g][2]: sorted(a) for g, a in alias.items()})
for name in sorted(st_names):
    print('  shared', name, 'reads', sorted(set(where.get(name, ())) | set(seq_da.where.get(name, ())))[:8])


edits = []
for name in st_names:
    for n in uses.get(name, []):
        i = n.lineno - 1
        edits.append((i, char_col(lines[i], n.col_offset), char_col(lines[i], n.end_col_offset), 'st.' + name))


def loop_level(stmts, kinds):
    found = []

    def visit(n, inner):
        if isinstance(n, (ast.FunctionDef, ast.Lambda, ast.AsyncFunctionDef, ast.ClassDef)):
            return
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


for test, body, _ in branches:
    for x in loop_level(body, (ast.Break,)):
        raise SystemExit(f'loop-level break at line {x.lineno}')
    for c in loop_level(body, (ast.Continue,)):
        i = c.lineno - 1
        edits.append((i, char_col(lines[i], c.col_offset), char_col(lines[i], c.end_col_offset), 'return OP_CONTINUE'))
    for r in loop_level(body, (ast.Return,)):
        i, j = r.lineno - 1, r.end_lineno - 1
        if r.value is None:
            edits.append((i, char_col(lines[i], r.col_offset), char_col(lines[i], r.end_col_offset), 'return Return(None)'))
        else:
            edits.extend(wrap_edits(lines, r.value, 'Return'))   # `return X` -> `return Return(X)`
new = list(lines)
for i, s, e, text in sorted(edits, key=lambda x: (x[0], x[1], x[2]), reverse=True):
    new[i] = new[i][:s] + text + new[i][e:]

indent = chain.col_offset
dedent = indent - 8


def undent(t):
    if not t.strip():
        return ''
    assert t[:dedent].strip() == '', t
    return t[dedent:]


imports = {}
for n in tree.body:
    if isinstance(n, ast.Import):
        for a in n.names:
            imports[a.asname or a.name] = ('import', a.name, a.asname)
    elif isinstance(n, ast.ImportFrom):
        mod = n.module if not n.level else BASE + '.' + n.module
        for a in n.names:
            imports[a.asname or a.name] = (mod, a.name, a.asname)
module_level = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
SIG = CFG['signals_module']
rel = lambda m: ('.' + m[len(BASE) + 1:]) if CFG.get('relative') and m.startswith(BASE + '.') else m


def header(doc, used, extra):
    plain, froms = [], {}
    for name in sorted(used & set(imports)):
        kind, orig, asname = imports[name]
        if kind == 'import':
            plain.append(f'import {orig}' + (f' as {asname}' if asname else ''))
        else:
            froms.setdefault(kind, []).append(orig + (f' as {asname}' if asname else ''))
    for mod, ns in extra.items():
        if ns:
            froms.setdefault(mod, []).extend(ns)
    std = sorted(plain) + [f'from {m} import {", ".join(sorted(set(froms[m])))}' for m in sorted(froms) if not m.startswith('grea.')]
    own = [f'from {rel(m)} import {", ".join(sorted(set(froms[m])))}' for m in sorted(froms) if m.startswith('grea.')]
    out = [f'"""{doc}"""', '']
    out += std
    if std and own:
        out.append('')
    out += own
    return '\n'.join(out) + '\n'


text_starts = list(starts)
for i in range(1, len(branches)):
    while new[text_starts[i] - 2].startswith(' ' * indent + '#'):
        text_starts[i] -= 1

for gi, (module, klass, method, first, doc) in enumerate(GROUPS):
    last = (GROUPS[gi + 1][3] if gi + 1 < len(GROUPS) else len(branches)) - 1
    lo, hi = text_starts[first] - 1, text_starts[last + 1] - 1
    body = [undent(l) for l in new[lo:hi]]
    while body and not body[-1].strip():
        body.pop()
    if body[0].lstrip().startswith('elif'):
        body[0] = body[0].replace('elif', 'if', 1)
    if branches[last][0] is not None:
        body += ['        else:', '            return OP_UNHANDLED']
    al = sorted(alias[gi])
    entry = ['        ' + ', '.join(al) + ' = ' + ', '.join('st.' + n for n in al)] if al else []
    head = [f'    def {method}(self, st):',
            '        """Handle the instruction at `st.pc` when a branch here applies; OP_UNHANDLED otherwise."""']
    text_src = '\n'.join(head + entry + body)
    used = {x.id for x in ast.walk(ast.parse('class X:\n' + text_src)) if isinstance(x, ast.Name)}
    if used & module_level - {CFG['cls']}:
        raise SystemExit(f'{module} needs module-level definitions: {used & module_level}')
    extra = {f'{BASE}.{SIG}': sorted({'OP_CONTINUE', 'OP_UNHANDLED', 'Return'} & used)}
    text = header(textwrap.fill(doc, 116) + f'\n\nMixin of ``{PATH.stem}.{CFG["cls"]}``; ``{CFG["method"]}`` calls the handler '
                  'with its loop state.\n', used, extra)
    (PKG / f'{module}.py').write_text(text + f'\n\nclass {klass}:\n' + text_src + '\n')
    print(module, len((text + text_src).split('\n')), 'lines')

# the method: state at entry, hand-over and dispatch instead of the chain
pad = ' ' * indent
handed = sorted(set().union(*alias.values()))
dispatch = [pad + ', '.join('st.' + n for n in handed) + ' = ' + ', '.join(handed)] if handed else []
dispatch += [pad + f'flow = self.{GROUPS[0][2]}(st)']
dispatch += [pad + f'if flow is OP_UNHANDLED: flow = self.{g[2]}(st)' for g in GROUPS[1:]]
dispatch += [pad + 'if flow is OP_CONTINUE: continue', pad + 'if isinstance(flow, Return): return flow.value']
first_stmt = meth.body[0]
has_doc = isinstance(first_stmt, ast.Expr) and isinstance(getattr(first_stmt, 'value', None), ast.Constant)
at = first_stmt.end_lineno if has_doc else first_stmt.lineno - 1
shared_params = [p for p in params if p in st_names]
init = ' ' * first_stmt.col_offset + f'st = {CFG["state_class"]}()'
if shared_params:
    init += '; ' + ', '.join('st.' + p for p in shared_params) + ' = ' + ', '.join(shared_params)
out = new[:at] + [init] + new[at:chain.lineno - 1] + dispatch + new[chain.end_lineno:]
text = '\n'.join(out)
slots = sorted(st_names | set(handed))
rows_, row = [], '       '
for s_ in slots:
    piece = f' {s_!r},'
    if len(row) + len(piece) > 116:
        rows_.append(row)
        row = '       '
    row += piece
rows_.append(row)
state_cls = [f'class {CFG["state_class"]}:',
             f'    """Loop state of one `{CFG["cls"]}.{CFG["method"]}` call that its handlers share (former locals)."""',
             '    __slots__ = ('] + rows_ + ['    )', '', '']
# the state class goes right above the class, its decorators and the comments directly preceding them
cls_node = next(n for n in ast.parse(text).body if isinstance(n, ast.ClassDef) and n.name == CFG['cls'])
tl_ = text.split('\n')
at_ = min([cls_node.lineno] + [d.lineno for d in cls_node.decorator_list]) - 1
while at_ > 0 and tl_[at_ - 1].lstrip().startswith('#'):
    at_ -= 1
tl_[at_:at_] = state_cls
text = '\n'.join(tl_)
bases = [g[1] for g in GROUPS]
if f'class {CFG["cls"]}(' in text:
    text = text.replace(f'class {CFG["cls"]}(', f'class {CFG["cls"]}(' + ', '.join(bases) + ', ', 1)
else:
    text = text.replace(f'class {CFG["cls"]}:', f'class {CFG["cls"]}(' + ', '.join(bases) + '):', 1)
# imports: drop names the method's file no longer uses (in place), add the handlers and signals
t2 = ast.parse(text)
imp_nodes = [n for n in t2.body if isinstance(n, (ast.Import, ast.ImportFrom))]
rest = [n for n in t2.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
needed = {x.id for n in rest for x in ast.walk(n) if isinstance(x, ast.Name)} | set(CFG.get('reexport', ()))
tl = text.split('\n')
for n in sorted(imp_nodes, key=lambda z: -z.lineno):
    kept = [a_ for a_ in n.names if (a_.asname or a_.name).split('.')[0] in needed]
    if len(kept) == len(n.names):
        continue
    if not kept:
        tl[n.lineno - 1:n.end_lineno] = []
        continue
    names_ = ', '.join(a_.name + (f' as {a_.asname}' if a_.asname else '') for a_ in kept)
    tl[n.lineno - 1:n.end_lineno] = [f'import {names_}' if isinstance(n, ast.Import) else
                                     f'from {"." * n.level}{n.module or ""} import {names_}']
t3 = ast.parse('\n'.join(tl))
last_imp = import_insert_line(t3)
tl[last_imp:last_imp] = [f'from {rel(BASE + "." + g[0])} import {g[1]}' for g in GROUPS] + \
    [f'from {rel(BASE + "." + SIG)} import OP_CONTINUE, OP_UNHANDLED, Return']
text = '\n'.join(tl)
while '\n\n\n\n' in text:
    text = text.replace('\n\n\n\n', '\n\n\n')
ast.parse(text)
PATH.write_text(text)
print(PATH.name, len(text.split('\n')), 'lines')
sig = PKG / f'{SIG}.py'
if not sig.exists():
    sig.write_text('"""Results of instruction handlers besides None (the instruction was handled; go on after it)."""\n\n\n'
                   "OP_UNHANDLED = type('OpUnhandled', (), {'__repr__': lambda self: 'OP_UNHANDLED'})()  # no branch applied\n"
                   "OP_CONTINUE = type('OpContinue', (), {'__repr__': lambda self: 'OP_CONTINUE'})()  # go to the next loop step\n\n\n"
                   'class Return:\n'
                   '    """The handler returned from the method: `value` is what the method returns."""\n'
                   "    __slots__ = ('value',)\n\n"
                   '    def __init__(self, value):\n'
                   '        self.value = value\n')
