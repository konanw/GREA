"""Give fields that the source Unity version did not have the value Unity itself assigns on upgrade.

The project exporter converts every object to the target Unity layout and writes 0 into each field the
source layout lacks. It also writes the target serializedVersion, so the Editor takes that 0 as authored
and never applies its own default: trails stop tiling, 2D colliders stop reporting contacts.

FIELDS was measured, not transcribed: files in the 2019.4.40, 2020.3.48, 2021.3.30 and 2022.3.62 layouts
were loaded and saved by Unity 6000.6.2f1. A row exists only when every source version that lacks the field
gives the same nonzero value. Renamed fields (Rigidbody damping, PhysicsMaterial friction), references,
packed arrays and fields whose upgraded value is 0 (m_ApplyActiveColorSpace) are deliberately absent.
"""
from collections import Counter
import re

from grea.recovery.io import inside, new_output, read, safe, sha, write_json
from grea.recovery.sources.compiled import fail

CLASS_IDS = {
    'ArticulationBody': 171741748, 'BillboardRenderer': 227, 'BoxCollider2D': 61, 'Camera': 20,
    'CapsuleCollider2D': 70, 'CircleCollider2D': 58, 'CompositeCollider2D': 66, 'CustomCollider2D': 893571522,
    'DistanceJoint2D': 232, 'EdgeCollider2D': 68, 'FixedJoint2D': 255, 'FrictionJoint2D': 256, 'HingeJoint2D': 233,
    'Light': 108, 'LineRenderer': 120, 'Mesh': 43, 'MeshRenderer': 23, 'ParticleSystem': 198,
    'ParticleSystemRenderer': 199, 'PhysicsMaterial2D': 62, 'PolygonCollider2D': 60, 'RelativeJoint2D': 254,
    'RenderTexture': 84, 'Rigidbody': 54, 'SkinnedMeshRenderer': 137, 'SliderJoint2D': 234, 'SpringJoint2D': 231,
    'SpriteMask': 331, 'SpriteRenderer': 212, 'SpriteShapeRenderer': 1971053207, 'TargetJoint2D': 257,
    'Terrain': 218, 'TerrainLayer': 1953259897, 'TilemapCollider2D': 19719996, 'TilemapRenderer': 483693784,
    'TrailRenderer': 96, 'VFXRenderer': 73398921, 'VideoPlayer': 328, 'VisualEffect': 2083052967,
    'WheelJoint2D': 235,
}
_RENDERERS = ('BillboardRenderer', 'LineRenderer', 'MeshRenderer', 'ParticleSystemRenderer', 'SkinnedMeshRenderer',
              'SpriteMask', 'SpriteRenderer', 'SpriteShapeRenderer', 'TilemapRenderer', 'TrailRenderer',
              'VFXRenderer')
_COLLIDERS_2D = ('BoxCollider2D', 'CapsuleCollider2D', 'CircleCollider2D', 'CompositeCollider2D',
                 'CustomCollider2D', 'EdgeCollider2D', 'PolygonCollider2D', 'TilemapCollider2D')
_JOINTS_2D = ('DistanceJoint2D', 'FixedJoint2D', 'FrictionJoint2D', 'HingeJoint2D', 'RelativeJoint2D',
              'SliderJoint2D', 'SpringJoint2D', 'TargetJoint2D', 'WheelJoint2D')
