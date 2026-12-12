"""Hand prefab data held by static-field carriers over to the real component scripts that replace them.

When a source component's code is not ported at export time, GREA writes a disabled carrier MonoBehaviour per
source class and field set (`StaticFields_<id>_<hash>`): it keeps the authored values under numbered names
(`__sf_003_nameLabel`) so nothing is lost. Once a real component exists for that source class, this step rewrites
the assets: the carrier's script GUID becomes the real script's, numbered names lose their prefix, the carrier's
source-id slot is dropped, and nested-prefab overrides of those fields are renamed the same way. Field values and
file IDs stay unchanged, so references to the component keep working.

The report lists, per target, the fields found in assets that the target class does not declare (directly, in another
partial part, in a base class under the code roots, or via [FormerlySerializedAs]): their values would be dropped by
Unity. Carriers no longer referenced by any asset can be deleted together with their .meta files; a carrier class
still named in other code is kept and listed under `codeUsers`, so that code moves to the real component first.
"""
import collections
import json
import os
import re
from pathlib import Path

from grea.kernel.errors import fail

SKIP_DIRS = {'Library', 'Temp', 'Logs', 'obj', '.git', 'GreaRewrite'}
ASSET_SUFFIXES = ('.prefab', '.unity', '.asset')
CARRIER_MARK = 'static-field carrier'
CARRIER_CLASS = re.compile(r'\bclass\s+(StaticFields_(?:T_)?(\w+?)_[0-9a-f]{12})\b')
NAMESPACE = re.compile(r'^\s*namespace\s+([\w.]+)', re.M)
GUID = re.compile(r'^guid:\s*([0-9a-f]{32})\s*$', re.M)
DOC = re.compile(r'^--- !u!(\d+) &(-?\d+)( stripped)?[^\n]*\n', re.M)
SCRIPT = re.compile(r'(m_Script: \{fileID: 11500000, guid: )([0-9a-f]{32})(, type: 3\})')
FIELD_LINE = re.compile(r'^  __sf_\d+_(\w+):', re.M)
SOURCE_ID_LINE = re.compile(r'^  __greaRecoverySourceId:[^\n]*\n(?:(?:   |  -)[^\n]*\n)*', re.M)
EDITOR_ID = re.compile(r'^(  m_EditorClassIdentifier: )[^\n]*$', re.M)
MOD_ENTRY = re.compile(r'^( *)- target: \{fileID: (-?\d+), guid: ([0-9a-f]{32}), type: 3\}\n'
                       r'''\1  propertyPath: (?P<quote>['"]?)(?P<field>__sf_\d+_(?P<name>\w+)|__greaRecoverySourceId)'''
                       r'(?:[.\[][^\n]*?)?(?P=quote)\n'
                       r'\1  value:[^\n]*\n\1  objectReference:[^\n]*\n', re.M)
DECLARED = re.compile(r'^\s*(?:\[[^\]]*\]\s*)*(?:public|private|protected|internal)[^;=(){}]*?\s(\w+)\s*(?:=[^;]*)?;', re.M)
FORMERLY = re.compile(r'FormerlySerializedAs\(\s*"(\w+)"\s*\)')
CLASS_DECL = re.compile(r'\bclass\s+(\w+)\b(?:\s*<[^>{]*>)?\s*(?::\s*([\w.]+))?')


def normalize_id(value):
    """Source class ids use base64 characters; carrier file names replace each non-word run with '_'."""
    return re.sub(r'[^0-9A-Za-z]+', '_', value)


def _walk(root, suffixes):
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            if name.endswith(suffixes):
                yield Path(folder, name)


def _read(path):
    try:
        return path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError):
        return ''


def _guid(meta):
    m = GUID.search(_read(meta))
    return m.group(1) if m else None


def _assembly(script, project):
    folder = script.parent
    while True:
        for entry in sorted(folder.glob('*.asmdef')):
            return json.loads(_read(entry) or '{}').get('name') or entry.stem
        for entry in sorted(folder.glob('*.asmref')):
            return json.loads(_read(entry) or '{}').get('reference') or 'Assembly-CSharp'
        if folder == project or folder.parent == folder:
            return 'Assembly-CSharp'
        folder = folder.parent


def carriers(project, code_roots):
    """guid -> {'id', 'class', 'path'} for every carrier script under the code roots."""
    found = {}
    for root in code_roots:
        for path in _walk(root, ('.cs',)):
            text = _read(path)
            if CARRIER_MARK not in text[:400]:
                continue
            m = CARRIER_CLASS.search(text)
            guid = _guid(Path(str(path) + '.meta'))
            if m and guid:
                found[guid] = dict(id=m.group(2), cls=m.group(1), path=path.relative_to(project).as_posix())
    return found


