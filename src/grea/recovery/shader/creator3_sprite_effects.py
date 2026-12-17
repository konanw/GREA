"""Creator 3.x 2D sprite effects as Unity UI shaders and materials.

A published EffectAsset keeps the compiled GLSL ES 1.00 text of each program. A 2D sprite effect is a fixed vertex
stage (position, texture coordinate, vertex color) and a fragment function over the sprite texture, so its fragment
function is rewritten as HLSL inside the shell a uGUI material needs (stencil, rect clipping, color mask). The
function keeps the source's texture coordinates, whose origin is the top left.

Only that shape is translated: another vertex stage, several passes, matrices, or an engine uniform the shell does
not supply is refused with a reason and the component stays a gap. The preprocessor conditions stay in the shader
and take the material's define values.
"""
import json
import re

from ..targets.unity import guid


class UnsupportedEffect(ValueError):
    pass


# gfx BlendFactor and Type numbers as published effects store them.
BLEND = ('Zero', 'One', 'SrcAlpha', 'DstAlpha', 'OneMinusSrcAlpha', 'OneMinusDstAlpha', 'SrcColor', 'DstColor',
         'OneMinusSrcColor', 'OneMinusDstColor')
BLEND_OPS = ('Add', 'Sub', 'RevSub', 'Min', 'Max')
VECTORS = {'float': 1, 'vec2': 2, 'vec3': 3, 'vec4': 4}
PROPERTY_SIZES = {13: 1, 14: 2, 15: 3, 16: 4}
RENAMED = dict(mix='lerp', fract='frac', inversesqrt='rsqrt', dFdx='ddx', dFdy='ddy', mod='greaMod', atan='greaAtan',
               texture2D='greaTexture')
REFUSED = re.compile(r'\b(mat[234]|[ib]vec[234]|samplerCube|textureCube|texture2DLod\w*|gl_FragCoord|gl_FragData|'
                     r'gl_PointCoord|gl_FrontFacing|struct|matrixCompMult|equal|lessThan|greaterThan|any|all)\b')
VERTEX_STATEMENTS = [re.compile(p) for p in (
    r'vec4 pos = vec4\(a_position, 1\)', r'pos = cc_matWorld \* pos', r'pos = cc_mat(View|Proj|ViewProj) \* pos',
    r'pos\.xyz = floor\(pos\.xyz\)', r'uv0 = cc_cameraPos\.w > 1\.0 \? vec2\(uv0\.x, 1\.0 - uv0\.y\) : uv0',
    r'\w+ = a_(texCoord|color|color2)', r'return pos', r'gl_Position = vert\(\)')]
DECLARATION = re.compile(r'(precision|uniform|attribute|varying)\b')