# (classes, field path, first layout version with the field, value Unity gives an older file)
FIELDS = (
    (('ArticulationBody', 'Rigidbody'), 'm_ImplicitCom', '2022.2.0a13', '1'),
    (('ArticulationBody', 'Rigidbody'), 'm_ImplicitTensor', '2022.2.0a13', '1'),
    (('ArticulationBody', 'Rigidbody'), 'm_InertiaRotation', '2022.2.0a13', '{x: 0, y: 0, z: 0, w: 1}'),
    (('ArticulationBody', 'Rigidbody'), 'm_InertiaTensor', '2022.2.0a13', '{x: 1, y: 1, z: 1}'),
    (_RENDERERS, 'm_ForceMeshLod', '6000.2.0a8', '-1'),
    (_RENDERERS, 'm_RayTracingAccelStructBuildFlags', '2023.2.0a13', '1'),
    (_RENDERERS, 'm_SmallMeshCulling', '2023.3.0a16', '1'),
    (_COLLIDERS_2D, 'm_CallbackLayers.m_Bits', '2022.2.0a13', '4294967295'),
    (_COLLIDERS_2D, 'm_ContactCaptureLayers.m_Bits', '2022.2.0a13', '4294967295'),
    (_COLLIDERS_2D, 'm_ForceReceiveLayers.m_Bits', '2022.2.0a13', '4294967295'),
    (_COLLIDERS_2D, 'm_ForceSendLayers.m_Bits', '2022.2.0a13', '4294967295'),
    (('Camera',), 'm_Aperture', '2022.2.0a13', '16'),
    (('Camera',), 'm_BarrelClipping', '2022.2.0a13', '0.25'),
    (('Camera',), 'm_BladeCount', '2022.2.0a13', '5'),
    (('Camera',), 'm_Curvature', '2022.2.0a13', '{x: 2, y: 11}'),
    (('Camera',), 'm_FocusDistance', '2022.2.0a13', '10'),
    (('Camera',), 'm_Iso', '2022.2.0a13', '200'),
    (('Camera',), 'm_ShutterSpeed', '2022.2.0a13', '0.005'),
    (_JOINTS_2D, 'm_BreakAction', '2022.2.0a13', '3'),
    (('HingeJoint2D',), 'm_UseConnectedAnchor', '2023.1.0a19', '1'),
    (('Light',), 'm_EnableSpotReflector', '2023.3.0b5', '1'),
    (('Light',), 'm_LightUnit', '2023.3.0b5', '1'),
    (('Light',), 'm_LuxAtDistance', '2023.3.0b5', '1'),
    (('Light',), 'm_ShapeRadius', '6000.4.0a2', '0.025'),
    (('Light',), 'm_UseViewFrustumForShadowCasterCull', '2020.2.0a10', '1'),
    (('LineRenderer', 'TrailRenderer'), 'm_Parameters.colorGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('LineRenderer', 'TrailRenderer'), 'm_Parameters.textureScale', '2022.1.0a7', '{x: 1, y: 1}'),
    (('Mesh',), 'm_CookingOptions', '2022.1.0a15', '30'),
    (('Mesh',), 'm_MeshLodInfo.m_NumLevels', '6000.2.0a8', '1'),
    (('ParticleSystem',), 'ColorBySpeedModule.gradient.maxGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'ColorBySpeedModule.gradient.minGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'ColorModule.gradient.maxGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'ColorModule.gradient.minGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'CustomDataModule.color0.maxGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'CustomDataModule.color0.minGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'CustomDataModule.color1.maxGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'CustomDataModule.color1.minGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'InitialModule.startColor.maxGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'InitialModule.startColor.minGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'TrailModule.colorOverLifetime.maxGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'TrailModule.colorOverLifetime.minGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'TrailModule.colorOverTrail.maxGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'TrailModule.colorOverTrail.minGradient.m_ColorSpace', '2022.2.0a13', '-1'),
    (('ParticleSystem',), 'TrailModule.textureScale', '2022.1.0a7', '{x: 1, y: 1}'),
    (('ParticleSystemRenderer',), 'm_MeshWeighting', '2021.2.0a15', '1'),
    (('ParticleSystemRenderer',), 'm_MeshWeighting1', '2021.2.0a15', '1'),
    (('ParticleSystemRenderer',), 'm_MeshWeighting2', '2021.2.0a15', '1'),
    (('ParticleSystemRenderer',), 'm_MeshWeighting3', '2021.2.0a15', '1'),
    (('ParticleSystemRenderer',), 'm_RotateWithStretchDirection', '2020.1.0a3', '1'),
    (('PhysicsMaterial2D',), 'm_BounceCombine', '6000.0.14f1', '4'),
    (('PhysicsMaterial2D',), 'm_FrictionCombine', '6000.0.14f1', '1'),
    (('PolygonCollider2D',), 'm_UseDelaunayMesh', '2022.1.0a7', '1'),
    (('RenderTexture',), 'm_ShadowSamplingMode', '2021.2.0b4', '2'),
    (('Terrain',), 'm_EnableHeightmapLODFrustumCulling', '6000.0.76f1', '1'),
    (('Terrain',), 'm_EnableHeightmapRayTracing', '2022.2.0a16', '1'),
    (('Terrain',), 'm_TreeMotionVectorModeOverride', '2022.3.3f1', '3'),
    (('TerrainLayer',), 'm_SmoothnessSource', '2023.1.0a19', '1'),
    (('VideoPlayer',), 'm_TimeUpdateMode', '2022.2.0a16', '2'),
    (('VisualEffect',), 'm_AllowInstancing', '2022.2.0a16', '1'),
)

_VERSION = re.compile(r'(\d+)\.(\d+)\.(\d+)([abfp])(\d+)(?:c\d+)?')
_HEADER = re.compile(rb'^--- !u!(\d+) &-?\d+([^\r\n]*)\r?$', re.M)
_MAX_BYTES = 512 * 1024**2


def version_key(text):
    """Comparable form of a full Unity version, or None when it is absent or stripped."""
    match = _VERSION.fullmatch(text or '')
    if not match or match[1] == '0':
        return None
    return int(match[1]), int(match[2]), int(match[3]), 'abfp'.index(match[4]), int(match[5])


def rules(versions, fields=None):
    """{class id: {field path: (name, zero, value)}} for fields newer than every given source version.

    One unknown version disables the fill: without it a source 0 and a missing field look the same.
    """
    keys = [version_key(version) for version in versions]
    if not keys or None in keys:
        return {}
    newest, selected = max(keys), {}
    for classes, path, introduced, value in FIELDS:
        if newest >= version_key(introduced):
            continue
        zero = re.sub(r'-?[0-9.]+(?=[,}])', '0', value) if value.startswith('{') else '0'
        for name in classes:
            label = name + '.' + path
            if fields is None or label in fields:
                selected.setdefault(CLASS_IDS[name], {})[path] = (label, zero.encode(), value.encode())
    return selected


def _scanner(paths):
    leaves = sorted({path.rpartition('.')[2] for path in paths})
    zeros = sorted({row[1] for row in paths.values()})
    # Only mapping headers and candidate zero leaves are visited. Other lines cannot change a path.
    return re.compile(rb'^( +)(- )?(?:(\w+):|(' + b'|'.join(re.escape(leaf.encode()) for leaf in leaves) +
                      rb'): (' + b'|'.join(re.escape(zero) for zero in zeros) + rb'))\r?$', re.M)


def fill(raw, selected, scanners=None):
    """Return (bytes, Counter of filled fields). Nonzero and unlisted values stay byte-identical."""
    counts, pieces, cursor = Counter(), [], 0
    if not raw.startswith(b'%YAML'):
        return raw, counts
    scanners = {} if scanners is None else scanners
    heads = list(_HEADER.finditer(raw))
    for index, head in enumerate(heads):
        kind = int(head[1])
        paths = selected.get(kind)
        if not paths or head[2].strip() == b'stripped':
            continue
        scan = scanners.get(kind) or scanners.setdefault(kind, _scanner(paths))
        stack = []
        end = heads[index + 1].start() if index + 1 < len(heads) else len(raw)
        for match in scan.finditer(raw, head.end(), end):
            depth = len(match[1]) + (2 if match[2] else 0)
            while stack and stack[-1][0] >= depth:
                stack.pop()
            if match[3]:
                # A list item is not a plain struct, so nothing below it can equal a listed path.
                stack.append((depth, ('[].' if match[2] else '') + match[3].decode('utf-8', 'replace')))
                continue
            path = '.'.join([name for _, name in stack] + [match[4].decode()])
            row = paths.get(path)
            if match[2] or row is None or row[1] != match[5]:
                continue
            pieces.extend((raw[cursor:match.start(5)], row[2]))
            cursor = match.end(5)
            counts[row[0]] += 1
    if not counts:
        return raw, counts
    return b''.join((*pieces, raw[cursor:])), counts


def changes(root, selected):
    """Yield (path, original bytes, filled bytes, counts) for each YAML file under root that changes."""
    if not selected:
        return
    wanted = re.compile(rb'^--- !u!(?:' + b'|'.join(str(kind).encode() for kind in sorted(selected)) + rb') &', re.M)
    scanners = {}
    for path in sorted(root.rglob('*')):
        if path.suffix == '.meta' or path.is_symlink() or not path.is_file():
            continue
        with path.open('rb') as stream:
            if stream.read(5) != b'%YAML':
                continue
        raw = read(path, max_bytes=_MAX_BYTES)
        if wanted.search(raw):
            filled, counts = fill(raw, selected, scanners)
            if counts:
                yield path, raw, filled, counts


def fill_candidate(project, versions):
    """Fill an isolated conversion candidate in place, before any consumer records its hashes."""
    versions = sorted({version or '' for version in versions})
    known = bool(versions) and all(version_key(version) for version in versions)
    totals, files = Counter(), []
    for path, raw, filled, counts in changes(project / 'Assets', rules(versions)):
        path.write_bytes(filled)
        totals.update(counts)
        files.append(dict(path=path.relative_to(project).as_posix(), providerSha256=sha(raw), sha256=sha(filled),
                          fields=dict(sorted(counts.items()))))
    return dict(schemaVersion=1, status='applied' if known else 'skipped_unknown_source_version',
                sourceVersions=versions, fields=dict(sorted(totals.items())), files=files)


def plan(project, source_versions, out, *, folders=(), fields=()):
    """Write a reviewable overlay for a project converted before the fill existed. The project is only read."""
    project = safe(project)
    if not (project / 'Assets').is_dir():
        fail('UNITY_FIELD_DEFAULTS_PROJECT', str(project), 'Expected a Unity project with an Assets folder')
    unknown = [version for version in source_versions if not version_key(version)]
    if unknown or not source_versions:
        fail('UNITY_FIELD_DEFAULTS_VERSION', ','.join(unknown) or '$', 'Expected full source versions such as 2021.3.30f1')
    available = {row[0] for paths in rules(source_versions).values() for row in paths.values()}
    if set(fields) - available:
        fail('UNITY_FIELD_DEFAULTS_FIELD', ','.join(sorted(set(fields) - available)),
             'Not a field this command fills for the given source version')
    roots = []
    for folder in folders or ('Assets',):
        root = safe(inside(project, folder))
        if not root.is_dir() or not root.is_relative_to(project / 'Assets'):
            fail('UNITY_FIELD_DEFAULTS_FOLDER', folder, 'Expected an existing folder under Assets')
        roots.append(root)
    if any(a != b and a.is_relative_to(b) for a in roots for b in roots) or len(set(roots)) != len(roots):
        fail('UNITY_FIELD_DEFAULTS_FOLDER', '$', 'Selected folders overlap')
    out = new_output(out, [project])
    totals, rows = Counter(), []
    selected = rules(source_versions, set(fields) or None)
    for root in roots:
        for path, raw, filled, counts in changes(root, selected):
            relative = path.relative_to(project).as_posix()
            target = inside(out / 'Overlay', relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(filled)
            totals.update(counts)
            rows.append(dict(path=relative, beforeSha256=sha(raw), afterSha256=sha(filled), fields=dict(sorted(counts.items()))))
    write_json(out / 'plan.json', dict(
        schemaVersion=1, status='planned', projectWritten=False, sourceVersions=sorted(source_versions),
        fields=dict(sorted(totals.items())), files=rows,
        review='A 0 authored after conversion cannot be told apart from an exporter 0. Check such files before copying.'))
    return dict(status='planned', projectWritten=False, report=str(out / 'plan.json'), overlay=str(out / 'Overlay'),
                files=len(rows), fields=dict(sorted(totals.items())))
