"""Creator materials as Unity materials, and Creator built-in effects as Unity's own.

A source material becomes a `.mat` in Content/Materials that references its translated shader and holds the
authored property values. Creator's built-in 2D effects are not translated: sprite, label, graphics, Spine and
stencil-clear rendering use Unity's default UI material, and the gray sprite effect, which Unity has no built-in for,
uses one fixed GREA shader shipped with every export.
"""
import re
from pathlib import Path

from grea.recovery.targets.unity import generated_meta, guid as unity_guid
from .content_package import SHADERS

TEMPLATES = Path(__file__).parents[1] / 'targets/materials/creator_builtin'
# Creator 2.x and 3.x built-in 2D effects that uGUI's default material already renders.
DEFAULT_UI = frozenset({
    'builtin-2d-sprite', 'builtin-2d-graphics', 'builtin-2d-label', 'builtin-2d-spine', 'builtin-clear-stencil',
    'builtin-sprite', 'builtin-graphics', 'builtin-spine',
})
GRAY = frozenset({'builtin-2d-gray-sprite'})
GRAY_SHADER = SHADERS + 'Builtin/GraySprite.shader'
# __value_type__ in a serialized Creator 2.x material: Vec2, Vec3, Vec4, and Color packed as one 32-bit value.
VECTORS, PACKED_COLOR = (0, 1, 2), 4


def builtin(effect):
    """'ui' or 'gray' for a Creator built-in effect Unity renders natively; None for an effect to translate."""
    name = effect.get('_name') or effect.get('name')
    return 'ui' if name in DEFAULT_UI else 'gray' if name in GRAY else None


def gray_shader(project):
    project = Path(project)
    target = project / GRAY_SHADER
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((TEMPLATES / 'GraySprite.shader').read_bytes())
        generated_meta(target, 'creator-builtin-shader', 'gray-sprite')
    return GRAY_SHADER


def asset_guid(project, path, namespace):
    """The GUID Unity will use for a converter-written asset, giving it one first if it has none."""
    target = Path(project) / path
    generated_meta(target, namespace, path)
    meta = target.with_name(target.name + '.meta').read_text(encoding='utf-8')
    return re.search(r'^guid: ([0-9a-f]{32})$', meta, re.M)[1]


def _declared(shader_text):
    """Shader property names and their ShaderLab types."""
    block = re.search(r'Properties\s*\{(.*?)\}\s*SubShader', shader_text, re.S)
    return dict(re.findall(r'^\s*(?:\[[^\]]*\]\s*)*(\w+)\s*\("[^"]*",\s*(\w+)', block[1] if block else '', re.M))


def _number(value):
    return float(value) if type(value) in (int, float, bool) else None


def _color(value):
    """A Creator colour as 0..1 RGBA, from a packed value or an r/g/b/a object."""
    if isinstance(value, dict) and value.get('__value_type__') == PACKED_COLOR:
        packed = value.get('values') or []
        if len(packed) != 1 or type(packed[0]) is not int:
            return None
        v = packed[0]
        return [((v >> shift) & 0xFF) / 255 for shift in (0, 8, 16, 24)]
    if isinstance(value, dict) and all(type(value.get(k)) in (int, float) for k in 'rgb'):
        return [value[k] / 255 for k in 'rgb'] + [value.get('a', 255) / 255]
    return None


def _vector(value):
    if isinstance(value, dict) and value.get('__value_type__') in VECTORS:
        items = value.get('values') or []
        if items and all(type(v) in (int, float) for v in items):
            return [float(v) for v in (items + [0, 0, 0, 0])[:4]]
    if isinstance(value, dict) and all(type(value.get(k)) in (int, float) for k in 'xy'):
        return [float(value.get(k, 0)) for k in 'xyzw']
    return None


