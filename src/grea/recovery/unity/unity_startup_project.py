"""Attach reviewed startup call sites and a generated loader to an owned independent candidate."""
from pathlib import PurePosixPath
import shutil

from grea.recovery.io import inside, load, safe, write_json
from grea.recovery.providers.assetripper import fingerprint
from grea.recovery.unity.unity_editable_bindings import pin_missing_metadata
from grea.recovery.unity.unity_native import owned
from grea.recovery.unity.unity_resource_replay import MAX_BUNDLE, digest, indexed, pinned


def project_inputs(base, spec):
    parent = safe(base/spec['path'])
    seal, files = owned(parent)
    if seal != digest(spec['manifestSha256']):
        raise ValueError('Frozen project manifest changed')
    old = {f['path']:f for f in files}
    assets = indexed(spec['files'], 'target', 1000)
    for target, row in assets.items():
        path = PurePosixPath(target)
        if (path.is_absolute() or not path.parts or path.parts[0] != 'Assets' or '..' in path.parts
                or path.as_posix() != target or '\\' in target or len(path.parts) < 2):
            raise ValueError('Expected canonical path under Assets')
        previous = old.get(target, {}).get('sha256')
        if row['previousSha256'] != previous or (previous and path.suffix == '.meta'):
            raise ValueError('Caller preimage or existing Unity metadata differs: ' + target)
        pinned(safe(base/row['path']), row['sha256'], MAX_BUNDLE)
    return parent, seal, old, assets


def attach(inputs, base, generated, out, request_sha):
    parent, seal, old, assets = inputs
    work = out/'StagedProject'
    shutil.copytree(parent, work)
    if owned(work)[0] != seal:
        raise ValueError('Frozen project changed during snapshot')
    for src in sorted(p for p in generated.rglob('*') if p.is_file()):
        relative = 'Assets/' + src.relative_to(generated).as_posix()
        dest = inside(work, relative)
        if relative in assets or (dest.exists() and dest.read_bytes() != src.read_bytes()):
            raise ValueError('Generated loader collides with project path: ' + relative)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    for target, row in assets.items():
        dest = inside(work, target)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(pinned(safe(base/row['path']), row['sha256'], MAX_BUNDLE))
    pin_missing_metadata(work, [])
    manifest = work/'recovery-manifest.json'
    prior = load(manifest.read_bytes(), max_nodes=8_000_000)
    inventory = []
    for src in sorted(p for p in work.rglob('*') if p.is_file() and p != manifest):
        relative = src.relative_to(work).as_posix()
        h = fingerprint(src)
        if relative in old and relative not in assets and old[relative]['sha256'] != h:
            raise ValueError('Unexpected frozen asset change: ' + relative)
        inventory.append(dict(old.get(relative, {}), path=relative, bytes=src.stat().st_size, sha256=h))
    derivation = dict(operation='prepare-unity-startup-loader', parentManifestSha256=seal, requestSha256=request_sha)
    write_json(manifest, dict(prior, files=inventory, derivation=derivation))
    result_sha, _ = owned(work)
    project = out/'UnityProject'
    work.rename(project)
    return dict(project=str(project), manifestSha256=result_sha, parentManifestSha256=seal, reviewedFiles=len(assets))