SHELL = '''Shader "@@NAME@@"
{
    Properties
    {
        [PerRendererData] _MainTex ("Sprite Texture", 2D) = "white" {}
@@PROPERTIES@@
        _StencilComp ("Stencil Comparison", Float) = 8
        _Stencil ("Stencil ID", Float) = 0
        _StencilOp ("Stencil Operation", Float) = 0
        _StencilWriteMask ("Stencil Write Mask", Float) = 255
        _StencilReadMask ("Stencil Read Mask", Float) = 255
        _ColorMask ("Color Mask", Float) = 15
        [Toggle(UNITY_UI_ALPHACLIP)] _UseUIAlphaClip ("Use Alpha Clip", Float) = 0
    }
    SubShader
    {
        Tags { "Queue"="Transparent" "IgnoreProjector"="True" "RenderType"="Transparent" "PreviewType"="Plane" "CanUseSpriteAtlas"="True" }
        Stencil
        {
            Ref [_Stencil]
            Comp [_StencilComp]
            Pass [_StencilOp]
            ReadMask [_StencilReadMask]
            WriteMask [_StencilWriteMask]
        }
        Cull Off
        Lighting Off
        ZWrite Off
        ZTest [unity_GUIZTestMode]
        @@BLEND@@
        ColorMask [_ColorMask]
        Pass
        {
            CGPROGRAM
            #pragma vertex greaVertex
            #pragma fragment greaFragment
            #pragma target 3.0
            #include "UnityCG.cginc"
            #include "UnityUI.cginc"
            #pragma multi_compile_local _ UNITY_UI_CLIP_RECT
            #pragma multi_compile_local _ UNITY_UI_ALPHACLIP

            struct Input { float4 vertex : POSITION; float4 color : COLOR; float2 texcoord : TEXCOORD0; UNITY_VERTEX_INPUT_INSTANCE_ID };
            struct Varying { float4 vertex : SV_POSITION; float4 tint : COLOR; float2 texcoord : TEXCOORD0; float4 local : TEXCOORD1; UNITY_VERTEX_OUTPUT_STEREO };
            sampler2D _MainTex;
            float4 _ClipRect;

            Varying greaVertex(Input v)
            {
                Varying o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.local = v.vertex;
                o.vertex = UnityObjectToClipPos(v.vertex);
                o.texcoord = v.texcoord;
                o.tint = v.color;
                return o;
            }

            // Source texture coordinates start at the top left.
            float4 greaTexture(sampler2D image, float2 uv) { return tex2D(image, float2(uv.x, 1 - uv.y)); }
            float greaMod(float a, float b) { return a - b * floor(a / b); }
            float2 greaMod(float2 a, float2 b) { return a - b * floor(a / b); }
            float3 greaMod(float3 a, float3 b) { return a - b * floor(a / b); }
            float4 greaMod(float4 a, float4 b) { return a - b * floor(a / b); }
            float greaAtan(float a) { return atan(a); }
            float greaAtan(float a, float b) { return atan2(a, b); }
            float2 greaVec2(float a) { return float2(a, a); }
            float2 greaVec2(float2 a) { return a; }
            float2 greaVec2(float a, float b) { return float2(a, b); }
            float3 greaVec3(float a) { return float3(a, a, a); }
            float3 greaVec3(float3 a) { return a; }
            float3 greaVec3(float a, float b, float c) { return float3(a, b, c); }
            float3 greaVec3(float2 a, float b) { return float3(a, b); }
            float3 greaVec3(float a, float2 b) { return float3(a, b); }
            float4 greaVec4(float a) { return float4(a, a, a, a); }
            float4 greaVec4(float4 a) { return a; }
            float4 greaVec4(float a, float b, float c, float d) { return float4(a, b, c, d); }
            float4 greaVec4(float3 a, float b) { return float4(a, b); }
            float4 greaVec4(float a, float3 b) { return float4(a, b); }
            float4 greaVec4(float2 a, float2 b) { return float4(a, b); }
            float4 greaVec4(float2 a, float b, float c) { return float4(a, b, c); }

@@DEFINES@@
@@UNIFORMS@@
@@SOURCE@@

            float4 greaFragment(Varying i) : SV_Target
            {
@@INPUTS@@
                float4 result = @@ENTRY@@();
                #ifdef UNITY_UI_CLIP_RECT
                result.a *= UnityGet2DClipping(i.local.xy, _ClipRect);
                #endif
                #ifdef UNITY_UI_ALPHACLIP
                clip(result.a - 0.001);
                #endif
                return result;
            }
            ENDCG
        }
    }
}
'''


def uncommented(text):
    return re.sub(r'//[^\n]*|/\*.*?\*/', ' ', text, flags=re.S)


def vertex_inputs(text):
    """Varying name -> 'texcoord' | 'color'; refuse a vertex stage that does more than place the sprite."""
    inputs = {}
    body = '\n'.join(line for line in uncommented(text).splitlines() if not line.lstrip().startswith('#'))
    for statement in re.split(r'[;{}]', body):
        statement = ' '.join(statement.split())
        if not statement or DECLARATION.match(statement) or statement in ('vec4 vert ()', 'void main()'):
            continue
        if not any(p.fullmatch(statement) for p in VERTEX_STATEMENTS):
            raise UnsupportedEffect('vertex stage is not the sprite one: ' + statement[:80])
        copied = re.fullmatch(r'(\w+) = a_(texCoord|color)', statement)
        if copied:
            inputs[copied[1]] = 'texcoord' if copied[2] == 'texCoord' else 'color'
    return inputs


