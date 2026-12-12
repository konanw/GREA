"""Fixed project-layout locations (docs/PROJECT-SPEC.md). The only module that spells target roots.

Each fixed file is (current, legacy). Candidates whose manifest carries a current projectLayout use the
current path; older frozen candidates resolve the legacy path through their own pathMap. Layouts before
2.3.0 named their conversion scripts with the retired product name (grea.kernel.legacy_names).
"""
from grea.kernel import legacy_names as _legacy

VERSION='grea-project-layout/2.3.0'
NAMED_SCRIPTS_VERSION='grea-project-layout/2.2.0'
SIBLING_SCRIPTS_VERSION='grea-project-layout/2.1.0'
V2_LAYOUT=_legacy.LAYOUT_V2
PARTITION_VERSION=_legacy.LAYOUT_PARTITION
PREVIOUS_VERSION=_legacy.LAYOUT_PREVIOUS

UNITY_TYPES={'sprite':'Textures','texture':'Textures','atlas':'Atlases','prefab':'Prefabs','scene':'Scenes','effect':'Effects',
    'animation':'Animations','spine':'Spine','font':'Fonts','music':'Audio/Music','sfx':'Audio/Sfx','voice':'Audio/Voice',
    'material':'Materials','shader':'Shaders','model':'Models','config':'Config','data':'Data','strings':'Strings','video':'Video'}
CREATOR_TYPES=dict(UNITY_TYPES)
UNITY_TYPES.update(sprite="Images", texture="Images", standalone_sprite="Sprites", effect="Shaders", atlas="Sprites", strings="Config/Localization")
UNITY_TYPES['mixer'] = 'Audio/Mixers'

ROOTS={
    'unity':dict(content='Assets/Game/Content',scenes='Assets/Game/Scenes',game='Assets/Game',conversion='Assets/Game/Editor/Conversion',
        localization='Localization',minigames='MiniGames',unsorted='Unsorted',scripts='Assets/Game/Scripts'),
    'creator':dict(content='assets/resources',scenes='assets/resources/Scenes',game='assets/Game',conversion='extensions/grea-recovery-import',
        localization='Localization',minigames='MiniGames',unsorted='Unsorted',scripts='assets/Game/Scripts'),
}
SOURCE_RECOVERY='SourceRecovery'
RECOVERY=dict(original='SourceRecovery/Original',unconverted='SourceRecovery/Unconverted',config='SourceRecovery/Config',
    modules='SourceRecovery/Code/Modules',drafts='SourceRecovery/Code/Drafts',source='SourceRecovery/Code/Source',
    thirdParty='SourceRecovery/Code/ThirdParty',excluded='SourceRecovery/Excluded',graphs='SourceRecovery/Graphs')

_C='Assets/Game/Editor/Conversion/'
UNITY_FILES={
    'importPlan':(_C+'import-plan.json',_legacy.UNITY_LEGACY_FILES['importPlan']),
    'outputPaths':(_C+'output-paths.json','Analysis/output-paths.json'),
    'importer':(_C+'GreaRecoveryImporter.cs',_legacy.UNITY_LEGACY_FILES['importer']),
    'numericCode':(_C+'GreaRecoveryNumericCode.cs',_legacy.UNITY_LEGACY_FILES['numericCode']),
    'prefabInstances':(_C+'GreaRecoveryPrefabInstances.cs',_legacy.UNITY_LEGACY_FILES['prefabInstances']),
    'dynamicUi':(_C+'GreaRecoveryDynamicUi.cs',_legacy.UNITY_LEGACY_FILES['dynamicUi']),
    'previewView':('Assets/Game/Scripts/Presentation/Preview/ContentPreviewView.cs',_legacy.UNITY_LEGACY_FILES['previewView']),
    'previewPrefab':('Assets/Game/Content/Prefabs/Preview/ContentPreview.prefab','Assets/Generated/Views/Candidate.prefab'),
    'previewScene':('Assets/Game/Scenes/Preview/ContentPreview.unity','Assets/Generated/Scenes/Candidate.unity'),
    'bootScene':('Assets/Game/Scenes/Boot/Boot.unity','Assets/Generated/Scenes/ImportBootstrap.unity'),
    'editableProbe':('Assets/Game/Content/Prefabs/Preview/EditableProbe.prefab','Assets/Generated/Views/EditableProbe.prefab'),
}
LAYOUT_COMPONENTS=('NativeLinearLayoutGroup.cs','NativeRectConstraints.cs','NativeTextLineBox.cs','IntrinsicGridLayoutGroup.cs')
UNITY_LAYOUT_DIR='Assets/Game/Scripts/Presentation/Common/Layout'
UNITY_NATIVE_ROOTS=['Assets/Game/Content','Assets/Game/Scenes','Assets/Game/Scripts/Presentation','Assets/Game/Scripts/Domain','Assets/TextMesh Pro']
# Unity assigns metadata to every imported asset, including generated runtime
# scripts, resources and provider files outside the native content roots.
UNITY_META_ROOTS=['Assets']

