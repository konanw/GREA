"""Read-only source and assembly inventory shared by the Unity rewrite checks."""
import json
import os
import re
from pathlib import Path, PurePosixPath

GUID = re.compile(r'^guid:[ \t]*([0-9a-fA-F]{32})[ \t]*$', re.M)
SKIP = {'Library', 'Temp', 'Logs', 'UserSettings', 'obj', 'bin', 'GreaRewrite'}


def guid(path):
    meta = path.with_name(path.name + '.meta')
    if meta.is_file():
        match = GUID.search(meta.read_text(encoding='utf-8-sig', errors='replace'))
        return match[1].lower() if match else None
    return None


def walk(root):
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith('.') and not d.endswith('~'))
        for name in sorted(names):
            path = Path(folder, name)
            if not name.startswith('.') and not path.is_symlink():
                yield path


def scope_path(value):
    if not isinstance(value, str) or not value or '\\' in value:
        raise ValueError(f'Expected a relative path: {value!r}')
    path = PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts or not path.parts or ':' in path.parts[0]:
        raise ValueError(f'Expected a relative path: {value!r}')
    return path.as_posix()


def within(path, scopes):
    return not scopes or any(path == p or path.startswith(p + '/') for p in scopes)


def source_roots(root):
    return [root / 'Assets', root / 'Packages'] if (root / 'Assets').is_dir() else [root]


def source_tree(project, *, unity=False):
    root = Path(project).resolve()
    if not root.is_dir() or (unity and not (root / 'Assets').is_dir()):
        raise ValueError(f'Expected {"a Unity project with Assets/" if unity else "a directory"}: {root}')
    definitions, by_guid, folders, refs, scripts = {}, {}, {}, [], []
    for top in source_roots(root):
        for path in walk(top):
            if path.suffix == '.cs':
                scripts.append(path)
            if path.suffix == '.asmref':
                refs.append((path, json.loads(path.read_text(encoding='utf-8-sig'))['reference']))
            if path.suffix != '.asmdef':
                continue
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            name = data['name']
            if not isinstance(name, str) or not name or name in definitions or path.parent in folders:
                raise ValueError(f'Invalid or duplicate assembly definition: {path}')
            definitions[name] = data
            folders[path.parent] = name
            if value := guid(path):
                if value in by_guid:
                    raise ValueError(f'Duplicate assembly definition GUID: {path}')
                by_guid[value] = name

    def resolve(ref):
        return by_guid.get(ref[5:].lower(), ref) if ref.startswith('GUID:') else ref

    for path, ref in refs:
        if path.parent in folders:
            raise ValueError(f'Conflicting assembly owner: {path}')
        folders[path.parent] = resolve(ref)

    def owner(folder):
        if folder in folders:
            return folders[folder]
        parts = folder.relative_to(root).parts
        if not parts:
            return 'Assembly-CSharp'
        if parts[0] in ('Assets', 'Packages'):
            parent = owner(folder.parent)
            if parent in definitions or parent.startswith('GUID:') or parent not in defaults:
                return parent
            editor = 'Editor' in parts[1:]
            first = len(parts) > 1 and parts[1] in ('Plugins', 'Standard Assets', 'Pro Standard Assets')
            return 'Assembly-CSharp' + ('-Editor' if editor else '') + ('-firstpass' if first else '')
        return owner(folder.parent)

    defaults = {'Assembly-CSharp', 'Assembly-CSharp-firstpass', 'Assembly-CSharp-Editor', 'Assembly-CSharp-Editor-firstpass'}
    assembly_owners = {}
    for path in scripts:
        if path.parent not in assembly_owners:
            assembly_owners[path.parent] = owner(path.parent)
    return root, [(p, assembly_owners[p.parent]) for p in scripts], definitions, resolve
