"""Select Unity script destinations from registered source ownership and template responsibilities."""

from collections import defaultdict
import json
from pathlib import PurePosixPath

from grea.recovery.code.js.typed_decisions import identifier
from grea.recovery.io import encoded
from grea.recovery.targets.unity import guid

ROOT = 'Assets/Game/Scripts/'
from grea.recovery.prefab.static.prefab_static_carriers import NATIVE_ASSEMBLY, NATIVE_PREFIX  # noqa: E402
RECEIPT = 'Analysis/Code/script-layout.json'
SOURCE = 'GreaRecovery.SourcePackage'
DECISIONS = 'Grea.Domain.Decisions'
CALLBACKS = 'Grea.Gameplay.Callbacks'
# Delegate skeletons are analysis output. When explicitly emitted they stay beside the host they call into.
OPERATIONS = 'Grea.SourcePackage.Operations'
OPERATION_ROOT = ROOT + 'SourcePackage/Operations/'

# These are GREA's own templates. Their placement follows their concrete Unity/API responsibility.
TEMPLATES = {
    'Bootstrap': 'SourcePackageStartup',
    'Bootstrap/Lifecycle': 'SourceSceneLifecycle Creator24Scheduler Creator24Director',
    # A folder named Resources is a Unity Resources folder, whatever it holds.
    'Services/Content/Runtime': 'CreatorContent CreatorAssetIndex CreatorAssetPackages CreatorLoadedAssets CreatorNodePool CreatorNamedSpriteAtlas',
    'Services/Networking/Runtime': 'CreatorNetworkValues CreatorHttpRequests CreatorWebSockets',
    'Services/Platform/Runtime': 'CreatorSystem Creator24System CreatorLaunchLocation CreatorLocalStorage',
    'Services/Timing/Runtime': 'SourceComponentTimers',
    'Services/Audio/Runtime': 'Creator24AudioEngine',
    'Services/Input/Runtime': 'SourceEngineInput CreatorSystemInput Creator24KeyboardCodes',
    'Presentation/Input/Runtime': 'CreatorNodeInputEvents CreatorNodePointer',
    'Presentation/Animation/Runtime': 'NativeEulerAnimation CreatorAnimationPlayback CreatorAnimationCurves',
    'Presentation/Rendering/Runtime': 'CreatorRuntimeFrames CreatorRuntimeTexture CreatorRenderTextures Creator24Texture CreatorRenderOutput',
    'Presentation/SceneGraph/Runtime': 'SourceEngineNodes CreatorNodeScene CreatorNodeTransform Creator24NodeTransform CreatorNodeClone CreatorComponentEvents Creator24NodeHierarchy CreatorNodeHierarchy CreatorNodeEvents CreatorVectorMath',
    'Presentation/SceneGraph/Bindings': 'RecoveredSourceNode RecoveredSourceScene CreatorFieldSnapshots SourceComponentViews CreatorComponentTypes CreatorComponentState CreatorAuthored',
    'Presentation/UI/Bindings': 'CreatorWidget CreatorRichMarkup CreatorComponentVisuals CreatorComponentControls CreatorComponentMedia CreatorDrawing CreatorMaskShape CreatorCustomGraphic CreatorFrameImage CreatorSpriteMaterial',
    'Presentation/Camera/Bindings': 'CreatorCamera24 CreatorSubtreeCamera CreatorCanvasProjection',
    'Presentation/Spine/Bindings': 'CreatorSpineMaterial CreatorSpine43DataAsset CreatorSpine43Driver CreatorSpine43FrameCache CreatorSpinePlayback CreatorSkeletonMesh',
    'Gameplay/Physics/Bindings': 'Creator24CollisionManager',
}
TEMPLATE_FOLDERS = {name: folder for folder, names in TEMPLATES.items() for name in names.split()}


def template_path(path):
    p = PurePosixPath(path)
    if str(p.parent) not in (ROOT + 'Domain', ROOT + 'SourcePackage/Unity') or p.stem not in TEMPLATE_FOLDERS:
        return path
    return ROOT + TEMPLATE_FOLDERS[p.stem] + '/' + p.name


