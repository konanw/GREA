#!/usr/bin/env python3
"""Report names that resolve to module globals but are bound nowhere in the module (nor builtins), and unused imports.

    python scripts/refactor/check_names.py FILE...     (exit 1 when a name is undefined)

Re-exported names and `from __future__ import annotations` show up as unused imports; judge those by hand.
"""
import ast
import builtins
import symtable
import sys

bad = False
for path in sys.argv[1:]:
    src = open(path).read()
    top = symtable.symtable(src, path, 'exec')
    module_bound = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported()}
    missing = set()

    def walk(table):
        for s in table.get_symbols():
            if s.is_referenced() and (s.is_global() or table.get_type() == 'module') and not s.is_assigned():
                name = s.get_name()
                if name not in module_bound and not hasattr(builtins, name) and name != '__file__':
                    missing.add(name)
        for child in table.get_children():
            walk(child)

    walk(top)
    tree = ast.parse(src)
    loaded = {x.id for x in ast.walk(tree) if isinstance(x, ast.Name)} | {
        x.value.id for x in ast.walk(tree) if isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name)}
    imported = set()
    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            imported |= {(a.asname or a.name).split('.')[0] for a in n.names}
    unused = imported - loaded
    if missing:
        bad = True
    print(path.rsplit('/', 1)[-1], 'undefined:', sorted(missing), 'unused imports:', sorted(unused))
sys.exit(1 if bad else 0)
