#!/usr/bin/env python3
"""Move named methods of one class (and named module-level definitions) into mixin modules; verbatim text.

    python scripts/refactor/move_methods.py REPO_ROOT CONFIG.py

CONFIG = dict(file, cls, base_pkg, relative, reexport, keep_imports, modules=[(module, class, doc, [method names],
[module-level names])]). Imports of each new module are the original module's imports that its
text uses, plus module-level definitions it uses from other new modules (or the original module, refused).
"""
import ast
import runpy
import sys
from pathlib import Path

from scopes import import_insert_line

ROOT = Path(sys.argv[1])
CFG = runpy.run_path(sys.argv[2])['CONFIG']
PATH = ROOT / CFG['file']
PKG = PATH.parent
BASE = CFG['base_pkg']
src = PATH.read_text()
lines = src.split('\n')
tree = ast.parse(src)
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == CFG['cls'])
methods = {m.name: m for m in cls.body if isinstance(m, ast.FunctionDef)}
toplevel = {}
for n in tree.body:
    if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
        toplevel[n.name] = n
    elif isinstance(n, ast.Assign):
        for t in n.targets:
            for x in ast.walk(t):
                if isinstance(x, ast.Name):
                    toplevel[x.id] = n
imports = {}
for n in tree.body:
    if isinstance(n, ast.Import):
        for a in n.names:
            imports[a.asname or a.name] = ('import', a.name, a.asname)
    elif isinstance(n, ast.ImportFrom):
        mod = n.module if not n.level else BASE + '.' + n.module
        for a in n.names:
            imports[a.asname or a.name] = (mod, a.name, a.asname)


def span(node):
    """0-based [start, end) lines including decorators and directly preceding comment lines."""
    start = min([node.lineno] + [d.lineno for d in getattr(node, 'decorator_list', [])]) - 1
    while start > 0 and lines[start - 1].lstrip().startswith('#'):
        start -= 1
    return start, node.end_lineno


def header(doc, used, extra):
    plain, froms = [], {}
    for name in sorted(used & set(imports)):
        kind, orig, asname = imports[name]
        if kind == 'import':
            plain.append(f'import {orig}' + (f' as {asname}' if asname else ''))
        else:
            froms.setdefault(kind, []).append(orig + (f' as {asname}' if asname else ''))
    for mod, ns in extra.items():
        froms.setdefault(mod, []).extend(ns)
    std = sorted(plain) + [f'from {m} import {", ".join(sorted(set(froms[m])))}' for m in sorted(froms) if not m.startswith('grea.')]
    rel = lambda m: ('.' + m[len(BASE) + 1:]) if CFG.get('relative') and m.startswith(BASE + '.') else m
    own = [f'from {rel(m)} import {", ".join(sorted(set(froms[m])))}' for m in sorted(froms) if m.startswith('grea.')]
    out = [f'"""{doc}"""', '']
    out += std
    if std and own:
        out.append('')
    out += own
    return '\n'.join(out) + '\n'


cut = []
placed = {}
for module, klass, doc, mnames, tnames in CFG['modules']:
    for t in tnames:
        placed[t] = module
for module, klass, doc, mnames, tnames in CFG['modules']:
    parts_top = []
    for t in tnames:
        a, b = span(toplevel[t])
        parts_top.append('\n'.join(lines[a:b]))
        cut.append((a, b))
    parts_m = []
    for mname in mnames:
        a, b = span(methods[mname])
        parts_m.append('\n'.join(lines[a:b]))
        cut.append((a, b))
    body = '\n\n\n'.join(parts_top) + ('\n\n\n' if parts_top else '') + f'class {klass}:\n' + '\n\n'.join(parts_m) + '\n'
    used = {x.id for x in ast.walk(ast.parse(body)) if isinstance(x, ast.Name)}
    own_defs = set(tnames) | {klass}
    needs_top = (used & set(toplevel)) - own_defs
    extra = {}
    for name in sorted(needs_top):
        if name in placed:
            extra.setdefault(f'{BASE}.{placed[name]}', []).append(name)
        else:
            raise SystemExit(f'{module} uses {name}, defined in {PATH.name}: move it or pass it')
    text = header(f'{doc}\n\nMixin of ``{PATH.stem}.{CFG["cls"]}``; its methods share the state of one call.\n', used - own_defs, extra)
    (PKG / f'{module}.py').write_text(text + '\n\n' + body)
    print(module, len((text + body).split('\n')), 'lines')

keep = [True] * len(lines)
for a, b in cut:
    for k in range(a, b):
        keep[k] = False
rest = '\n'.join(line for line, k in zip(lines, keep) if k)
bases_add = [klass for _, klass, *_ in CFG['modules']]
if f'class {CFG["cls"]}(' in rest:
    rest = rest.replace(f'class {CFG["cls"]}(', f'class {CFG["cls"]}(' + ', '.join(bases_add) + ', ', 1)
else:
    rest = rest.replace(f'class {CFG["cls"]}:', f'class {CFG["cls"]}(' + ', '.join(bases_add) + '):', 1)
# imports of the original module: edited in place, dropping only names its remaining code no longer uses
t2 = ast.parse(rest)
imp_nodes = [n for n in t2.body if isinstance(n, (ast.Import, ast.ImportFrom))]
remaining = [n for n in t2.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
needed = {x.id for n in remaining for x in ast.walk(n) if isinstance(x, ast.Name)}
needed |= set(CFG.get('keep_imports', ()))
rl = rest.split('\n')
for n in sorted(imp_nodes, key=lambda z: -z.lineno):
    kept = [a_ for a_ in n.names if (a_.asname or a_.name).split('.')[0] in needed]
    if len(kept) == len(n.names):
        continue
    if not kept:
        rl[n.lineno - 1:n.end_lineno] = []
        continue
    names_ = ', '.join(a_.name + (f' as {a_.asname}' if a_.asname else '') for a_ in kept)
    stmt = (f'import {names_}' if isinstance(n, ast.Import) else f'from {"." * n.level}{n.module or ""} import {names_}')
    rl[n.lineno - 1:n.end_lineno] = [stmt]
t3 = ast.parse('\n'.join(rl))
last = import_insert_line(t3)
added = []
for module, klass, *_ in CFG['modules']:
    # the mixin, and moved definitions other modules still import from the original module
    names_ = [klass] + [x for x in CFG.get('reexport', ()) if placed.get(x) == module]
    added.append(f'from {"." + module if CFG.get("relative") else BASE + "." + module} import {", ".join(names_)}')
rl[last:last] = added
text = '\n'.join(rl)
while '\n\n\n\n' in text:
    text = text.replace('\n\n\n\n', '\n\n\n')
ast.parse(text)
PATH.write_text(text)
print(PATH.name, len(text.split('\n')), 'lines')
