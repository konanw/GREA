"""Rebuild editable ShaderLab files for serialized Shader assets, keeping their GUIDs.

Each text-serialized Shader (class 48) under ``--assets`` is rebuilt from its own
GLES programs. A copy that kept only the parsed form borrows programs from a
pinned AssetBundle Shader whose authored form is identical; name matches alone
are never accepted. Unrebuilt shaders are listed with the reason.
"""
import json
import re
from pathlib import Path

from grea.common import hash_file
from grea.kernel.io import new_output, safe
from grea.recovery.unity import unity_serialized_shader as serialized
from grea.recovery.unity.unity_shader_export import rebuild_program, shader_meta
from grea.recovery.unity.unity_source_formats import load as load_unity_source

HEADER = re.compile(rb'^--- !u!48 &', re.M)
META_FIELDS = ('assetBundleName', 'assetBundleVariant')
GPU_NAMES = {4: 'gles3', 5: 'gles2'}
INSTALLER = Path(__file__).with_name('InstallShaders.py.txt')


def _meta(path):
    text = path.read_text(encoding='utf-8')
    guid = re.search(r'^guid: ([0-9a-f]{32})\s*$', text, re.M)
    if not guid:
        raise ValueError(f'Missing GUID in {path.name}')
    fields = {k: (re.search(rf'^  {k}: ?(.*)$', text, re.M) or [None, ''])[1].strip() for k in META_FIELDS}
    return guid[1], fields


def _bundle_shaders(paths):
    """Index Shader objects with programs in pinned bundles by authored-form identity."""
    if not paths:
        return {}, []
    import UnityPy

    index, bundles = {}, []
    for path in paths:
        path = safe(path)
        digest = hash_file(path)['sha256']
        bundles.append(dict(path=str(path), sha256=digest))
        for obj in load_unity_source(str(path)).objects:
            if obj.type.name != 'Shader':
                continue
            form, blob = serialized.from_bundle_object(obj)
            if not serialized.program_platforms(form, blob):
                continue
            index.setdefault(serialized.form_identity(form), []).append(
                dict(form=form, blob=blob, source=dict(kind='bundle', sha256=digest, pathId=str(obj.path_id))))
    return index, bundles


def rebuild(args):
    root = safe(args.assets)
    if not root.is_dir():
        raise ValueError('--assets must be a directory')
    out = new_output(args.output, [root])
    index, bundles = _bundle_shaders(args.bundle or [])
    entries, skipped = [], 0
    for asset in sorted(root.rglob('*.asset')):
        if asset.is_symlink():
            raise ValueError(f'Symbolic link not accepted: {asset}')
        with asset.open('rb') as handle:
            if not HEADER.search(handle.read(256)):
                skipped += 1
                continue
        relative = asset.relative_to(root).as_posix()
        meta = asset.with_name(asset.name + '.meta')
        entry = dict(asset=relative, assetSha256=hash_file(asset)['sha256'])
        entries.append(entry)
        try:
            guid, fields = _meta(meta)
            entry.update(guid=guid, metaSha256=hash_file(meta)['sha256'])
            form, blob = serialized.from_text_asset(asset)
            entry.update(name=form['m_Name'], formIdentity=serialized.form_identity(form))
        except (OSError, ValueError, KeyError) as error:
            entry.update(status='failed', reason=f'unreadable-serialized-shader: {error}')
            continue
        candidates = []
        if serialized.program_platforms(form, blob):
            candidates.append(dict(form=form, blob=blob, source=dict(kind='asset')))
        candidates += index.get(entry['formIdentity'], [])
        if not candidates:
            entry.update(status='failed', reason='programs-missing: no GLES program in the asset and '
                         'no pinned bundle Shader with an identical authored form')
            continue
        attempts = []
        for candidate in candidates:
            try:
                programs, code, counts = rebuild_program(candidate['form'], candidate['blob'])
            except (ValueError, KeyError, IndexError) as error:  # KeyError: program absent from source table
                attempts.append(dict(source=candidate['source'], error=str(error)))
                continue
            target = out / Path(relative).with_suffix('.shader')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(code, newline="\n")
            target.with_name(target.name + '.meta').write_text(shader_meta(guid, fields), newline="\n")
            serialized.write_source(candidate['form'], programs, out / 'sources' / guid)
            entry.update(status='rebuilt', shader=target.relative_to(out).as_posix(),
                         shaderSha256=hash_file(target)['sha256'], programSource=candidate['source'],
                         sourcePrograms={GPU_NAMES[g]: len(c) for g, c in programs.items()}, variantsPerPass=counts,
                         variants=sum(counts))
            break
        else:
            entry.update(status='failed', reason='reconstruction-failed: ' + '; '.join(
                a['error'] for a in attempts))
        if attempts:
            entry['rejectedSources'] = attempts
    installer = out / 'install_shaders.py'
    installer.write_text(INSTALLER.read_text(), newline="\n")
    counts = {s: sum(e['status'] == s for e in entries) for s in ('rebuilt', 'failed')}
    report = dict(schemaVersion=1, assets=str(root), bundles=bundles, counts=counts,
                  otherSerializedAssetsSkipped=skipped, shaders=entries,
                  installer=dict(path=installer.name, sha256=hash_file(installer)['sha256']),
                  nativeCompilation='not_run',
                  limitation='GLES2/GLES3 combined non-instanced programs; compile and build in the target '
                             'Editor before adoption.')
    (out / 'shaders.json').write_text(json.dumps(report, indent=1, ensure_ascii=False), newline="\n")
    status = 'ok' if not counts['failed'] else 'partial'
    return dict(status=status, output=str(out), counts=counts, report=str(out / 'shaders.json'))