class Layout:
    def __init__(self, regions, source):
        self.owners = {}
        self.layers = {}
        self.shared = {}
        self.source = source
        for region in regions:
            if region.get('sourceFile') != source or not region.get('name'):
                continue
            name = identifier(region['name'])
            value = region.get('sourceEvidence', '')
            if region.get('layer') in (
                'Domain',
                'Gameplay',
                'Presentation',
                'Services',
            ) and 'no-evidence' not in region.get('placement', []):
                self.layers[name] = region['layer']
            if name in self.owners and self.owners[name] != value:
                self.owners[name] = ''
            else:
                self.owners[name] = value

    def module(self, owner):
        evidence = self.owners.get(owner, '')
        parent = PurePosixPath(evidence.removeprefix('SourceRecovery/Code/Modules/')).parts[:-1]
        parts = [identifier(s) for s in parent if s not in ('Common', 'Unclassified', 'MiniGames', 'UI', 'Runtime')]
        view = (
            'UI' in parent
            or owner.startswith('UI')
            or owner.endswith(('View', 'Panel', 'Window', 'Dialog', 'HUD', 'Popup'))
        )
        service = owner.endswith(('Service', 'Repository', 'Gateway', 'Storage')) and not view
        layer = 'Presentation' if view else 'Services' if service else 'Gameplay'
        return self.layers.get(owner, layer) if evidence else layer, '/'.join(parts) or owner, evidence

    def select(self, path):
        p = PurePosixPath(path)
        name = p.stem
        families = [
            ('Gameplay/Operations/', 'Operations', OPERATIONS, 'Interactions'),
            ('Gameplay/Callbacks/', 'Callbacks', CALLBACKS, 'Events'),
            ('Domain/Decisions/', 'Decisions', DECISIONS, 'Rules'),
        ]
        for prefix, suffix, assembly, leaf in families:
            if path.startswith(ROOT + prefix) and p.suffix == '.cs':
                owner = name.removesuffix(suffix)
                layer, module, evidence = self.module(owner)
                if assembly == OPERATIONS:
                    if name == 'OperandSelection':
                        return f'{OPERATION_ROOT}ControlFlow/{p.name}', assembly, 'delegate_skeleton', self.source
                    if owner in self.shared:
                        return (f'{OPERATION_ROOT}Shared/{self.shared[owner]}/{p.name}', assembly,
                                'delegate_skeleton', self.source)
                    if owner == 'Package' and not evidence:
                        module, evidence = 'Shared', self.source
                    return f'{OPERATION_ROOT}{module}/{p.name}', assembly, 'delegate_skeleton', evidence
                if owner == 'Package' and not evidence:
                    module = 'Shared'
                    evidence = self.source
                if assembly == DECISIONS:
                    layer = 'Domain'
                return (
                    f'{ROOT}{layer}/{module}/{leaf}/{p.name}',
                    assembly,
                    'registered_type'
                    if '/Unclassified/' in evidence
                    else 'source_module'
                    if evidence
                    else 'typed_role',
                    evidence,
                )
        if path.startswith(ROOT + 'SourcePackage/Registration/'):
            return ROOT + 'Bootstrap/Registration/' + p.name, SOURCE, 'script_registration', ''
        if path.startswith(ROOT + 'SourcePackage/Callbacks/'):
            return path, SOURCE, 'unresolved_member_binding', self.owners.get(name.removesuffix('Actions'), '')
        if path.startswith(ROOT + 'SourcePackage/Generated/Support/'):
            return path, SOURCE, 'source_execution_dependency', ''
        target = template_path(path)
        if target != path:
            return target, SOURCE if '/SourcePackage/' in path else None, 'unity_template', ''
        if '/SourcePackage/' in path:
            return path, SOURCE, 'unresolved_source_execution', ''
        return path, None, 'existing', ''

    def operation_namespace(self, class_name, shared):
        if shared:
            self.shared[class_name.removesuffix('Operations')] = shared
        destination = self.select(ROOT + 'Gameplay/Operations/' + class_name + '.cs')[0]
        folders = PurePosixPath(destination.removeprefix(ROOT)).parts[:-1]
        return 'Grea.' + '.'.join(folders)

    def project(self, writes):
        mapped = {}
        records = []
        assembly_folders = defaultdict(set)
        definitions = {}
        for path, data in writes.items():
            if path.startswith(ROOT) and path.endswith('.asmdef'):
                assembly = json.loads(data)['name']
                if assembly in (CALLBACKS, OPERATIONS, DECISIONS):
                    definitions[assembly] = (path, data)
                    continue
            if not path.startswith(ROOT) or not path.endswith('.cs'):
                mapped[path] = data
                continue
            target, assembly, role, evidence = self.select(path)
            if target in mapped:
                raise ValueError('Unity script ownership collision: ' + target)
            mapped[target] = data
            records.append(
                dict(
                    path=target,
                    origin=path,
                    role=role,
                    assembly=assembly or 'Assembly-CSharp',
                    sourceEvidence=evidence,
                )
            )
            if target != path:
                mapped[target + '.meta'] = identity_meta('generated-script', path)
                if assembly:
                    assembly_folders[assembly].add(str(PurePosixPath(target).parent))
        for assembly, folders in sorted(assembly_folders.items()):
            # Fragment assemblies retain their Unity identity even when their sources live in separate feature folders.
            for index, folder in enumerate(sorted(folders)):
                if assembly in definitions and index == 0:
                    old, data = definitions[assembly]
                    path = folder + '/' + assembly + '.asmdef'
                    mapped[path] = data
                    mapped[path + '.meta'] = identity_meta('generated-path', old)
                else:
                    mapped[folder + '/' + assembly + '.asmref'] = encoded(dict(reference=assembly))
        callback_report = 'Analysis/Code/component-callbacks.json'
        if callback_report in mapped:
            report = json.loads(mapped[callback_report])
            paths = {
                PurePosixPath(r['path']).stem: r['path']
                for r in records
                if r['assembly'] in (OPERATIONS, CALLBACKS)
            }
            for row in report['functions']:
                if row.get('operationType'):
                    row['operationPath'] = paths[row['operationType']]
                if row.get('method'):
                    row['callbackPath'] = paths[row['module'] + 'Callbacks']
            mapped[callback_report] = encoded(report)
        mapped[RECEIPT] = encoded(dict(schemaVersion=1, files=sorted(records, key=lambda r: r['path'])))
        return mapped


