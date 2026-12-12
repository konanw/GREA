"""Replace exported runtime components that still need the source runtime with GREA's native versions.

A GREA export attaches a few of its own components to prefabs. Most already run on Unity alone; the animation
component still hands timing and state to the source runtime's JS playback. Once the host is removed, this step
rewrites such a component's source file in the project with a native implementation: same class, namespace and
serialized fields, so the script's .meta GUID and every prefab's data stay valid. Helper files the native version
needs are added beside it with deterministic .meta GUIDs.

The source engine family (2.x or 3.x) is read from the export's startup (`CreatorAnimationPlayback.Open("38")`)
and baked into the native file. Uses of host-only members (Open, Advance, ClipView, Attach, Source) are listed:
they belong to code the cut removes, or must be rewritten against the native API. Apply this with the cut.
"""
import hashlib
import json
import os
import re
from importlib.resources import files
from pathlib import Path

from grea.kernel.errors import fail

SKIP_DIRS = {'Library', 'Temp', 'Logs', 'obj', '.git', 'GreaRewrite'}

REPLACEMENTS = [
    dict(cls='CreatorAnimationPlayback', template='NativeAnimationPlayback.cs', helpers=['CreatorAnimationStates.cs'],
         family=re.compile(r'CreatorAnimationPlayback\.Open\("(\d+)"\)'),
         host_members=re.compile(r'\.(Open|Advance|ClipView|Attach)\(|\.Source\b'))]


def _template(name):
    return files('grea.development').joinpath('targets', name).read_text(encoding='utf-8')


def _sources(root):
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            if name.endswith('.cs'):
                yield Path(folder, name)


def _read(path):
    try:
        return path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError):
        return ''


def _meta(name):
    guid = hashlib.md5(f'grea-native-runtime/{name}'.encode()).hexdigest()
    return (f'fileFormatVersion: 2\nguid: {guid}\nMonoImporter:\n  externalObjects: {{}}\n  serializedVersion: 2\n'
            f'  defaultReferences: []\n  executionOrder: 0\n  icon: {{instanceID: 0}}\n  userData: \n'
            f'  assetBundleName: \n  assetBundleVariant: \n')


def install(project, roots=('Assets',), dry_run=False, report_path=None):
    project = Path(project).resolve()
    texts = {}
    for root in roots:
        base = project / root
        if not base.is_dir():
            fail('NATIVE_RUNTIME_ROOT', str(base), 'Source folder not found')
        for path in _sources(base):
            texts[path] = _read(path)
    summary = dict(project=str(project), dryRun=dry_run, replaced=[], unchanged=[], missing=[], helpersAdded=[],
                   hostMemberUses=[])
    for spec in REPLACEMENTS:
        declaration = re.compile(rf'\b(?:class|struct)\s+{spec["cls"]}\b')
        owners = [p for p, t in texts.items() if declaration.search(t)]
        if not owners:
            summary['missing'].append(spec['cls'])
            continue
        if len(owners) > 1:
            fail('NATIVE_RUNTIME_AMBIGUOUS', spec['cls'], 'Declared in ' + ', '.join(str(p) for p in owners))
        owner = owners[0]
        current = texts[owner]
        family = next((m.group(1) for t in texts.values() for m in [spec['family'].search(t)] if m), None)
        text = _template(spec['template'])
        namespace = re.search(r'^\s*namespace\s+([\w.]+)', current, re.M)
        if namespace and namespace.group(1) != 'Grea':
            text = re.sub(r'^namespace Grea$', f'namespace {namespace.group(1)}', text, count=1, flags=re.M)
        if family and family.startswith('3'):
            text = text.replace('public static bool Creator3;', 'public static bool Creator3 = true;', 1)
        entry = dict(cls=spec['cls'], path=owner.relative_to(project).as_posix(), family=family)
        if current.replace('\r\n', '\n') == text:
            summary['unchanged'].append(entry)
        else:
            summary['replaced'].append(entry)
            if not dry_run:
                owner.write_text(text, encoding='utf-8', newline="\n")
        for helper in spec['helpers']:
            helper_cls = Path(helper).stem
            helper_text = _template(helper)
            if namespace and namespace.group(1) != 'Grea':
                helper_text = re.sub(r'^namespace Grea$', f'namespace {namespace.group(1)}', helper_text, count=1, flags=re.M)
            existing = [p for p, t in texts.items() if re.search(rf'\b(?:class|struct)\s+{helper_cls}\b', t)]
            target = existing[0] if existing else owner.parent / helper
            if existing and texts[target].replace('\r\n', '\n') == helper_text:
                continue
            summary['helpersAdded'].append(target.relative_to(project).as_posix())
            if not dry_run:
                target.write_text(helper_text, encoding='utf-8', newline="\n")
                meta = target.with_name(target.name + '.meta')
                if not meta.exists():
                    meta.write_text(_meta(helper), encoding='utf-8', newline="\n")
        for path, t in sorted(texts.items()):
            if path == owner:
                continue
            for number, line in enumerate(t.splitlines(), 1):
                if spec['cls'] in line and spec['host_members'].search(line):
                    summary['hostMemberUses'].append(dict(cls=spec['cls'], path=path.relative_to(project).as_posix(),
                                                          line=number, text=line.strip()[:200]))
    summary['status'] = 'ok' if not summary['missing'] else 'partial'
    if report_path:
        Path(report_path).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8', newline="\n")
        summary['report'] = str(report_path)
    summary['hostMemberUseCount'] = len(summary['hostMemberUses'])
    summary['hostMemberUses'] = summary['hostMemberUses'][:30]
    return summary