_E='extensions/grea-recovery-import/'
CREATOR_FILES={
    'importPlan':(_E+'import-plan.json',_legacy.CREATOR_CONVERSION+'/import-plan.json'),
    'previewScene':('assets/resources/Scenes/Preview/ContentPreview.scene','assets/generated/views/Candidate.scene'),
}


def unity(key):return UNITY_FILES[key][0]
def creator(key):return CREATOR_FILES[key][0]


def current(manifest):
    return manifest.get('projectLayout') in (VERSION,NAMED_SCRIPTS_VERSION,SIBLING_SCRIPTS_VERSION,V2_LAYOUT,PREVIOUS_VERSION,PARTITION_VERSION)


def legacy_named(manifest):
    """Candidates before layout 2.3.0 use the retired script and extension names."""
    return current(manifest) and manifest.get('projectLayout')!=VERSION


def conversion_dir(manifest,engine='creator'):
    """Conversion folder of a candidate (Creator extension folder or Unity conversion editor folder)."""
    if engine=='creator':
        return _legacy.CREATOR_CONVERSION if legacy_named(manifest) else ROOTS['creator']['conversion']
    return ROOTS['unity']['conversion']


def locate(manifest,key,engine='unity'):
    """Fixed file path inside a candidate of either layout generation."""
    table=UNITY_FILES if engine=='unity' else CREATOR_FILES
    path=_locate(manifest,key,engine,table)
    if legacy_named(manifest):
        if engine=='unity' and key in _legacy.UNITY_CONVERSION_NAMES and path.startswith(_C):
            return _C+_legacy.UNITY_CONVERSION_NAMES[key]
        if engine=='creator' and path.startswith(_E):
            return _legacy.CREATOR_CONVERSION+'/'+path[len(_E):]
    return path


def _locate(manifest,key,engine,table):
    if engine=='unity' and key=='previewView' and manifest.get('projectLayout') in (SIBLING_SCRIPTS_VERSION,V2_LAYOUT,PREVIOUS_VERSION,PARTITION_VERSION):
        return table[key][0].replace('Assets/Game/Scripts/','Assets/Game/')
    if engine=='unity' and manifest.get('projectLayout')==V2_LAYOUT and key in ('previewScene','bootScene'):
        return table[key][0].replace('Assets/Game/Scenes/', 'Assets/Game/Content/Scenes/')
    if engine=='creator' and key=='previewScene' and manifest.get('projectLayout')==PREVIOUS_VERSION:
        return 'assets/scenes/preview/ContentPreview.scene'
    if manifest.get('projectLayout') in (PREVIOUS_VERSION,PARTITION_VERSION):
        if engine=="creator" and key=="previewScene":return "assets/Game/Scenes/Preview/ContentPreview.scene"
        old={'previewPrefab':'Assets/Game/Scenes/Preview/ContentPreview.prefab','editableProbe':'Assets/Game/Scenes/Preview/EditableProbe.prefab','previewScene':'Assets/Game/Scenes/Preview/ContentPreview.unity','bootScene':'Assets/Game/Scenes/Boot.unity'}
        if engine=='unity' and key in old:return old[key]
    if current(manifest):return table[key][0]
    from ..targets.layout import lookup
    return lookup(table[key][1],manifest)