def authored(project, shader_path, props, texture_path):
    """Unity property values for the authored source properties a shader declares.

    Returns floats, vectors, colours and textures as Unity property name to value, the source names that are
    colours, and the source names that could not be represented.
    """
    declared = _declared((Path(project) / shader_path).read_text(encoding='utf-8'))
    floats, vectors, textures, colors, pending = {}, {}, {}, [], []
    for name, value in sorted((props or {}).items()):
        texture = name == 'texture' and '_MainTex' in declared and '_MainTex'
        unity = texture or ('_GreaProperty_' + name if '_GreaProperty_' + name in declared else name)
        kind = declared.get(unity)
        if kind is None:
            pending.append(name)
        elif kind == '2D' and isinstance(value, dict) and isinstance(value.get('__uuid__'), str):
            path = texture_path(value['__uuid__'])
            if path:
                textures[unity] = asset_guid(project, path, 'creator-texture')
            else:
                pending.append(name)
        elif kind in ('Float', 'Range', 'Int') and _number(value) is not None:
            floats[unity] = _number(value)
        elif kind in ('Vector', 'Color') and _color(value) is not None:
            vectors[unity] = _color(value)
            colors.append(name)
        elif kind in ('Vector', 'Color') and _vector(value) is not None:
            vectors[unity] = _vector(value)
        else:
            pending.append(name)
    return dict(floats=floats, vectors=vectors, textures=textures), colors, pending


def _fmt(value):
    return repr(float(value)) if float(value) != int(value) else str(int(value))


def write_material(project, path, name, shader_guid, values, identity):
    """A Unity material asset referencing a shader by GUID, with fixed property values."""
    texenvs = ''.join(f'    - {k}:\n        m_Texture: {{fileID: 2800000, guid: {g}, type: 3}}\n'
                      '        m_Scale: {x: 1, y: 1}\n        m_Offset: {x: 0, y: 0}\n'
                      for k, g in sorted(values['textures'].items()))
    floats = ''.join(f'    - {k}: {_fmt(v)}\n' for k, v in sorted(values['floats'].items()))
    colors = ''.join(f'    - {k}: {{r: {_fmt(v[0])}, g: {_fmt(v[1])}, b: {_fmt(v[2])}, a: {_fmt(v[3])}}}\n'
                     for k, v in sorted(values['vectors'].items()))
    text = ('%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!21 &2100000\nMaterial:\n'
            '  serializedVersion: 8\n  m_ObjectHideFlags: 0\n  m_CorrespondingSourceObject: {fileID: 0}\n'
            '  m_PrefabInstance: {fileID: 0}\n  m_PrefabAsset: {fileID: 0}\n'
            f'  m_Name: {name}\n  m_Shader: {{fileID: 4800000, guid: {shader_guid}, type: 3}}\n'
            '  m_Parent: {fileID: 0}\n  m_ModifiedSerializedProperties: 0\n  m_ValidKeywords: []\n'
            '  m_InvalidKeywords: []\n  m_LightmapFlags: 4\n  m_EnableInstancingVariants: 0\n  m_DoubleSidedGI: 0\n'
            '  m_CustomRenderQueue: -1\n  stringTagMap: {}\n  disabledShaderPasses: []\n  m_LockedProperties: \n'
            '  m_SavedProperties:\n    serializedVersion: 3\n'
            '    m_TexEnvs:' + ('\n' + texenvs if texenvs else ' []\n') +
            '    m_Ints: []\n'
            '    m_Floats:' + ('\n' + floats if floats else ' []\n') +
            '    m_Colors:' + ('\n' + colors if colors else ' []\n') +
            '  m_BuildTextureStacks: []\n  m_AllowLocking: 1\n')
    target = Path(project) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding='utf-8', newline='\n')
    target.with_name(target.name + '.meta').write_text(
        'fileFormatVersion: 2\nguid: ' + unity_guid('creator-material', identity) + '\nNativeFormatImporter:\n'
        '  externalObjects: {}\n  mainObjectFileID: 2100000\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n',
        encoding='utf-8', newline='\n')
    return path
