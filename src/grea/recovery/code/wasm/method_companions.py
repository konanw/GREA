"""Validate pinned runtime support and explicitly reviewed source revisions."""
import re
from pathlib import Path

from grea.recovery.code.wasm.unity_method_overlay import digest, pinned


BUILTIN_SOURCES = {
    'wasm-float32': Path(__file__).parents[2] / 'targets/unity_source/GreaWasmFloat32.cs',
    'main-thread-queue': Path(__file__).parents[2] / 'targets/unity_source/GreaMainThreadQueue.cs',
}


def validate(project, base, rows, reserved=()):
    if len(rows) > 128:
        raise ValueError('At most 128 runtime support files')
    files = {}
    guids = set()
    for row in rows:
        relative = Path(row['asset'])
        target = project / relative
        if (relative.is_absolute() or '..' in relative.parts or not relative.as_posix().startswith('Assets/')
                or '\\' in row['asset'] or target.suffix not in ('.cs', '.txt')
                or any(p.is_symlink() for p in (target, *target.parents))
                or target in reserved or target in files):
            raise ValueError('Invalid runtime support target')
        if row['role'] not in ('reviewed-runtime-support', 'license'):
            raise ValueError('Explicit runtime support or license role required')
        before = row.get('before')
        if 'before' in row and (row['role'] != 'reviewed-runtime-support'
                or not isinstance(before, str) or not re.fullmatch('[a-f0-9]{64}', before)):
            raise ValueError('Only runtime source revisions accept a pinned before hash')
        if target.suffix != ('.txt' if row['role'] == 'license' else '.cs'):
            raise ValueError('Runtime support must be C# and license text must be .txt')
        guid = row['guid']
        if not re.fullmatch('[a-f0-9]{32}', guid) or guid in guids:
            raise ValueError('Duplicate or invalid runtime support GUID')
        guids.add(guid)
        if 'builtin' in row:
            key = row['builtin']
            if (not isinstance(key, str) or key not in BUILTIN_SOURCES
                    or 'translation' in row or row['role'] != 'reviewed-runtime-support'
                    or not relative.as_posix().startswith('Assets/Game/Scripts/')
                    or target.name != BUILTIN_SOURCES[key].name):
                raise ValueError('Invalid built-in runtime support selection')
            # Pin the installed tool implementation as well: upgrading the tool
            # must not silently change a previously reviewed recovery manifest.
            data = pinned(BUILTIN_SOURCES[key], row['after'])
        else:
            data = pinned(base / row['translation'], row['after'])
        meta = pinned(base / row['metaTranslation'], row['metaSha256'])
        if not re.search(rb'^guid: ' + guid.encode() + rb'\r?$', meta, re.M):
            raise ValueError('Runtime support metadata GUID differs')
        if before is not None and (not target.is_file() or not Path(str(target)+'.meta').is_file()):
            raise ValueError('Revised runtime source or metadata is absent')
        for path, content in ((target, data), (Path(str(target) + '.meta'), meta)):
            accepted = {digest(content)}
            if path == target and before is not None:
                accepted.add(before)
            if path.is_symlink() or path.exists() and (not path.is_file() or digest(path.read_bytes()) not in accepted):
                raise ValueError('Runtime support destination is occupied or locally modified: ' + str(path))
            files[path] = content
    # Do not create a second owner of an existing Unity GUID.
    if guids:
        allowed = {Path(str(project / row['asset']) + '.meta'): row['guid'] for row in rows}
        for path in (project / 'Assets').rglob('*.meta'):
            if path.is_symlink():
                raise ValueError('Symbolic metadata in target project')
            match = re.search(rb'^guid: ([a-f0-9]{32})\r?$', path.read_bytes(), re.M)
            if match and match[1].decode() in guids and allowed.get(path) != match[1].decode():
                raise ValueError('Runtime support GUID already belongs to another asset')
    return files