def define_values(conditions, declared, values):
    names = sorted(set(re.findall(r'[A-Za-z_]\w*', conditions)) - {'defined'})
    result = {}
    for name in names:
        value = values.get(name, 0)
        if isinstance(value, bool) or value is None:
            value = int(bool(value))
        if not isinstance(value, (int, float)):
            raise UnsupportedEffect('define ' + name + ' is not a number')
        if name not in declared and not name.startswith(('CC_', '__')):
            raise UnsupportedEffect('undeclared define ' + name)
        result[name] = value
    return result


def property_value(value, size):
    if isinstance(value, dict) and '__value_type__' in value:
        kind, values = value['__value_type__'], value['values']
        value = [(values[0] >> shift & 255) / 255 for shift in (0, 8, 16, 24)] if kind == 4 else list(values)
    elif isinstance(value, dict) and '__type__' not in value and value:
        keys = [k for k in ('x', 'y', 'z', 'w') if k in value] or [k for k in ('r', 'g', 'b', 'a') if k in value]
        value = [value[k] / (255 if 'r' in value else 1) for k in keys]
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        value = [value]
    if not isinstance(value, list) or len(value) < size or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value):
        raise UnsupportedEffect('material property value is not numeric')
    return [float(v) for v in value[:size]]


def blend_state(source, override):
    target = dict(((source.get('blendState') or {}).get('targets') or [{}])[0])
    target.update(((override.get('blendState') or {}).get('targets') or [{}])[0] or {})
    if not target.get('blend', False):
        return 'Blend Off'
    factors = [target.get('blendSrc', 1), target.get('blendDst', 0), target.get('blendSrcAlpha', 1), target.get('blendDstAlpha', 0)]
    operations = [target.get('blendEq', 0), target.get('blendAlphaEq', 0)]
    if any(f not in range(len(BLEND)) for f in factors) or any(o not in range(len(BLEND_OPS)) for o in operations):
        raise UnsupportedEffect('unknown blend state')
    line = 'Blend {} {}, {} {}'.format(*(BLEND[f] for f in factors))
    return line if operations == [0, 0] else line + '\n        BlendOp {}, {}'.format(*(BLEND_OPS[o] for o in operations))


def number(value):
    text = repr(float(value))
    return text[:-2] if text.endswith('.0') else text


