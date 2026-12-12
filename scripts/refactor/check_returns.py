#!/usr/bin/env python3
"""In split phase functions, find `return` statements (outside nested defs/lambdas) that do not use the phase signal.

    python scripts/refactor/check_returns.py FILE SIGNAL PHASE[=raw]...   (exit 1 when a return bypasses SIGNAL)
A phase whose own last statement is the function's final return may return raw values: pass it as name=raw.
A signal call must wrap exactly one value (`SIGNAL((a, b))`, not `SIGNAL(a, b)`).
"""
import ast
import sys

path, signal, phases = sys.argv[1], sys.argv[2], sys.argv[3:]
src = open(path).read()
lines = src.split('\n')
t = ast.parse(src)
funcs = {}
for n in ast.walk(t):
    if isinstance(n, ast.FunctionDef):
        funcs.setdefault(n.name, n)
bad = 0
for spec in phases:
    name, _, mode = spec.partition('=')
    f = funcs[name]

    def visit(n):
        global bad
        if isinstance(n, (ast.FunctionDef, ast.Lambda, ast.AsyncFunctionDef)) and n is not f:
            return
        if isinstance(n, ast.Return):
            text = ast.unparse(n.value) if n.value is not None else ''
            wrapped = isinstance(n.value, ast.Call) and text.startswith(signal + '(')
            ok = text == signal or wrapped or mode == 'raw'
            if not ok:
                bad += 1
                print(f'{name}: line {n.lineno}: return {text[:90]}')
            elif wrapped and mode != 'raw' and (len(n.value.args) != 1 or n.value.keywords):
                bad += 1   # the signal wraps exactly one value; `SIGNAL(a, b)` comes from an unparenthesized tuple
                print(f'{name}: line {n.lineno}: {signal} must wrap one value: return {text[:90]}')
        for c in ast.iter_child_nodes(n):
            visit(c)
    for s in f.body:
        visit(s)
print('unsignalled returns:', bad)
sys.exit(1 if bad else 0)
