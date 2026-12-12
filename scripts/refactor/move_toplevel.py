#!/usr/bin/env python3
"""Move named module-level definitions verbatim into a new module; the original module re-imports them.

    python scripts/refactor/move_toplevel.py REPO_ROOT FILE NEW_MODULE DOC NAME... [--keep NAME,...]

The original module imports the moved names back (relative import), so its importers keep working. Its imports
that only the moved code used are dropped, except names listed with --keep (re-exported to other modules).
"""
import ast
import sys
from pathlib import Path

from scopes import import_insert_line

argv = sys.argv[1:]
keep_names = set()
if '--keep' in argv:
    k = argv.index('--keep')
    keep_names = set(filter(None, argv[k + 1].split(',')))
    del argv[k:k + 2]
ROOT, FILE, NEW, DOC = Path(argv[0]), argv[1], argv[2], argv[3]
NAMES = argv[4:]
path = ROOT / FILE
src = path.read_text()
lines = src.split('\n')
tree = ast.parse(src)
defs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
missing = set(NAMES) - set(defs)
assert not missing, missing


def span(node):
    start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
    while start > 0 and lines[start - 1].lstrip().startswith('#'):
        start -= 1
    return start, node.end_lineno


parts, cut = [], []
for name in NAMES:
    a, b = span(defs[name])
    parts.append('\n'.join(lines[a:b]))
    cut.append((a, b))
body = '\n\n\n'.join(parts) + '\n'
used = {x.id for x in ast.walk(ast.parse(body)) if isinstance(x, ast.Name)}
stay = (set(defs) - set(NAMES)) | {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
assert not (used & stay), f'moved code uses definitions that stay: {used & stay}'
# imports of the original module that the moved code uses, written in the same style
head = [f'"""{DOC}"""', '']
for n in tree.body:
    if isinstance(n, (ast.Import, ast.ImportFrom)):
        kept = [a for a in n.names if (a.asname or a.name).split('.')[0] in used]
        if kept:
            names_ = ', '.join(a.name + (f' as {a.asname}' if a.asname else '') for a in kept)
            head.append(f'import {names_}' if isinstance(n, ast.Import) else f'from {"." * n.level}{n.module or ""} import {names_}')
(path.parent / f'{NEW}.py').write_text('\n'.join(head) + '\n\n\n' + body)
keep = [True] * len(lines)
for a, b in cut:
    for k in range(a, b):
        keep[k] = False
rest = '\n'.join(l for l, k in zip(lines, keep) if k)
t2 = ast.parse(rest)
last = import_insert_line(t2)
rl = rest.split('\n')
rl[last:last] = [f'from .{NEW} import {", ".join(NAMES)}']
# drop imports only the moved code used (names other modules import from here must be listed with --keep)
t3 = ast.parse('\n'.join(rl))
needed = {x.id for n in t3.body if not isinstance(n, (ast.Import, ast.ImportFrom)) for x in ast.walk(n) if isinstance(x, ast.Name)}
needed |= keep_names | set(NAMES)
for n in sorted((n for n in t3.body if isinstance(n, (ast.Import, ast.ImportFrom))), key=lambda z: -z.lineno):
    kept = [a for a in n.names if (a.asname or a.name).split('.')[0] in needed]
    if len(kept) == len(n.names):
        continue
    if not kept:
        rl[n.lineno - 1:n.end_lineno] = []
        continue
    names_ = ', '.join(a.name + (f' as {a.asname}' if a.asname else '') for a in kept)
    rl[n.lineno - 1:n.end_lineno] = [f'import {names_}' if isinstance(n, ast.Import) else
                                     f'from {"." * n.level}{n.module or ""} import {names_}']
text = '\n'.join(rl)
while '\n\n\n\n' in text:
    text = text.replace('\n\n\n\n', '\n\n\n')
ast.parse(text)
path.write_text(text)
print(NEW, len(body.split('\n')), 'lines;', path.name, len(text.split('\n')), 'lines')