def unity_output_paths():
    """Typed Editor host locations (UnityImporter.OutputPaths)."""
    return dict(plan=unity('importPlan'),prefab=unity('previewPrefab'),scene=unity('previewScene'),bootstrap=unity('bootScene'),
        artRoot=ROOTS['unity']['content'],controllersRoot=ROOTS['unity']['content']+'/Animations',materialsRoot=ROOTS['unity']['content']+'/Materials',
        animationsRoot=ROOTS['unity']['content'],sourcePrefabsRoot=ROOTS['unity']['content'],editableProbe=unity('editableProbe'),
        nativeRoots=UNITY_NATIVE_ROOTS,metaRoots=UNITY_META_ROOTS)


def creator_output_paths():
    return dict(scene=creator('previewScene'),prefabs='assets/resources',animations='assets/resources',nativeRoots=['assets/Game','assets/resources'])


# Analysis/ is grouped by purpose (PROJECT-SPEC 6.2). Writers use analysis(); readers use find_analysis() so frozen
# candidates with the older flat Analysis/ remain readable. Unlisted names stay at the Analysis root.
ANALYSIS_GROUPS={
    'Mappings':('source-map.json','name-map.json','package-name-map.json','module-name-map.json','decoded-name-map.json','cocos-assets.json',
                'dynamic-keys.json','font-bindings.json','unity-relocation.json','unity-animation-guids.json','layout-migration.json','modules.json','config.json','resource-catalog.json','resource-groups.json','resource-paths.json'),
    'Ledger':('resource-ledger.json','all-inputs.json','all-texture-inputs.json','full-input-disposition.json','source-manifest.json','acquisition.json',
              'package-migration.json','provider-packages.json','dependency-closure.json'),
    'Code':('code-index.json','component-code-bindings.json','named-code-handoff.json','code-evidence-handoff.json','unity-code-model.json',
            'unity-event-calls.json','unity-code-quarantine.json','code-contract.json','package-code.json','numeric-code-declaration.json'),
    'Readback':('layout-check.json','editor-readback.json','native-progress.json','native-engine-error.json','native-error.json','native-page.png','native-api-timing.json',
                'tmp-resources.json','initial-editor-verification.json','bulk-finish-readback.json','native-identity-contract.json','unity-source-readback.json',
                'layout-patch-readback.json','layout-patch-summary.json','numeric-code-readback.json','texture-hydration.json','unity-texture-normalization.json','layout-patch-history'),
    'Tasks':('agent-work.json','agent-work-details.json','handoff.json','initial-handoff.json','full-resource-handoff.json','animation-module.json'),
    'Plans':('bulk-finish-plan.json','layout-patch-plan.json','native-check-spec.json','numeric-code-spec.json'),
    'Evidence':('structured-objects.json','spine-closures.json','unity-typed-objects.json','all-typed-objects.json','provider-export.json','Decoded','Egret'),
}
_ANALYSIS={name:group for group,names in ANALYSIS_GROUPS.items() for name in names}


def analysis(name):
    """Current Analysis/ location of a receipt, e.g. analysis('editor-readback.json') -> 'Analysis/Readback/editor-readback.json'."""
    head,_,rest=name.partition('/')
    group=_ANALYSIS.get(head) or ('Evidence' if head.startswith(('dependency-typed-','invalid-texture-quarantine-')) else None)
    return 'Analysis/'+(group+'/' if group else '')+name


def find_analysis(root,name):
    """Readable location in a candidate of either generation: grouped first, then the legacy flat Analysis/."""
    from pathlib import Path
    current=Path(root)/analysis(name);legacy=Path(root)/'Analysis'/name
    return legacy if not current.exists() and legacy.exists() else current


def analysis_rel(root,name):
    """find_analysis() as a candidate-relative POSIX path."""
    return find_analysis(root,name).relative_to(root).as_posix()


def find_output_paths(root):
    """Typed Editor host locations: beside the importer (current) or in the older formatted Analysis/."""
    from pathlib import Path
    current=Path(root)/unity('outputPaths');legacy=Path(root)/'Analysis/output-paths.json'
    return legacy if not current.exists() and legacy.exists() else current


def analysis_out(root,name):
    """find_analysis() for writers that copy or move files (write_json already creates parents)."""
    path=find_analysis(root,name);path.parent.mkdir(parents=True,exist_ok=True)
    return path