def translate(effect, material, name):
    """Return (shader text, {property: values}) for one EffectAsset and Material record."""
    technique = material.get('_techIdx', 0)
    techniques = effect.get('techniques') or []
    if technique not in range(len(techniques)) or len(techniques[technique].get('passes') or []) != 1:
        raise UnsupportedEffect('expected one technique with one pass')
    render_pass = techniques[technique]['passes'][0]
    shader = next((s for s in effect.get('shaders') or [] if s.get('name') == render_pass.get('program')), None)
    source = (shader or {}).get('glsl1') or {}
    if not source.get('frag') or not source.get('vert'):
        raise UnsupportedEffect('no GLSL ES 1.00 source for the pass')
    inputs = vertex_inputs(source['vert'])
    body = uncommented(source['frag'])
    refused = REFUSED.search(body)
    if refused:
        raise UnsupportedEffect('unsupported GLSL: ' + refused[0])
    entry = re.search(r'void main\s*\(\s*\)\s*\{\s*gl_FragColor = (\w+)\(\);\s*\}', body)
    if not entry:
        raise UnsupportedEffect('fragment entry does not return one color')
    body = body.replace(entry[0], '')
    conditions = ' '.join(re.findall(r'^\s*#(?:el)?if(?:n?def)?\b(.*)$', body, re.M))
    defines = define_values(conditions, {d['name'] for d in shader.get('defines') or []}, (material.get('_defines') or [{}])[0] or {})

    uniforms, varyings, lines = {}, {}, []
    for line in body.splitlines():
        text = re.sub(r'\b(?:highp|mediump|lowp)\s+', '', line)
        declared = re.fullmatch(r'\s*(uniform|varying)\s+(\w+)\s+(\w+)\s*;\s*', text)
        if re.match(r'\s*precision\b', line):
            continue
        if not declared:
            lines.append(text)
            continue
        kind, typ, key = declared.groups()
        if kind == 'varying':
            varyings[key] = VECTORS.get(typ)
        elif typ == 'sampler2D' and key == 'cc_spriteTexture':
            continue
        elif typ in VECTORS and not key.startswith('cc_'):
            uniforms[key] = VECTORS[typ]
        else:
            raise UnsupportedEffect('uniform ' + key + ' has no Unity value')
    declared = render_pass.get('properties') or {}
    overrides = (material.get('_props') or [{}])[0] or {}
    values = {}
    for key, size in uniforms.items():
        record = declared.get(key) or {}
        if PROPERTY_SIZES.get(record.get('type'), size) != size or record.get('handleInfo'):
            raise UnsupportedEffect('property ' + key + ' maps to another uniform')
        values[key] = property_value(overrides[key] if key in overrides else record.get('value') or [0] * size, size)
    unknown = sorted(set(overrides) - set(uniforms) - set(declared))
    if unknown:
        raise UnsupportedEffect('material sets unknown properties: ' + ', '.join(unknown))

    # Two-color tints come from a vertex attribute uGUI does not have; only an inactive branch may name them.
    reads = []
    for key, size in varyings.items():
        channel = inputs.get(key)
        if channel is None:
            reads.append(f'                {key} = 0;')
            if any(defines.get(n) for n in defines if 'TWO' in n):
                raise UnsupportedEffect('varying ' + key + ' has no sprite vertex input')
        elif channel == 'texcoord':
            reads.append(f'                {key} = float2(i.texcoord.x, 1 - i.texcoord.y);')
        else:
            reads.append(f'                {key} = i.tint;')

    def rename(match):
        word = match[0]
        if word in uniforms:
            return '_' + word
        if word == 'cc_spriteTexture':
            return '_MainTex'
        return RENAMED.get(word, word)
    text = re.sub(r'\bvec([234])\s*\(', r'greaVec\1(', '\n'.join(lines))
    text = re.sub(r'\bvec([234])\b', r'float\1', text)
    text = re.sub(r'(?<![.\w])[A-Za-z_]\w*', rename, text)
    stray = re.search(r'\b(?:cc|gl)_\w+', text)
    if stray:
        raise UnsupportedEffect('engine value ' + stray[0] + ' has no Unity equivalent')
    kinds = {1: 'float', 2: 'float2', 3: 'float3', 4: 'float4'}
    properties = []
    for key, value in values.items():
        if len(value) == 1:
            properties.append(f'        _{key} ("{key}", Float) = {number(value[0])}')
        else:
            padded = value + [0.0] * (4 - len(value))
            properties.append(f'        _{key} ("{key}", Vector) = ({", ".join(map(number, padded))})')
    parts = dict(
        NAME=name, PROPERTIES='\n'.join(properties), BLEND=blend_state(render_pass, (material.get('_states') or [{}])[0] or {}),
        DEFINES='\n'.join(f'            #define {k} {number(v)}' for k, v in sorted(defines.items())),
        UNIFORMS='\n'.join([f'            {kinds[s]} _{k};' for k, s in uniforms.items()]
                           + [f'            static {kinds[s]} {k};' for k, s in varyings.items()]),
        SOURCE='\n'.join('            ' + line.rstrip() for line in text.splitlines() if line.strip()),
        INPUTS='\n'.join(reads), ENTRY=RENAMED.get(entry[1], entry[1]))
    result = re.sub(r'@@([A-Z]+)@@', lambda m: parts[m[1]], SHELL)
    return re.sub(r'\n{3,}', '\n\n', result), values


