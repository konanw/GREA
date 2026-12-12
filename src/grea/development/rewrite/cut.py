"""Remove the transitional layer of an exported project in one step, as a manifest describes.

Once native services and a native startup exist, the source package, its adapters and its wiring go together.
The manifest names what goes (`delete`: paths or globs relative to the project, folders recursively), what
stays inside those folders (`keep`), the assemblies that take over kept code (`assemblies`: asmdef fields plus
`folder`), and the old assembly names whose references move to them (`retarget`). Each deleted file's .meta
goes with it, and folders left empty go with theirs.

Scenes and prefabs bind scripts by the .meta GUID, so before deleting, every deleted script's GUID is looked up
in the given asset folders; a script still used by an asset stops the cut unless it is listed in
`allowReferenced`. Moving kept scripts to another assembly keeps their .meta files, so assets stay bound.
Afterwards every .asmref pointing at a retargeted assembly (by name or GUID) points at its successor, every
.asmdef reference follows, and references to assemblies that no longer exist are reported.
"""
import fnmatch
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path

from grea.kernel.errors import fail

GUID = re.compile(r'^guid:\s*([0-9a-f]{32})\s*$', re.M)
SCRIPT = re.compile(rb'm_Script: \{fileID: 11500000, guid: ([0-9a-f]{32})')
ASSET_SUFFIXES = ('.prefab', '.unity', '.asset')


def _guid(path):
    meta = Path(str(path) + '.meta')
    if not meta.is_file():
        return None
    match = GUID.search(meta.read_text(encoding='utf-8', errors='replace'))
    return match[1] if match else None


def _walk(root):
    # Paths here are inside Assets/ or a deleted folder, where a folder named like Unity's own (Library) is content.
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != '.git']
        for name in names:
            yield Path(folder, name)


def _expand(project, patterns):
    found = set()
    for pattern in patterns:
        matches = list(project.glob(pattern)) if any(c in pattern for c in '*?[') else [project / pattern]
        for match in matches:
            if match.is_dir():
                found.update(p for p in _walk(match))
                found.update(Path(folder) for folder, _, _ in os.walk(match))
            elif match.is_file():
                found.add(match)
    return found


def _asset_uses(roots, guids):
    uses = Counter()
    for root in roots:
        for path in _walk(root):
            if path.suffix in ASSET_SUFFIXES:
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                for match in SCRIPT.finditer(data):
                    guid = match.group(1).decode()
                    if guid in guids:
                        uses[guid] += 1
    return uses


def _lines(path):
    try:
        return path.read_text(encoding='utf-8-sig', errors='replace').count('\n')
    except OSError:
        return 0


def _meta_text(guid):
    return f'fileFormatVersion: 2\nguid: {guid}\nAssemblyDefinitionImporter:\n  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n'


def _json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


