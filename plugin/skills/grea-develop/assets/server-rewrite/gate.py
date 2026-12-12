"""Gate of one Go server rewrite workspace: format, build, vet and test, offline.

Run from the workspace root: python3 GreaRewrite/gate.py
Prints "Build succeeded." and exits 0 only when every step passes. The module cache is read only, the
build cache lives in GreaRewrite/.gocache, and nothing reaches the network.
"""
import os
import subprocess
import sys
from pathlib import Path

root = Path.cwd()
env = dict(os.environ, GOFLAGS='-mod=readonly', GOPROXY='off', GOSUMDB='off', GOTOOLCHAIN='local', GOWORK='off',
           GOCACHE=str(root / 'GreaRewrite' / '.gocache'), CGO_ENABLED=os.environ.get('CGO_ENABLED', '0'))


def step(name, args, timeout):
    print(f'== {name}: {" ".join(args)}', flush=True)
    try:
        r = subprocess.run(args, cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f'FAIL {name}: timeout after {timeout}s')
        return False
    out = (r.stdout + r.stderr).strip()
    if out:
        print(out[-12000:])
    if r.returncode != 0:
        print(f'FAIL {name}: exit {r.returncode}')
        return False
    return True


def unformatted():
    r = subprocess.run(['gofmt', '-l', '.'], cwd=root, env=env, capture_output=True, text=True)
    files = [f for f in r.stdout.split() if not f.startswith(('third_party/', 'GreaRewrite/')) and not f.endswith('.pb.go')]
    if files:
        print('FAIL gofmt: ' + ', '.join(files[:20]))
    return not files


ok = unformatted()
ok = step('build', ['go', 'build', './...'], 900) and ok
ok = ok and step('vet', ['go', 'vet', './...'], 900)
ok = ok and step('test', ['go', 'test', './...'], 2400)
print('Build succeeded.' if ok else 'Gate failed.')
sys.exit(0 if ok else 1)
