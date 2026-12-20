"""Import recovered Spine closures with GREA's Spine 4.3 runtime (spine-csharp / spine-unity 4.3).

Spine 4.3 is GREA's Spine standard.  Each recovered 3.8 skeleton is upgraded to 4.3 JSON with the clean-room
converter (``asset spine-upgrade``'s writer), the 4.3 runtime packages are embedded into the project from the
manifest-verified provider, and a ``.creatorspine`` descriptor per skeleton is imported by GREA's own importer
into a SkeletonDataAsset with deterministic identity.

The provider is ``GREA_SPINE43_RUNTIME`` or ``.private/providers/spine/Spine43`` in the nearest checkout above
this file (a worktree sits inside the repository that holds it).  It is never committed: it holds the upstream
UPM packages at a pinned commit and a ``manifest.json`` with the SHA-256 of every file.

Closure files keep names spine-unity does not auto-import (its postprocessor would otherwise read the 3.8 data
and generate its own assets): the 3.8 source stays as ``.skel38.bytes``/``.json38.bytes``, the atlas as
``.atlas.bytes`` and the upgraded skeleton is ``.spine43.bytes``.
"""
import hashlib
import json
import os
import shutil
from pathlib import Path

from grea.recovery.io import sha
from grea.recovery.layout.standard import find_analysis
from grea.recovery.targets.unity import generated_meta

TARGETS = Path(__file__).parents[1] / 'targets'
PROVIDER = Path('.private/providers/spine/Spine43')
PACKAGES = ('com.esotericsoftware.spine.spine-csharp', 'com.esotericsoftware.spine.spine-unity')
DESCRIPTOR_INDEX = 'Assets/Game/Editor/Conversion/spine-descriptors.json'
UPGRADED_SUFFIX = '.spine43.bytes'
RUNTIME_FILES = ('CreatorSpinePlayback.cs', 'CreatorSpine43Driver.cs', 'CreatorSpine43DataAsset.cs', 'CreatorSpine43FrameCache.cs',
                 'CreatorSkeletonMesh.cs')
EDITOR_FILES = ('CreatorSpine43Importer.cs', 'NativeSpineControls.cs')


def provider():
    """The Spine 4.3 runtime provider directory, or None when absent."""
    configured = os.environ.get('GREA_SPINE43_RUNTIME')
    if configured:
        return Path(configured)
    for root in Path(__file__).resolve().parents[4:]:
        if (root / PROVIDER / 'manifest.json').is_file():
            return root / PROVIDER
    return None


def verified(root):
    """Read the provider manifest and check every listed file; return the manifest."""
    manifest = json.loads((root / 'manifest.json').read_bytes())
    if not str(manifest.get('sourceVersion', '')).startswith('4.3'):
        raise ValueError('Spine runtime provider does not declare Spine 4.3')
    for name in PACKAGES:
        if name not in manifest.get('packages', {}):
            raise ValueError('Spine runtime provider lacks package ' + name)
    for rel, digest in manifest['files'].items():
        path = root / rel
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('Spine runtime provider differs from its manifest: ' + rel)
    return manifest


