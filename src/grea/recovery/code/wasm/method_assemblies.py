"""Pin source assembly identity when reviewed methods introduce a new module."""
import bisect
import json
from pathlib import Path
import re

from grea.recovery.code.wasm.unity_method_overlay import digest, pinned


def validate(project, base, rows, scripts, dump):
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError('Expected at most 32 assembly definitions')
    if not rows:
        return {}, {}
    images = [(int(start), name.removesuffix('.dll')) for name, start in
              re.findall(r'^// Image \d+: (.+) - (\d+)$', dump, re.M)]
    if not images or images[0][0] != 0 or images != sorted(images):
        raise ValueError('Invalid source assembly boundaries')
    starts = [start for start, _ in images]
    if len(starts) != len(set(starts)):
        raise ValueError('Duplicate source assembly boundary')
    changes, metadata, names = {}, {}, {}
    for row in rows:
        rel = Path(row['asset'])
        target = project / rel
        if (rel.is_absolute() or '..' in rel.parts or '\\' in row['asset']
                or not rel.as_posix().startswith('Assets/Game/Scripts/')
                or target.suffix != '.asmdef' or target in changes
                or any(p.is_symlink() for p in (target, *target.parents))):
            raise ValueError('Invalid assembly definition target')
        data = pinned(base / row['translation'], row['after'])
        if len(data) > 64 * 1024:
            raise ValueError('Assembly definition exceeds budget')
        value = json.loads(data)
        source = row['sourceAssembly']
        if not isinstance(source, str) or source not in {name for _, name in images}:
            raise ValueError('Unknown source assembly')
        alias = 'Main' if source == 'Assembly-CSharp' else source
        name = value.get('name')
        if (not isinstance(name, str)
                or not re.fullmatch(r'Recovered\.[a-f0-9]{12}\.' + re.escape(alias), name)
                or target.parent.name != name or name in names):
            raise ValueError('Assembly name does not preserve source identity')
        # Keep this contract deliberately smaller than Unity's full asmdef schema.
        # Native compilation still verifies reference availability and cycles.
        if (set(value) - {'name', 'references', 'autoReferenced', 'rootNamespace'}
                or type(value.get('autoReferenced', True)) is not bool
                or not isinstance(value.get('rootNamespace', ''), str)):
            raise ValueError('Unsupported assembly compilation settings')
        refs = value.get('references', [])
        if (not isinstance(refs, list) or len(refs) > 64
                or any(not isinstance(r, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]+', r) for r in refs)
                or len(refs) != len(set(refs)) or name in refs):
            raise ValueError('Invalid assembly references')
        owners = [s for s in scripts if (project / s['asset']).is_relative_to(target.parent)]
        if not owners:
            raise ValueError('Assembly definition has no reviewed source scripts')
        for script in owners:
            indices = {script['typeIndex']} | {m.get('typeIndex', script['typeIndex']) for m in script['methods']}
            if any(type(i) is not int or i < 0 or images[bisect.bisect_right(starts, i)-1][1] != source for i in indices):
                raise ValueError('Reviewed type belongs to a different source assembly')
        meta = pinned(base / row['metaTranslation'], row['metaSha256'])
        guid = row['guid']
        if not re.fullmatch('[a-f0-9]{32}', guid) or not re.search(rb'^guid: ' + guid.encode() + rb'\r?$', meta, re.M):
            raise ValueError('Assembly metadata GUID differs')
        meta_path = Path(str(target) + '.meta')
        if meta_path.is_symlink() or meta_path.exists() and meta_path.read_bytes() != meta:
            raise ValueError('Assembly metadata is occupied or modified')
        if target.exists() and not target.is_file():
            raise ValueError('Assembly target is not a file')
        before = digest(target.read_bytes()) if target.is_file() else None
        if before not in (row['before'], row['after']) or before is None and row['before'] is not None:
            raise ValueError('Assembly definition is occupied or modified')
        changes[target] = (before, data)
        metadata[meta_path] = meta
        names[name] = target
    for path in (project / 'Assets').rglob('*.asmdef'):
        if path.is_symlink():
            raise ValueError('Symbolic assembly definition')
        name = json.loads(path.read_bytes()).get('name')
        if name in names and names[name] != path:
            raise ValueError('Assembly name already belongs to another asset')
    # Either an asmdef or an asmref can change the nearest compilation boundary.
    # Do not accept a source-identity proof which ignores a nested asmref, even
    # when it references an existing assembly rather than creating a new one.
    definitions = set(changes) | set((project / 'Assets').rglob('*.asmdef'))
    references = set((project / 'Assets').rglob('*.asmref'))
    for target in changes:
        for script in scripts:
            path = project / script['asset']
            if path.is_relative_to(target.parent) and any(
                    other != target and other.parent.is_relative_to(target.parent)
                    and path.is_relative_to(other.parent) for other in definitions):
                raise ValueError('Nested assembly diverts reviewed source script')
            if path.is_relative_to(target.parent) and any(
                    ref.parent.is_relative_to(target.parent)
                    and path.is_relative_to(ref.parent) for ref in references):
                raise ValueError('Assembly reference diverts reviewed source script')
    return changes, metadata
