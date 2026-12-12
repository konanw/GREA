"""Runtime content of a Creator export and the YooAsset package that ships it.

Each asset the source asset manager loads is a native file in its type folder under Assets/Game/Content and is
addressed by asset path; the package configuration lives in Content/Config/ResourcePackages. The Editor reads them from the
AssetDatabase; a Player loads them from an offline YooAsset package, so nothing is kept in a Resources folder.
"""
import json
from pathlib import Path

from grea.kernel.yooasset_pin import PACKAGE, REVISION, RUNTIME_ASSEMBLY, SOURCE, VERSION
from grea.recovery.io import encoded

PACKAGE_CONFIG = 'Assets/Game/Content/Config/ResourcePackages/'
SHADERS = 'Assets/Game/Content/Shaders/'
SOURCE_ASSEMBLY = 'GreaRecovery.SourcePackage.asmdef'


def enable(project):
    """Pin YooAsset (one exact commit for all GREA output) and let the source runtime assembly reference it."""
    project = Path(project)
    path = project / 'Packages/manifest.json'
    manifest = json.loads(path.read_bytes())
    current = manifest.setdefault('dependencies', {}).get(PACKAGE)
    if current not in (None, SOURCE):
        raise ValueError(f'Project already pins {PACKAGE} at {current}; GREA generates against {SOURCE}')
    manifest['dependencies'][PACKAGE] = SOURCE
    path.write_bytes(encoded(manifest))
    for asmdef in sorted((project / 'Assets/Game/Scripts').rglob(SOURCE_ASSEMBLY)):
        spec = json.loads(asmdef.read_bytes())
        spec['references'] = list(dict.fromkeys([*spec.get('references', []), RUNTIME_ASSEMBLY]))
        asmdef.write_bytes(encoded(spec))
    docs = project / 'Docs'
    docs.mkdir(exist_ok=True)
    (docs / 'THIRD-PARTY.md').write_text(THIRD_PARTY, encoding='utf-8', newline='\n')
    (docs / 'RUNTIME-CONTENT.md').write_text(RUNTIME_CONTENT, encoding='utf-8', newline='\n')


THIRD_PARTY = f"""# Third-party packages

| Name and version | License | Distribution | Platform validation | Backup |
| --- | --- | --- | --- | --- |
| YooAsset {VERSION}, UPM Git `{SOURCE}` | Apache-2.0, `LICENSE.md` in the package | Builds and source may include it with its license text and any NOTICE | Desktop offline Player only; IL2CPP and mobile not verified | Exact commit {REVISION} in the Unity package cache |
"""

RUNTIME_CONTENT = f"""# Runtime content

Every asset the source asset manager loads is a native file in the folder of its type under `Assets/Game/Content`,
addressed by asset path. Nothing is kept in a Resources folder and no source serialization is copied next to an
asset that already exists natively.

| Content | Location |
| --- | --- |
| Prefabs and scenes | the native prefab or scene the full import makes, nothing else |
| Audio, animations, fonts, Spine | their native assets; the source copy is not exported |
| Configuration tables | `Config/<Module>/` (the native JSON the export already writes) |
| Packed config tables still read by unconverted code | `Config/Packs/<Bundle>/` |
| MovieClip data | `Animations/MovieClip/` |
| Other binary and text data | `Data/<Bundle>/`, `Text/<Bundle>/` |
| Effects | `Shaders/<Module>/<Effect>/`: the effect description and its translated `.shader` |
| Materials | `Materials/<Bundle>/`: Unity `.mat` assets referencing their translated shader, with the authored values |
| Creator built-in 2D effects | none: Unity's default UI material; the gray sprite effect uses `Shaders/Builtin/GraySprite.shader` |
| Sprite atlases | `Atlases/<Bundle>/`: native `CreatorNamedSpriteAtlas` assets holding each frame's Sprite by name, saved by the full import |
| Remote images | the imported texture with the same bytes, otherwise `Images/Remote/` |
| Package settings, bundle manifests, asset index | `{PACKAGE_CONFIG}` |

- Editor: `CreatorContent` reads the AssetDatabase directly.
- Player: `CreatorContent` loads the offline YooAsset package `GameContent` from `StreamingAssets/yoo`, only on request.
- Before building a Player, run `Grea.CreatorAssetBuild.BuildContentForActiveTarget` in the Editor
  (`-executeMethod Grea.CreatorAssetBuild.BuildContentForActiveTarget`); a Player build without the package is refused.
- Desktop Players open the package before the source package starts: YooAsset 3.0.6 advances initialization only
  from its per-frame scheduler, so `CreatorContent` steps that scheduler while the built-in files are read
  synchronously. Platforms that read StreamingAssets asynchronously (Android, WebGL) need an asynchronous startup.
- Source object trees (`SourceRecovery/Graphs/*.creatorgraph`) are conversion inputs outside `Assets`: Unity neither
  imports nor ships them, and nothing loads a prefab from them. Run the full import
  (`-executeMethod Grea.GreaRecoveryImporter.ImportBatchAsync`) before loading prefabs; the launch-scene import makes
  only the launch scene. Source trees with no native asset are listed under `withoutNativeAsset` in the asset report.
- Images are the textures and Sprites the full import made (a frame is its image's Sprite with the source border);
  they load from the content package like other assets. No raw image copy is placed in StreamingAssets.
- The asset index still maps source bundle and UUID to asset paths; this is a transition until the code that
  requests assets by UUID is converted.
"""


def resources_paths(project):
    """Every file or folder below Assets/Game that Unity would treat as Resources content."""
    root = Path(project) / 'Assets/Game'
    if not root.is_dir():
        return []
    return sorted(p.relative_to(project).as_posix() for p in root.rglob('*')
                  if 'Resources' in p.relative_to(root).parts)


def assert_no_resources(project):
    found = resources_paths(project)
    if found:
        raise ValueError(f'Exported content must not use Resources folders: {found[:5]} ({len(found)} paths)')
