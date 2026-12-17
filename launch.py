#!/usr/bin/env python3
"""Bootstrap GREA from an installed plugin or source checkout."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
# Options of the plugin's locked environment. Cocos packages ship ASTC textures, so the decoder is part of it. UnityPy
# stays a managed tool with an environment of its own.
SYNC = ('--frozen','--no-dev','--no-install-project','--extra','astc','--python','3.12')


def cache_source(cache, revision, checkout=None):
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Invalid plugin source revision')
    destination = cache / 'sources' / revision
    if destination.is_dir():
        return destination
    if checkout is None and os.environ.get('GREA_OFFLINE') == '1':
        raise ValueError('Set GREA_RUNTIME_SOURCE to a local checkout to prepare the offline runtime')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        origin = str(checkout) if checkout is not None else 'https://github.com/konanw/GREA.git'
        staging = Path(tmp) / 'source'
        staging.mkdir()
        def git(*args):
            subprocess.run(['git', '-C', staging, *args], check=True, stdout=sys.stderr, stdin=subprocess.DEVNULL)
        git('init', '-q')
        git('config', 'core.autocrlf', 'false')
        try:
            git('fetch', '--quiet', '--depth=1', origin, revision)
        except subprocess.CalledProcessError as exc:
            raise ValueError('Cannot read the pinned GREA commit. Run launch.py install in a checkout '
                             f'or set GREA_RUNTIME_SOURCE to a repository containing {revision}') from exc
        git('checkout', '--quiet', '--detach', 'FETCH_HEAD')
        if subprocess.check_output(['git', '-C', staging, 'rev-parse', 'HEAD'], text=True).strip() != revision:
            raise ValueError('Downloaded source revision differs from the plugin')
        try:
            staging.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
    return destination


def source_root(manifest, cache):
    if not manifest:
        if sys.argv[1:2] == ['install'] and (ROOT/'.git').exists():
            revision = subprocess.check_output(['git', '-C', ROOT, 'rev-parse', 'HEAD'], text=True).strip()
            cache_source(cache, revision, ROOT)
        return ROOT
    runtime = manifest.get('runtime', 'pinned-git')
    if runtime == 'bundled':
        return ROOT
    if runtime != 'pinned-git':
        raise ValueError('Unknown plugin runtime')
    override = os.environ.get('GREA_RUNTIME_SOURCE')
    checkout = Path(override).expanduser().resolve() if override else None
    if manifest['source_kind'] == 'worktree-preview':
        if checkout is None:
            raise ValueError('An unpublished preview needs GREA_RUNTIME_SOURCE pointing to its source checkout')
        return checkout
    # Copy exact Git objects, never uncommitted files. The client can then run without the checkout or Git credentials.
    return cache_source(cache, manifest['source_revision'], checkout)


def main():
    file = ROOT/'plugin-manifest.json'
    manifest = json.loads(file.read_text(encoding='utf-8')) if file.is_file() else None
    cache = Path(os.environ.get('GREA_TOOLS_HOME') or Path.home()/'.grea').expanduser().resolve()
    source = source_root(manifest,cache)
    if not (source/'src/grea/features/system/commands.py').is_file():
        raise ValueError('GREA runtime source is incomplete; check the ZIP checksum and extract the entire package')
    lock = (ROOT/'uv.lock').read_bytes()
    if source != ROOT and (source/'uv.lock').read_bytes() != lock:
        raise ValueError('Plugin and runtime dependency locks differ')
    python_rel = 'Scripts/python.exe' if os.name=='nt' else 'bin/python'
    local = source/'.venv'/python_rel
    env = dict(os.environ, GREA_HOME=str(ROOT), GREA_RUNTIME_ROOT=str(source),
               PYTHONPATH=str(source/'src'), PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',PYTHONNOUSERSITE='1')
    env.pop('PYTHONHOME',None)
    if not manifest and local.is_file() and sys.argv[1:2]!=['install']:
        python = local
    else:
        key = hashlib.sha256(lock+repr(SYNC).encode()).hexdigest()[:24]
        venv = cache/'environments'/key
        python = venv/python_rel
        if not python.is_file() or not (venv/'.grea-ready').is_file():
            uv = shutil.which('uv')
            if not uv:
                raise ValueError('Install uv on PATH to provision the locked Python environment')
            env.update(UV_PROJECT_ENVIRONMENT=str(venv))
            if env.get('GREA_OFFLINE')=='1':
                env['UV_OFFLINE']='1'
            subprocess.run([uv,'sync','--project',str(source),*SYNC],env=env,check=True,stdout=sys.stderr)
            (venv/'.grea-ready').touch()
    args = [str(python),'-B','-m','grea.cli',*sys.argv[1:]]
    if os.name=='nt':
        return subprocess.call(args,env=env)
    os.execve(str(python),args,env)


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        print(f'GREA startup failed: {exc}',file=sys.stderr)
        raise SystemExit(2)