def material_text(name, shader_guid, values):
    floats = ''.join(f'\n    - _{k}: {number(v[0])}' for k, v in values.items() if len(v) == 1)
    colors = ''.join('\n    - _{}: {{r: {}, g: {}, b: {}, a: {}}}'.format(k, *map(number, v + [0.0] * (4 - len(v))))
                     for k, v in values.items() if len(v) > 1)
    return ('%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!21 &2100000\nMaterial:\n  serializedVersion: 8\n'
            f'  m_ObjectHideFlags: 0\n  m_Name: {json.dumps(name, ensure_ascii=False)}\n'
            f'  m_Shader: {{fileID: 4800000, guid: {shader_guid}, type: 3}}\n'
            '  m_CustomRenderQueue: -1\n  m_SavedProperties:\n    serializedVersion: 3\n    m_TexEnvs: []\n    m_Ints: []\n'
            f'    m_Floats:{floats or " []"}\n    m_Colors:{colors or " []"}\n')


def plan(manifest_assets, material_ids, namespace, root='Assets/Game/Content'):
    """Return ({material id: record}, {material id: reason}) for the custom sprite materials a plan uses."""
    from ..layout.casing import safe_path
    assets = {a['sourceId']: a for a in manifest_assets if a.get('kind') in ('cc.EffectAsset', 'cc.Material')}

    def record(asset):
        document = (asset or {}).get('document')
        instances = document.get('instances') if isinstance(document, dict) else None
        return instances[document.get('root', 0)] if instances else None
    planned, gaps, used = {}, {}, set()
    for identity in sorted(material_ids):
        asset = assets.get(identity)
        material = record(asset)
        if material is None:
            gaps[identity] = 'material record is not available'
            continue
        uuid = (material.get('_effectAsset') or {}).get('__uuid__')
        effects = [a for a in assets.values() if a['kind'] == 'cc.EffectAsset' and a['sourceId'].partition(':')[2] == uuid]
        if len(effects) != 1 or record(effects[0]) is None:
            gaps[identity] = 'effect of the material is not in the input'
            continue
        logical = asset.get('logicalPath') or identity.partition(':')[2]
        stem = safe_path(logical)
        if stem.casefold() in used:
            stem += '_' + identity.partition(':')[2][:8]
        used.add(stem.casefold())
        name = stem.rpartition('/')[2]
        try:
            shader, values = translate(record(effects[0]), material, 'Grea/Recovered/' + stem)
        except UnsupportedEffect as error:
            gaps[identity] = str(error)
            continue
        shader_path, material_path = f'{root}/Shaders/{stem}.shader', f'{root}/Materials/{stem}.mat'
        shader_guid = guid(namespace, shader_path)
        planned[identity] = dict(sourceId=identity, effectId=effects[0]['sourceId'], shaderPath=shader_path, shader=shader,
                                 shaderGuid=shader_guid, materialPath=material_path, materialGuid=guid(namespace, material_path),
                                 material=material_text(name, shader_guid, values), properties=values)
    return planned, gaps


def emit(rows, output):
    from ..io import inside
    for row in rows:
        for path, text, identity, importer in (
                (row['shaderPath'], row['shader'], row['shaderGuid'], 'ShaderImporter:\n  externalObjects: {}\n  defaultTextures: []\n'),
                (row['materialPath'], row['material'], row['materialGuid'], 'NativeFormatImporter:\n  externalObjects: {}\n  mainObjectFileID: 2100000\n')):
            target = inside(output, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding='utf-8', newline='\n')
            target.with_name(target.name + '.meta').write_text(
                f'fileFormatVersion: 2\nguid: {identity}\n{importer}  userData: \n  assetBundleName: \n  assetBundleVariant: \n',
                encoding='utf-8', newline='\n')