class _ClassIndex:
    """Class name -> source texts declaring it (every partial part), built once over the code roots."""

    def __init__(self, roots):
        self.texts = collections.defaultdict(list)
        self.files = []
        for root in roots:
            for path in _walk(root, ('.cs',)):
                text = _read(path)
                self.files.append((path, text))
                for m in CLASS_DECL.finditer(text):
                    self.texts[m.group(1)].append(text)

    def declared(self, name, text):
        """Fields Unity serializes for `name`: its own parts plus every base class found in the code roots."""
        fields, seen = set(), set()
        parts = [text] + [t for t in self.texts.get(name, []) if t is not text]
        while name and name not in seen:
            seen.add(name)
            base = None
            for part in parts:
                fields |= set(DECLARED.findall(part)) | set(FORMERLY.findall(part))
                for m in CLASS_DECL.finditer(part):
                    if m.group(1) == name and m.group(2):
                        base = m.group(2).rsplit('.', 1)[-1]
            name = base
            parts = self.texts.get(base, []) if base else []
        return fields

    def users(self, name, own, project):
        """Code files other than `own` that name the class `name`."""
        pattern = re.compile(r'\b' + re.escape(name) + r'\b')
        return sorted(path.relative_to(project).as_posix() for path, text in self.files
                      if path.relative_to(project).as_posix() != own and name in text and pattern.search(text))


def target_script(project, rel, classes=None):
    path = (project / rel).resolve()
    text = _read(path)
    if not text:
        fail(f'Target script not found: {rel}', code='GREA_REWRITE_INPUT')
    guid = _guid(Path(str(path) + '.meta'))
    if not guid:
        fail(f'Target script has no .meta GUID: {rel}', code='GREA_REWRITE_INPUT')
    if not re.search(r'\bclass\s+' + re.escape(path.stem) + r'\b', text):
        fail(f'{rel} must declare class {path.stem} (Unity binds a script by its file name)', code='GREA_REWRITE_INPUT')
    ns = NAMESPACE.search(text)
    if classes:
        declared = classes.declared(path.stem, text)
    else:
        declared = set(DECLARED.findall(text)) | set(FORMERLY.findall(text))
    full = f'{ns.group(1)}.{path.stem}' if ns else path.stem
    return dict(path=rel, guid=guid, cls=full, assembly=_assembly(path, project), declared=declared)


def _documents(text):
    """[(header_match, body_start, body_end)] for every YAML document."""
    heads = list(DOC.finditer(text))
    return [(h, h.end(), heads[i + 1].start() if i + 1 < len(heads) else len(text)) for i, h in enumerate(heads)]


class _AssetIndex:
    """Asset guid -> path and, lazily, fileID -> script guid for MonoBehaviours of a nested prefab."""

    def __init__(self, roots):
        self.paths, self.guids = {}, {}
        for root in roots:
            for meta in _walk(root, tuple(s + '.meta' for s in ASSET_SUFFIXES)):
                guid = _guid(meta)
                if guid:
                    path = Path(str(meta)[:-5])
                    self.paths[guid] = path
                    self.guids[path] = guid
        self.scripts = {}

    def remember(self, path, text):
        # Overrides elsewhere still address the original carrier even when its
        # source prefab was visited and retargeted earlier in the same run.
        guid = self.guids.get(path)
        if guid is not None and guid not in self.scripts:
            self.scripts[guid] = self.script_table(text)

    @staticmethod
    def script_table(text):
        table = {}
        for head, start, end in _documents(text):
            if head.group(1) == '114':
                m = SCRIPT.search(text, start, end)
                if m:
                    table[head.group(2)] = m.group(2)
        return table

    def script_of(self, asset_guid, file_id):
        if asset_guid not in self.scripts:
            path = self.paths.get(asset_guid)
            self.scripts[asset_guid] = self.script_table(_read(path) if path else '')
        return self.scripts[asset_guid].get(file_id)


