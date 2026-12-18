"""Read-only Unity assembly declarations and C# source scopes."""
from collections import defaultdict
from pathlib import Path
import re

from grea.kernel.io import inside, safe, read, load
from grea.kernel.output_limits import digest_file

from .context import inspect


def _resolve_name(reference, guids):
    if not isinstance(reference, str):
        return None
    return guids.get(reference[5:]) if reference.startswith('GUID:') else reference


def _source_scope(path, scopes):
    entries = next((scopes[parent] for parent in path.parents if parent in scopes), [])
    if not entries:
        return dict(assembly=None, declaration=None, scope='predefined')
    if len(entries) != 1:
        return dict(assembly=None, declaration=None, scope='ambiguous')
    declaration, assembly = entries[0]
    return dict(assembly=assembly, declaration=declaration,
                scope='declared' if assembly else 'unresolved')


def inspect_code(project):
    project=safe(project)
    context=inspect(project)
    if context['engine']!='unity':
        return dict(status='not_run',reason='Creator code checks not implemented')
    assemblies={}
    guids={}
    scopes=defaultdict(list)
    assets=inside(project,'Assets')
    for base in (assets,inside(project,'Packages'),inside(project,'Library/PackageCache')):
        if not base.is_dir():continue
        for p in sorted(base.rglob('*.asmdef')):
            p=safe(p);doc=load(read(p));name=doc.get('name')
            if not isinstance(name,str):continue
            relative=p.relative_to(project).as_posix()
            row=dict(name=name, path=relative, sha256=digest_file(p),
                     references=doc.get('references',[]), noEngineReferences=doc.get('noEngineReferences', False),
                     autoReferenced=doc.get('autoReferenced', True),
                     includePlatforms=doc.get('includePlatforms', []), excludePlatforms=doc.get('excludePlatforms', []),
                     defineConstraints=doc.get('defineConstraints', []))
            assemblies.setdefault(name,[]).append(row)
            scopes[p.parent].append((relative,name))
            meta=Path(str(p)+'.meta')
            if meta.is_file():
                match=re.search(rb'^guid:\s*([0-9a-f]{32})\s*$',read(meta),re.M)
                if match:guids[match.group(1).decode()]=name
    diagnostics=[]
    for name,rows in assemblies.items():
        if len(rows)>1:
            diagnostics.append(dict(code='DUPLICATE_ASSEMBLY',location=name,paths=[str(project/r['path']) for r in rows]))
        for row in rows:
            row['resolvedReferences']=[]
            for reference in row['references']:
                target=_resolve_name(reference,guids)
                if target not in assemblies:
                    diagnostics.append(dict(code='UNRESOLVED_ASMDEF_REFERENCE',location=str(project/row['path']),reference=reference))
                else:
                    row['resolvedReferences'].append(target)

    for path in sorted(assets.rglob('*.asmref')):
        path=safe(path)
        reference=load(read(path)).get('reference')
        assembly=_resolve_name(reference,guids)
        if assembly not in assemblies:
            diagnostics.append(dict(code='UNRESOLVED_ASMREF',location=str(path),reference=reference))
            assembly=None
        scopes[path.parent].append((path.relative_to(project).as_posix(),assembly))
    for directory, entries in scopes.items():
        if len(entries)>1:
            diagnostics.append(dict(code='AMBIGUOUS_ASSEMBLY_SCOPE',location=str(directory),
                                    paths=[path for path,_ in entries]))

    sources=[]
    for p in sorted(assets.rglob('*.cs')):
        p=safe(p)
        source=read(p).decode('utf-8-sig')
        sources.append(dict(path=p.relative_to(project).as_posix(),sha256=digest_file(p),
                            compileScope=_source_scope(p,scopes),
                            usingNamespaces=sorted(set(re.findall(r'^using\s+([A-Za-z_][\w.]*)\s*;',source,re.M)))))
    definitions=sorted((row for rows in assemblies.values() for row in rows),key=lambda row:row['path'])
    # Declarations alone prove nothing about scripts: a project without one is not checked, unless a declaration is wrong.
    return dict(status='partial' if diagnostics else 'ok' if sources else 'not_checked',assemblies=len(assemblies),sources=sources,
                assemblyDefinitions=definitions,
                diagnostics=diagnostics,nativeCompilation='not_run',
                scope='Static asmdef/asmref declarations and closest scope for scripts in Assets; '
                      'does not apply compiler platform filters, resolve predefined assemblies or prove runtime behavior.')