def identity_meta(kind, origin):
    return ('fileFormatVersion: 2\nguid: ' + guid(kind, origin) + '\n').encode()


def finish_templates(project):
    """Coalesce templates emitted by the scene and resource producers before the candidate manifest is sealed."""
    receipt = project / RECEIPT
    if not receipt.is_file():
        return
    layout = json.loads(receipt.read_bytes())
    records = {r['path']: r for r in layout['files']}
    for folder in ('Domain', 'SourcePackage/Unity'):
        for src in sorted((project / ROOT / folder).glob('*.cs')):
            origin = src.relative_to(project).as_posix()
            target = template_path(origin)
            if origin == target:
                continue
            dest = project / target
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() and dest.read_bytes() != src.read_bytes():
                raise ValueError('Conflicting Unity template: ' + target)
            src.replace(dest)
            meta = src.with_suffix('.cs.meta')
            out = dest.with_suffix('.cs.meta')
            if meta.exists():
                meta.replace(out)
            elif not out.exists():
                out.write_bytes(identity_meta('generated-script', origin))
            assembly = SOURCE if folder.startswith('SourcePackage') else 'Assembly-CSharp'
            if assembly == SOURCE:
                (dest.parent / (SOURCE + '.asmref')).write_bytes(encoded(dict(reference=SOURCE)))
            records[target] = dict(
                path=target, origin=origin, role='unity_template', assembly=assembly, sourceEvidence=''
            )
    for script in (project / ROOT).rglob('*.cs'):
        path = script.relative_to(project).as_posix()
        if path not in records:
            residual = path.startswith(ROOT + 'SourcePackage/')
            owner = path.startswith(NATIVE_PREFIX)
            records[path] = dict(
                path=path,
                origin=path,
                role='unresolved_source_execution' if residual else 'native_field_owner' if owner else 'unity_component',
                assembly=SOURCE if residual else NATIVE_ASSEMBLY if owner else 'Assembly-CSharp',
                sourceEvidence='',
            )
    layout['files'] = sorted(records.values(), key=lambda r: r['path'])
    receipt.write_bytes(encoded(layout))
    from grea.recovery.code.js.native_metrics import measure
    measure(project)
    # Batch 5: per-class work packages for what the conversion left, beside the module tasks.
    from grea.recovery.code.js.native_work import write as write_native_work
    write_native_work(project)
    # Framework adaptation packages: source classes shaped like a framework service, for an Agent to bridge.
    from grea.recovery.code.js.framework_work import write as write_framework_work
    write_framework_work(project)