def _rewrite(text, plan, index, stats, rel):
    out, last, changed = [], 0, False
    for head, start, end in _documents(text):
        if head.group(1) != '114':
            continue
        m = SCRIPT.search(text, start, end)
        if not m or m.group(2) not in plan:
            continue
        target = plan[m.group(2)]
        body = text[start:end]
        body = SCRIPT.sub(lambda s: s.group(1) + target['guid'] + s.group(3), body, count=1)
        body = EDITOR_ID.sub(lambda e: e.group(1) + f"{target['assembly']}::{target['cls']}", body, count=1)
        body = SOURCE_ID_LINE.sub('', body, count=1)
        seen = set()
        for name in FIELD_LINE.findall(body):
            if name in seen:
                stats[target['path']]['duplicates'][f'{rel}#{head.group(2)}:{name}'] += 1
            seen.add(name)
            stats[target['path']]['fields'][name] += 1
        body = FIELD_LINE.sub(lambda f: f'  {f.group(1)}:', body)
        stats[target['path']]['components'] += 1
        out.append(text[last:start] + body)
        last, changed = end, True
    text = ''.join(out) + text[last:] if changed else text

    def modification(m):
        nonlocal changed
        script = index.script_of(m.group(3), m.group(2))
        if script not in plan:
            return m.group(0)
        changed = True
        if m['field'] == '__greaRecoverySourceId':
            return ''
        stats[plan[script]['path']]['overrides'][m['name']] += 1
        prefix = f"propertyPath: {m['quote']}"
        return m.group(0).replace(prefix + m['field'], prefix + m['name'], 1)

    text = MOD_ENTRY.sub(modification, text)
    return text, changed


def adopt(project, mapping, roots=('Assets',), code=None, delete_unused=False, dry_run=False, report_path=None):
    """mapping: JSON file or list of {'carrier': source class id, 'script': target .cs relative to the project}."""
    project = Path(project).resolve()
    rows = json.loads(Path(mapping).read_text(encoding='utf-8')) if isinstance(mapping, (str, Path)) else mapping
    asset_roots = [project / r for r in roots]
    code_roots = [project / c for c in (code or ['Assets'])]
    known = carriers(project, code_roots)
    classes = _ClassIndex(code_roots)
    plan, targets, unmatched = {}, {}, []
    for row in rows:
        wanted = normalize_id(row['carrier'])
        hits = [g for g, c in known.items() if c['id'] == wanted]
        if not hits:
            unmatched.append(row['carrier'])
            continue
        target = targets.setdefault(row['script'], target_script(project, row['script'], classes))
        for guid in hits:
            plan[guid] = target
    index = _AssetIndex(asset_roots)
    stats = collections.defaultdict(lambda: dict(components=0, fields=collections.Counter(), overrides=collections.Counter(),
                                                 duplicates=collections.Counter()))
    changed_files, remaining = [], collections.Counter()
    for root in asset_roots:
        for path in _walk(root, ASSET_SUFFIXES):
            text = _read(path)
            if '__sf_' not in text and not any(g in text for g in plan):
                continue
            new, changed = _rewrite(text, plan, index, stats, path.relative_to(project).as_posix())
            remaining.update(g for g in plan if g in new)
            if changed and new != text:
                changed_files.append(path.relative_to(project).as_posix())
                if not dry_run:
                    index.remember(path, text)
                    path.write_text(new, encoding='utf-8', newline="\n")
    deleted, still_used, code_users = [], [], {}
    for guid in sorted(plan, key=lambda g: known[g]['path']):
        carrier = known[guid]
        users = classes.users(carrier['cls'], carrier['path'], project)
        if users:
            code_users[carrier['path']] = users
        if remaining[guid]:
            still_used.append(carrier['path'])
        elif delete_unused and not users:
            deleted.append(carrier['path'])
            if not dry_run:
                for suffix in ('', '.meta'):
                    (project / (carrier['path'] + suffix)).unlink(missing_ok=True)
    report = dict(
        status='ok' if not unmatched else 'partial', dryRun=dry_run, changedFiles=changed_files,
        carriers=len(plan), unmatched=unmatched, deleted=deleted, stillUsed=still_used, codeUsers=code_users,
        targets={rel: dict(script=t['cls'], guid=t['guid'], carriers=sorted(known[g]['path'] for g, x in plan.items() if x is t),
                           components=stats[rel]['components'], fields=dict(stats[rel]['fields']),
                           overrides=dict(stats[rel]['overrides']),
                           undeclared=sorted(f for f in set(stats[rel]['fields']) | set(stats[rel]['overrides'])
                                             if f not in t['declared']),
                           duplicates=dict(stats[rel]['duplicates']))
                 for rel, t in targets.items()})
    if report_path:
        Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline="\n")
    summary = {k: report[k] for k in ('status', 'dryRun', 'carriers', 'unmatched')}
    summary.update(changedFiles=len(changed_files), deleted=len(deleted), stillUsed=len(still_used), codeUsers=code_users,
                   undeclared={rel: t['undeclared'] for rel, t in report['targets'].items() if t['undeclared']})
    return summary
