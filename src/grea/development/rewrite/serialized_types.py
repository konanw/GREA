"""Keep [SerializeReference] data loadable when a rewrite moves its types into another assembly.

Unity records a managed reference as `type: {class: Outer/Inner, ns: Namespace, asm: Assembly}` inside scenes,
prefabs and assets. MovedFrom covers some moves but not every load path (prefab artifacts kept the old assembly
and loaded as null in practice), so after code is written back the asset text is rewritten to the assembly each
type now compiles into. Only references whose (namespace, class) is declared exactly once in the project's code
are changed; a type that is not found, or found in several assemblies, is reported and left alone.

`plan` works on a view of the project where pending writes (relative paths mapped to bytes or staged files,
with None marking a removal) already took place. It returns an edit index and can stage the new asset contents
for rewrite-apply before it touches any project file.
"""
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

TYPE = re.compile(rb'type: \{class: ([^,{}]+), ns: ([^,{}]*), asm: ([^,{}]+)\}')
ASSET_SUFFIXES = ('.prefab', '.unity', '.asset', '.controller', '.overrideController', '.playable', '.mat', '.anim')
DECLARATION = re.compile(r'\b(class|struct|namespace)\s+([A-Za-z_][\w.]*)')
SKIP_DIRS = {'Library', 'Temp', 'Logs', 'obj', '.git'}
GUID = re.compile(r'^guid: ([0-9a-fA-F]{32})', re.M)
UNRESOLVED_GUID = 'GUID:'


def _files(project, top, keep, overlay):
    """Index selected project and overlay sources under `top` without reading their contents."""
    project, found = Path(project), {}
    root = project / top
    if root.is_dir():
        for path in root.rglob('*'):
            rel = path.relative_to(project)
            if SKIP_DIRS & set(rel.parts) or not keep(path.name) or path.is_symlink() or not path.is_file():
                continue
            found[rel.as_posix()] = None
    for rel, data in overlay.items():
        if rel.startswith(top + '/') and keep(Path(rel).name):
            found[rel] = None
    view = {}
    for rel in found:
        if rel in overlay:
            if overlay[rel] is not None:
                view[rel] = overlay[rel]
        else:
            view[rel] = project / rel
    return view


def _read(source):
    """Bytes of a view entry: pending overlay bytes, or the project file read only when needed."""
    return source if isinstance(source, bytes) else source.read_bytes()


def _is_code(name):
    return name.endswith(('.cs', '.asmdef', '.asmref', '.asmdef.meta'))


def _assemblies(code):
    """{folder: assembly} from the .asmdef and .asmref files of a code view covering Assets/ and Packages/ together.
    An .asmref names its target by GUID (resolved through the .asmdef.meta GUIDs) or by assembly name, which may live
    outside the project (a package cache). A GUID that names no definition or several, and an empty reference, resolve
    to an UNRESOLVED_GUID marker so the types in that folder are reported instead of moved."""
    names, guids = {}, {}
    for rel, source in code.items():
        if rel.endswith('.asmdef'):
            try:
                names[rel] = json.loads(_read(source).decode('utf-8-sig')).get('name')
            except (ValueError, UnicodeDecodeError):
                names[rel] = None
    for rel, source in code.items():
        if rel.endswith('.asmdef.meta') and names.get(rel[:-5]):
            match = GUID.search(_read(source).decode('utf-8', 'replace'))
            if match:
                guids.setdefault(match[1].lower(), set()).add(names[rel[:-5]])
    folders = {}
    for rel in sorted(code):
        folder = str(Path(rel).parent)
        if rel.endswith('.asmdef'):
            folders.setdefault(folder, {}).setdefault('asmdef', names.get(rel) or UNRESOLVED_GUID + rel)
        elif rel.endswith('.asmref'):
            try:
                reference = json.loads(_read(code[rel]).decode('utf-8-sig')).get('reference', '')
            except (ValueError, UnicodeDecodeError):
                reference = ''
            if reference.startswith('GUID:'):
                owners = guids.get(reference[5:].lower(), set())
                reference = next(iter(owners)) if len(owners) == 1 else UNRESOLVED_GUID + reference[5:]
            elif not reference:
                reference = UNRESOLVED_GUID + rel
            folders.setdefault(folder, {}).setdefault('asmref', reference)
    return folders


def _assembly_of(folder, cache, root, folders):
    """Assembly a script in `folder` compiles into: the nearest .asmdef, or an .asmref's target."""
    if folder in cache:
        return cache[folder]
    entry = folders.get(folder, {})
    name = entry.get('asmdef') or entry.get('asmref')
    if name is None:
        if folder == root or folder in ('', '.'):
            name = 'Assembly-CSharp'
        else:
            name = _assembly_of(str(Path(folder).parent), cache, root, folders)
            if Path(folder).name == 'Editor' and name == 'Assembly-CSharp':
                name = 'Assembly-CSharp-Editor'
    cache[folder] = name
    return name


