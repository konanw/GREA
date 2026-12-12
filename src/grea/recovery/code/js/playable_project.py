"""Copy the adopted Unity runtime as one unit, including serialized and native dependencies."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat

from grea.recovery.io import safe, write_json

PROJECT_ROOTS = ('Assets', 'Packages', 'ProjectSettings')


def _copy(source, target, relative):
    initial = source.stat()
    if not stat.S_ISREG(initial.st_mode):
        raise ValueError('Unsupported project input: ' + relative)
    digest = hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as reader, target.open('xb') as writer:
        for block in iter(lambda: reader.read(1024 * 1024), b''):
            digest.update(block)
            writer.write(block)
    final = source.stat()
    if (initial.st_size, initial.st_mtime_ns, initial.st_ino) != (final.st_size, final.st_mtime_ns, final.st_ino):
        raise ValueError('Input changed during export: ' + relative)
    shutil.copymode(source, target)
    return dict(path=relative, sha256=digest.hexdigest(), bytes=initial.st_size,
                executable=bool(initial.st_mode & 0o111))


def copy_project(source, project, evidence):
    source = safe(source)
    for relative in ('ProjectSettings/ProjectVersion.txt', 'ProjectSettings/EditorBuildSettings.asset',
                     'Packages/manifest.json'):
        if not (source / relative).is_file():
            raise ValueError('Missing adopted Unity input: ' + relative)
    files = []
    for folder in PROJECT_ROOTS:
        parent = source / folder
        if not parent.is_dir() or parent.is_symlink():
            raise ValueError('Invalid Unity input directory: ' + folder)
        (project / folder).mkdir(parents=True, exist_ok=True)
        for child in sorted(parent.rglob('*')):
            if child.name == '.DS_Store':
                continue
            if child.is_symlink():
                raise ValueError('External or symbolic project dependency: ' + str(child))
            if child.is_dir():
                (project / child.relative_to(source)).mkdir(exist_ok=True)
                continue
            relative = child.relative_to(source).as_posix()
            files.append(_copy(child, project / relative, relative))
    packages = json.loads((project / 'Packages/manifest.json').read_bytes())
    for name, version in packages['dependencies'].items():
        if version.startswith('file:'):
            dependency = Path(version[5:])
            copied = (project / 'Packages' / dependency).resolve()
            if dependency.is_absolute() or not copied.is_relative_to(project) or not copied.exists():
                raise ValueError('Unity package outside standalone project: ' + name)
    build_settings = (project / 'ProjectSettings/EditorBuildSettings.asset').read_text()
    scenes = re.findall(r'(?m)^\s*- enabled: 1\s*\n\s*path: (Assets/[^\r\n]+\.unity)\s*$', build_settings)
    if not scenes or not all((project / scene).resolve().is_relative_to(project) and
                             (project / scene).is_file() for scene in scenes):
        raise ValueError('No usable enabled Unity build scene in the supplied runtime')
    ledger = dict(files=files, scenes=scenes)
    path = evidence / 'runtime-project-files.json'
    write_json(path, ledger)
    return dict(runtimeInput=str(source), runtimeFiles=len(files), enabledScenes=scenes,
                runtimeSourceFiles=sum(f['path'].endswith('.cs') for f in files),
                runtimeLedgerSha256=hashlib.sha256(path.read_bytes()).hexdigest())
