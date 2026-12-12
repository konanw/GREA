"""Static assembly-definition graph of a Unity project: what the one-assembly compile gate cannot see.

Reads every ``.asmdef``/``.asmref`` under Assets/ and Packages/ (references by name or ``GUID:``),
assigns each runtime script under Assets/ to its assembly by the closest definition, and reports
reference cycles among project assemblies, Unity use inside ``noEngineReferences`` assemblies,
``.asmref`` files that point at no known assembly, and transition ``.asmref`` files left under the
layer roots. Static evidence only; Unity import remains the authority.
"""
import json
import re
from pathlib import Path

LAYERS = ('Domain', 'Gameplay', 'Presentation')
SCRIPTS = 'Assets/Game/Scripts'
GUID = re.compile(r'^guid:\s*([0-9a-f]{32})\s*$', re.M)
ENGINE = re.compile(r'^\s*using\s+(?:static\s+)?UnityEngine\b|\bUnityEngine\.', re.M)


def _json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


def _guid(path):
    meta = path.with_name(path.name + '.meta')
    match = GUID.search(meta.read_text(encoding='utf-8', errors='replace')) if meta.is_file() else None
    return match[1] if match else None


def graph(project):
    project = Path(project)
    definitions, by_guid = {}, {}
    for root in ('Assets', 'Packages'):
        for path in sorted((project / root).rglob('*.asmdef')) if (project / root).is_dir() else []:
            data = _json(path) or {}
            name = data.get('name')
            if not name:
                continue
            entry = dict(name=name, path=path.relative_to(project).as_posix(), project=root == 'Assets',
                         references=list(data.get('references') or []), noEngine=bool(data.get('noEngineReferences')),
                         editorOnly=data.get('includePlatforms') == ['Editor'])
            definitions[name] = entry
            if guid := _guid(path):
                by_guid[guid] = name

    def resolve(reference):
        return by_guid.get(reference[5:]) if reference.startswith('GUID:') else reference

    scopes, asmrefs, dangling = {}, [], []
    for entry in definitions.values():
        if entry['project']:
            scopes[str(Path(entry['path']).parent)] = entry['name']
    for path in sorted((project / 'Assets').rglob('*.asmref')) if (project / 'Assets').is_dir() else []:
        rel = path.relative_to(project).as_posix()
        target = resolve(str((_json(path) or {}).get('reference', '')))
        asmrefs.append(dict(path=rel, assembly=target))
        if target not in definitions:
            dangling.append(rel)
        else:
            scopes.setdefault(str(Path(rel).parent), target)

    def owner(script):
        for parent in Path(script).parents:
            if str(parent) in scopes:
                return scopes[str(parent)]
        return 'Assembly-CSharp'

    edges = {name: {resolve(r) for r in entry['references']} & {n for n, e in definitions.items() if e['project']}
             for name, entry in definitions.items() if entry['project']}
    cycles, state = [], {}

    def visit(node, stack):
        state[node] = 'open'
        for nxt in sorted(edges.get(node, ())):
            if state.get(nxt) == 'open':
                cycles.append(stack[stack.index(nxt):] + [nxt])
            elif nxt not in state:
                visit(nxt, stack + [nxt])
        state[node] = 'done'

    for name in sorted(edges):
        if name not in state:
            visit(name, [name])

    engine = []
    for path in sorted((project / 'Assets').rglob('*.cs')) if (project / 'Assets').is_dir() else []:
        rel = path.relative_to(project).as_posix()
        assembly = definitions.get(owner(rel))
        if assembly and assembly['noEngine'] and ENGINE.search(path.read_text(encoding='utf-8', errors='replace')):
            engine.append(rel)
    transition = [a['path'] for a in asmrefs if any(a['path'].startswith(f'{SCRIPTS}/{layer}/') for layer in LAYERS)]
    return dict(assemblies=sorted((dict(name=n, path=e['path'], references=sorted(edges.get(n, ())), noEngineReferences=e['noEngine'])
                                   for n, e in definitions.items() if e['project']), key=lambda a: a['path']),
                asmrefs=len(asmrefs), transitionAsmrefs=transition, danglingAsmrefs=dangling,
                cycles=cycles, unityInNoEngineAssemblies=engine)


def problems(project):
    """Failures for the removal item, in the language of the rewrite checks."""
    found = graph(project)
    out = []
    if found['cycles']:
        out.append('程序集定义之间存在循环引用：' + '; '.join(' → '.join(c) for c in found['cycles'][:5]))
    if found['unityInNoEngineAssemblies']:
        out.append('设置了 noEngineReferences 的程序集中仍使用 UnityEngine：' + ', '.join(found['unityInNoEngineAssemblies'][:10]))
    if found['danglingAsmrefs']:
        out.append('.asmref 指向不存在的程序集：' + ', '.join(found['danglingAsmrefs'][:10]))
    if found['transitionAsmrefs']:
        out.append(f'Domain/Gameplay/Presentation 下仍有 {len(found["transitionAsmrefs"])} 个过渡 .asmref（应按层收拢为程序集定义）：'
                   + ', '.join(found['transitionAsmrefs'][:5]))
    return out, found
