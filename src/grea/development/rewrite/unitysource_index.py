"""C# declarations and Unity YAML script usage for source rewrite planning."""
import json
import re
import subprocess
from collections import Counter, defaultdict
from importlib.resources import files
from pathlib import Path

from grea.development.csharp import build_roslyn_tool
from grea.kernel.errors import fail

from . import measure

HELPER = 'GreaUnitySourceIndex.cs'
BASES = {'UnityEngine.MonoBehaviour': 'MonoBehaviour', 'UnityEngine.ScriptableObject': 'ScriptableObject',
         'MonoBehaviour': 'MonoBehaviour', 'ScriptableObject': 'ScriptableObject'}
YAML_ASSETS = {'.prefab', '.unity', '.asset'}
SCRIPT = re.compile(rb'^\s*m_Script:\s*\{([^}\n]+)\}', re.M)
GUID = re.compile(rb'\bguid:\s*([0-9a-fA-F]{32})\b')
LIFTED = re.compile(r'\b(?:grea(?:StateValue|Alias|Phi)\d+|GreaGap(?:Exception)?|GreaInstanceField|'
                    r'GreaWasmFloat32|recoveredBacking_\w*)\b|GREA unrecovered source method \d+')


def syntax(paths, defines, *, references=False):
    if not paths:
        return []
    source = files('grea.development').joinpath('targets', HELPER).read_text(encoding='utf-8')
    temp, dll, chain = build_roslyn_tool(source, HELPER)
    try:
        request, output = Path(temp.name) / 'input.json', Path(temp.name) / 'output.json'
        request.write_text(json.dumps(dict(files=list(map(str, paths)), defines=defines, references=references)),
                           encoding='utf-8', newline="\n")
        done = subprocess.run([chain['dotnet'], str(dll), str(request), str(output)], capture_output=True, text=True)
        if done.returncode:
            fail('REWRITE_UNITY_SOURCE_INDEX_FAILED', str(dll), (done.stderr or done.stdout)[-4000:])
        return json.loads(output.read_text(encoding='utf-8'))
    finally:
        temp.cleanup()


def script_usage(project, guids):
    """Count m_Script occurrences and distinct asset paths. Binary assets have no YAML evidence."""
    uses = defaultdict(Counter)
    scanned = Counter()
    for asset in sorted((project / 'Assets').rglob('*')):
        if asset.suffix not in YAML_ASSETS or not asset.is_file():
            continue
        with asset.open('rb') as stream:
            # Skip textures and other native binary .asset files without reading their payload.
            if not stream.read(64).lstrip(b'\xef\xbb\xbf \r\n').startswith((b'%YAML', b'--- !u!')):
                scanned['nonYaml'] += 1
                continue
            stream.seek(0)
            for line in stream:
                if b'm_Script' not in line:
                    continue
                match = SCRIPT.match(line)
                guid = GUID.search(match[1]) if match else None
                if guid and (key := guid[1].decode().lower()) in guids:
                    uses[key][asset.relative_to(project).as_posix()] += 1
        scanned[asset.suffix[1:]] += 1
    return uses, dict(scanned)


def type_key(row, decl):
    return row['assembly'], decl['fullName']


def index(project, work, projects, defines):
    assembly_for = {Path(path): p['name'] for p in projects for path in p['files']
                    if Path(path).is_relative_to(work / 'Assets')}
    parsed = syntax(sorted(assembly_for), defines, references=True)
    rows, types, names, guid_paths = {}, defaultdict(list), defaultdict(set), {}
    for row in parsed:
        path = Path(row['path'])
        rel = path.relative_to(work).as_posix()
        guid = measure.guid(measure.read(work, rel + '.meta'))
        if guid:
            if guid in guid_paths:
                fail('REWRITE_UNITY_SOURCE_GUID', rel, f'Duplicate script GUID also owned by {guid_paths[guid]}')
            guid_paths[guid] = rel
        rows[rel] = dict(row, path=rel, assembly=assembly_for[path], guid=guid)
        for decl in row['types']:
            key = type_key(rows[rel], decl)
            types[key].append((rel, decl))
            names[decl['name']].add(key)

    references = {p['name']: set(p['projects']) | {p['name']} for p in projects}

    def resolve(name, owner, namespaces):
        short = name.split('.')[-1].split('`')[0]
        choices = [k for k in names.get(short, ()) if k[0] in references[owner]]
        if '.' in name:
            choices = [k for k in choices if k[1].split('`')[0] == name]
        else:
            local = [k for k in choices if k[1].rpartition('.')[0] in namespaces]
            choices = local or choices
        return choices[0] if len(choices) == 1 else None

    relations = {}
    for key, parts in types.items():
        parent_types, builtins = set(), set()
        for _, decl in parts:
            for base in decl['bases']:
                other = resolve(base, key[0], {decl['ns']})
                if other and other[1] in BASES and other[1].startswith('UnityEngine.'):
                    builtins.add(BASES[other[1]])
                elif other and other != key:
                    parent_types.add(other)
                elif base in BASES:
                    builtins.add(BASES[base])
        relations[key] = parent_types, builtins

    def inheritance(key):
        parents, kinds, pending = set(), set(), [key]
        while pending:
            current = pending.pop()
            if current in parents:
                continue
            parents.add(current)
            other, builtin = relations[current]
            pending.extend(other - parents)
            kinds.update(builtin)
        return parents, kinds

    uses, scanned = script_usage(project, guid_paths)
    shells = []
    for rel, row in rows.items():
        namespaces = {decl['ns'] for decl in row['types']}
        references_to = set()
        for name in row.pop('names'):
            if ref := resolve(name, row['assembly'], namespaces):
                references_to.update(path for path, _ in types[ref] if path != rel)
        row['references'] = sorted(references_to)
        row['liftedMarkers'] = len(LIFTED.findall((work / rel).read_text(encoding='utf-8-sig')))
        asset_uses = uses.get(row['guid'], {})
        candidates = [d for d in row['types'] if not d['nested'] and d['kind'] == 'class' and
                      d['name'] == Path(rel).stem]
        asset_types = candidates or [d for d in row['types'] if not d['nested'] and d['kind'] == 'class']
        if asset_uses and len(asset_types) != 1:
            fail('REWRITE_UNITY_SOURCE_SCRIPT', rel, 'Asset-bound script has no unique class declaration')
        for decl in row['types']:
            if decl['nested'] or decl['kind'] != 'class':
                continue
            key = type_key(row, decl)
            parents, kinds = inheritance(key)
            bound = bool(asset_uses and decl is asset_types[0])
            if not bound and (not kinds or not candidates or decl not in candidates or decl['abstractType']):
                continue
            fields = [dict(field, declaringType=k[1], path=path)
                      for k in sorted(parents) for path, d in types[k] for field in d['fields']]
            shells.append(dict(type=key[1], kind=next(iter(sorted(kinds)), 'AssetBoundScript'), assembly=key[0],
                               path=rel, guid=row['guid'], fields=fields, assets=dict(sorted(asset_uses.items())),
                               declarations=sorted({path for path, _ in types[key]}),
                               baseDeclarations=[dict(type=k[1], path=path) for k in sorted(parents - {key})
                                                 for path, _ in types[k] if types[k][0][1]['kind'] == 'class']))
    return rows, shells, scanned