def apply(project, manifest, assets=(), dry_run=False, report_path=None, depth=5):
    project = Path(project).resolve()
    spec = _json(Path(manifest)) if not isinstance(manifest, dict) else manifest
    if spec is None:
        fail('REWRITE_CUT_MANIFEST', str(manifest), 'Manifest is not readable JSON')
    targets = _expand(project, spec.get('delete', []))
    kept = {project / k for k in spec.get('keep', [])}
    missing_keep = sorted(k.relative_to(project).as_posix() for k in kept if not k.is_file())
    if missing_keep:
        fail('REWRITE_CUT_KEEP', ', '.join(missing_keep), 'Kept files must exist')
    protected = set()
    for k in kept:
        protected.update({k, Path(str(k) + '.meta')})
        protected.update(k.parents)
        protected.update(Path(str(p) + '.meta') for p in k.parents)
    targets = {t for t in targets if t not in protected}
    for t in list(targets):
        meta = Path(str(t) + '.meta')
        if meta.exists() and meta not in protected:
            targets.add(meta)
    files = sorted(t for t in targets if t.is_file())
    folders = sorted((t for t in targets if t.is_dir()), key=lambda p: -len(p.parts))
    scripts = {p: _guid(p) for p in files if p.suffix == '.cs'}
    allowed = {project / a for a in spec.get('allowReferenced', [])}
    uses = _asset_uses([Path(a) for a in assets], {g for g in scripts.values() if g}) if assets else Counter()
    referenced = [dict(path=p.relative_to(project).as_posix(), uses=uses[g]) for p, g in scripts.items()
                  if g and uses[g] and p not in allowed]
    if referenced:
        fail('REWRITE_CUT_REFERENCED', json.dumps(referenced[:20]),
             'Assets still use these scripts; keep them or list them in allowReferenced')
    deleted_assemblies = {}
    for path in files:
        if path.suffix == '.asmdef':
            data = _json(path) or {}
            name = data.get('name') or path.stem
            deleted_assemblies[name] = name
            guid = _guid(path)
            if guid:
                deleted_assemblies['GUID:' + guid] = name
    removed_lines = Counter()
    for path in scripts:
        removed_lines['/'.join(path.relative_to(project).parts[:depth])] += _lines(path)

    created = []
    for assembly in spec.get('assemblies', []):
        folder = project / assembly['folder']
        definition = {k: v for k, v in assembly.items() if k != 'folder'}
        path = folder / (definition['name'] + '.asmdef')
        created.append(path.relative_to(project).as_posix())
        if not dry_run:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(definition, indent=4) + '\n', encoding='utf-8', newline="\n")
            meta = Path(str(path) + '.meta')
            if not meta.exists():
                meta.write_text(_meta_text(hashlib.md5(f'grea-rewrite-cut/{definition["name"]}'.encode()).hexdigest()),
                                encoding='utf-8', newline="\n")
            folder_meta = Path(str(folder) + '.meta')
            if not folder_meta.exists():
                guid = hashlib.md5(f'grea-rewrite-cut/folder/{assembly["folder"]}'.encode()).hexdigest()
                folder_meta.write_text(f'fileFormatVersion: 2\nguid: {guid}\nfolderAsset: yes\nDefaultImporter:\n'
                                       f'  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n',
                                       encoding='utf-8', newline="\n")

    if not dry_run:
        for path in files:
            path.unlink()
        # Deleted folders, then each ancestor the deletion left empty, down to the top folder.
        pending = sorted(set(folders) | {p.parent for p in files}, key=lambda p: -len(p.parts))
        while pending:
            folder = pending.pop(0)
            if folder in (project, project / 'Assets', project / 'Packages') or project not in folder.parents:
                continue
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                meta = Path(str(folder) + '.meta')
                if meta.exists():
                    meta.unlink()
                if folder.parent not in pending:
                    pending.append(folder.parent)
                    pending.sort(key=lambda p: -len(p.parts))

    retarget = dict(spec.get('retarget', {}))
    definitions = {}
    for root in ('Assets', 'Packages'):
        for path in sorted((project / root).rglob('*.asmdef')) if (project / root).is_dir() else []:
            if dry_run and path in targets:
                continue
            data = _json(path) or {}
            if data.get('name'):
                definitions[data['name']] = (path, data, _guid(path))
    by_guid = {g: n for n, (_, _, g) in definitions.items() if g}

    asmrefs, asmdefs, dangling = [], [], []
    for path in sorted((project / 'Assets').rglob('*.asmref')):
        if dry_run and path in targets:
            continue
        data = _json(path) or {}
        ref = data.get('reference', '')
        name = deleted_assemblies.get(ref, ref)
        if name in retarget:
            data['reference'] = retarget[name]
            asmrefs.append(dict(path=path.relative_to(project).as_posix(), old=ref, new=retarget[name]))
            if not dry_run:
                path.write_text(json.dumps(data, indent=4) + '\n', encoding='utf-8', newline="\n")
        elif name in deleted_assemblies.values():
            dangling.append(dict(path=path.relative_to(project).as_posix(), reference=name))
    for name, (path, data, _) in sorted(definitions.items()):
        if dry_run and path in targets:
            continue
        refs = data.get('references', [])
        new_refs, changed = [], False
        for ref in refs:
            resolved = by_guid.get(ref[5:], ref) if ref.startswith('GUID:') else ref
            resolved = deleted_assemblies.get(ref, resolved)
            if resolved in retarget:
                ref, changed = retarget[resolved], True
            elif resolved in deleted_assemblies.values():
                dangling.append(dict(path=path.relative_to(project).as_posix(), reference=resolved))
            if ref not in new_refs:
                new_refs.append(ref)
            else:
                changed = True
        if changed:
            asmdefs.append(dict(path=path.relative_to(project).as_posix(), references=new_refs))
            if not dry_run:
                data['references'] = new_refs
                path.write_text(json.dumps(data, indent=4) + '\n', encoding='utf-8', newline="\n")

    summary = dict(project=str(project), dryRun=dry_run, deletedFiles=len(files),
                   deletedScripts=len(scripts), deletedLines=sum(removed_lines.values()),
                   deletedByFolder=[dict(folder=f, lines=n) for f, n in removed_lines.most_common()],
                   allowedReferenced=[dict(path=p.relative_to(project).as_posix(), uses=uses[scripts[p]])
                                      for p in allowed if p in scripts and scripts[p] and uses[scripts[p]]],
                   createdAssemblies=created, retargetedAsmrefs=asmrefs, changedAsmdefs=asmdefs,
                   danglingReferences=dangling, kept=sorted(k.relative_to(project).as_posix() for k in kept))
    summary['status'] = 'ok' if not dangling else 'dangling'
    if report_path:
        Path(report_path).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
        summary['report'] = str(report_path)
    summary['deletedByFolder'] = summary['deletedByFolder'][:40]
    summary['retargetedAsmrefs'] = len(asmrefs)
    return summary