def declared_types(project, overlay=None):
    """{(namespace, 'Outer/Inner'): {assembly, ...}} for every class and struct in Assets/ and Packages/ code."""
    overlay = overlay or {}
    code = {}
    for top in ('Assets', 'Packages'):
        code.update(_files(project, top, _is_code, overlay))
    folders, cache, found = _assemblies(code), {}, {}
    for rel, source in code.items():
        if not rel.endswith('.cs'):
            continue
        top = rel.split('/', 1)[0]
        assembly = _assembly_of(str(Path(rel).parent), cache, top, folders)
        for namespace, name in _types(_read(source).decode('utf-8', errors='replace')):
            found.setdefault((namespace, name), set()).add(assembly)
    return found


def _types(text):
    """(namespace, nested name) of each type declaration, following braces for nesting."""
    text = re.sub(r'//[^\n]*|/\*.*?\*/|@?"(?:[^"\\\n]|\\.)*"', '', text, flags=re.S)
    stack = []  # (kind, name, depth)
    depth = 0
    pending = None
    out = []
    i = 0
    while i < len(text):
        match = DECLARATION.match(text, i) if text[i].isalpha() and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in '_.')) else None
        if match:
            pending = (match.group(1), match.group(2))
            i = match.end()
            continue
        char = text[i]
        if char == ';' and pending and pending[0] == 'namespace':
            stack.append(('namespace', pending[1], -1))  # file-scoped namespace
            pending = None
        elif char == '{':
            depth += 1
            if pending:
                stack.append((pending[0], pending[1], depth))
                if pending[0] != 'namespace':
                    namespace = '.'.join(n for k, n, _ in stack if k == 'namespace')
                    out.append((namespace, '/'.join(n for k, n, _ in stack if k != 'namespace')))
                pending = None
        elif char == '}':
            stack = [s for s in stack if s[2] != depth]
            depth -= 1
        i += 1
    return out


def plan(project, overlay=None, *, content_dir=None):
    """Index managed-reference edits by path and before/after hash. If requested, stage output by after hash
    in the caller's temporary content directory."""
    overlay = overlay or {}
    types = declared_types(project, overlay)
    assets = _files(project, 'Assets', lambda name: name.endswith(ASSET_SUFFIXES), overlay)
    edits, references, unresolved, moves = [], 0, {}, {}
    for rel in sorted(assets):
        data = _read(assets[rel])
        if b'type: {class: ' not in data:
            continue
        count = 0

        def replace(match):
            nonlocal count
            cls, ns, asm = (g.decode('utf-8') for g in match.groups())
            if not cls:
                return match.group(0)
            owners = types.get((ns, cls))
            if not owners or len(owners) != 1 or next(iter(owners)).startswith(UNRESOLVED_GUID):
                unresolved[f'{ns}.{cls}'] = sorted(owners or [])
                return match.group(0)
            target = next(iter(owners))
            if target == asm:
                return match.group(0)
            count += 1
            moves[f'{ns}.{cls}'] = [asm, target]
            return b'type: {class: %s, ns: %s, asm: %s}' % (match.group(1), match.group(2), target.encode('utf-8'))

        updated = TYPE.sub(replace, data)
        if count:
            after = hashlib.sha256(updated).hexdigest()
            if content_dir is not None:
                staged = content_dir / after
                if not staged.exists():
                    staged.write_bytes(updated)
            references += count
            edits.append(dict(path=rel, references=count, before=hashlib.sha256(data).hexdigest(),
                              after=after))
    return dict(files=len(edits), references=references, moves=moves, unresolvedCount=len(unresolved),
                unresolved=dict(sorted(unresolved.items())[:200]), unresolvedTruncated=len(unresolved) > 200, edits=edits)


def summary(planned, dry_run=False):
    """The JSON-safe part of a plan: counts, moved types, unresolved types and each edited file with its hashes."""
    return dict(files=planned['files'], references=planned['references'], moves=planned['moves'],
                unresolved=planned['unresolved'], unresolvedCount=planned['unresolvedCount'],
                unresolvedTruncated=planned['unresolvedTruncated'], dryRun=dry_run,
                edits=[{k: e[k] for k in ('path', 'references', 'before', 'after')} for e in planned['edits']])


def migrate(project, dry_run=False):
    """Rewrite managed-reference assemblies in the project's assets; returns counts and the unresolved types."""
    if dry_run:
        return summary(plan(project), dry_run=True)
    with tempfile.TemporaryDirectory(prefix='grea-rewrite-content-') as folder:
        content_dir = Path(folder)
        planned = plan(project, content_dir=content_dir)
        for edit in planned['edits']:
            shutil.copyfile(content_dir / edit['after'], Path(project) / edit['path'])
        return summary(planned)