def embed(project, root, manifest):
    """Copy the verified packages into the project as embedded UPM packages."""
    for name, package in manifest['packages'].items():
        source = root / package['path']
        target = project / 'Packages' / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)
    package_manifest = project / 'Packages/manifest.json'
    if package_manifest.is_file():
        packages = json.loads(package_manifest.read_bytes())
        dependencies = packages.setdefault('dependencies', {})
        for name in ('imageconversion', 'jsonserialize', 'physics2d', 'animation'):
            dependencies.setdefault('com.unity.modules.' + name, '1.0.0')
        package_manifest.write_text(json.dumps(packages, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')


def upgrade_skeleton(project, record):
    """Write the 4.3 JSON for one recovered 3.8 skeleton; return its project path."""
    from grea.recovery.assets.spine_format import binary38, json38
    from grea.recovery.assets.spine_format.json43 import convert
    source = Path(record['skeletonPath'])
    raw = (project / source).read_bytes()
    kind = record.get('skeletonSource')
    if kind == 'native-binary':
        skeleton = binary38.read_skeleton(raw)
    elif kind == 'inline-json':
        skeleton = json38.read_skeleton(json.loads(raw))
    else:
        raise ValueError(f"Unknown 3.8 skeleton source {kind!r}: {record['sourceId']}")
    data = convert(skeleton)
    target = source.parent / (source.name.split('.', 1)[0] + UPGRADED_SUFFIX)
    (project / target).write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False),
                                  encoding='utf-8', newline='\n')
    generated_meta(project / target, 'spine43-skeleton', target.as_posix())
    return target


def install(project, *, receipt=None):
    """Install the 4.3 runtime and one descriptor per recovered 3.8 skeleton; return sourceId -> descriptor path."""
    report = find_analysis(project, 'spine-closures.json')
    if not report.is_file():
        return {}
    skeletons = [r for r in json.loads(report.read_bytes())['skeletons'] if r.get('status') == 'closure_recovered'
                 and str(r.get('skeletonVersion', '')).startswith('3.8')]
    if not skeletons:
        return {}
    if receipt is not None:
        receipt.update(closures=len(skeletons))
    root = provider()
    if root is None or not (root / 'manifest.json').is_file():
        if os.environ.get('GREA_SPINE43_RUNTIME'):
            raise ValueError('Missing configured Spine 4.3 runtime manifest')
        if receipt is not None:
            receipt.update(status='provider_missing', configuration='GREA_SPINE43_RUNTIME',
                           pending=[s['sourceId'] for s in skeletons])
        return {}
    manifest = verified(root)
    embed(project, root, manifest)
    editor = project / 'Assets/Game/Editor/Conversion'
    editor.mkdir(parents=True, exist_ok=True)
    for name in EDITOR_FILES:
        (editor / name).write_bytes((TARGETS / name).read_bytes())
    runtime = project / 'Assets/Game/Scripts/Domain'
    runtime.mkdir(parents=True, exist_ok=True)
    for name in RUNTIME_FILES:
        (runtime / name).write_bytes((TARGETS / name).read_bytes())
    paths, failures = {}, []
    for s in skeletons:
        try:
            upgraded = upgrade_skeleton(project, s)
        except (ValueError, KeyError, IndexError) as error:
            failures.append(dict(sourceId=s['sourceId'], reason=f'{type(error).__name__}: {error}'))
            continue
        binary = Path(s['skeletonPath'])
        dest = binary.parent / (binary.name.split('.', 1)[0] + '.creatorspine')
        atlas = Path(s['atlasPath'])
        pages = [(atlas.parent / d['targetPage']).as_posix() for d in s['dependencies']]
        (project / dest).write_text(json.dumps(dict(skeleton=upgraded.as_posix(), atlas=atlas.as_posix(), pages=pages),
                                               ensure_ascii=False, separators=(',', ':')), newline='\n')
        generated_meta(project / dest, 'spine-descriptor', dest.as_posix())
        paths[s['sourceId']] = dest.as_posix()
    index = project / DESCRIPTOR_INDEX
    index.write_text(json.dumps(dict(schemaVersion=1, runtime='spine-unity ' + manifest['packages'][PACKAGES[1]]['version'],
                                     descriptors=[dict(sourceId=k, path=v) for k, v in sorted(paths.items())]),
                                ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='\n')
    if receipt is not None:
        receipt.update(status='descriptor_generated', providerManifestSha256=sha((root / 'manifest.json').read_bytes()),
                       sourceVersion=manifest['sourceVersion'], runtime={k: v['version'] for k, v in manifest['packages'].items()},
                       descriptors=len(paths), upgradeFailures=failures)
    return paths
