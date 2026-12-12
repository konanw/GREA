"""Translate a retained Creator 2.4 GLSL pass for the Canvas vertex stream."""
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from grea.recovery.io import sha
from grea.recovery.pipeline.content_package import SHADERS
from grea.recovery.unity.unity_gles_shader import rewrite_calls


def _compile(command, work, stage):
    try:
        result = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f'{stage} shader compiler unavailable or timed out') from exc
    if result.returncode:
        raise ValueError(f'{stage} translation failed')
    return result.stdout


def _stage(source, stage, defines, work, tools, flip_fragment=False):
    if not isinstance(source, str) or not source.strip():
        raise ValueError(f'missing {stage} program')
    if re.search(r'^\s*#\s*(?:include|extension|version)\b', source, re.M):
        raise ValueError('requires an external GLSL extension, include or version')
    # The stock 2D sampler is literally called 'texture' in GLSL ES 1.00.
    # Reserve its Unity UI name before introducing GLSL 4.50's texture() function.
    if re.search(r'\bsampler2D\s+texture\b', source):
        if re.search(r'\b_MainTex\b', source):
            raise ValueError('source sampler collides with Unity _MainTex')
        source = re.sub(r'\btexture\b(?!\s*\()', '_MainTex', source)
    source = re.sub(r'\bvarying\b', 'out' if stage == 'vert' else 'in', source)
    source = re.sub(r'\battribute\b', 'in', source)
    if stage == 'frag' and flip_fragment:
        if re.search(r'\b(?:greaFragmentUV|_GreaFragmentTopLeft)\b', source):
            raise ValueError('source collides with the fragment origin adapter')
        for function in ('texture2D', 'texture2DLod'):
            def flip(args):
                if len(args) < 2:
                    raise ValueError('missing 2D texture coordinates')
                args[1] = ' greaFragmentUV(' + args[1].strip() + ')'
                return function + '(' + ','.join(args) + ')'
            source = rewrite_calls(source, function, flip)
        source = ('uniform float _GreaFragmentTopLeft;\n'
                  'vec2 greaFragmentUV(vec2 uv) {\n'
                  '    return _GreaFragmentTopLeft > 0.5 ? vec2(uv.x, 1.0 - uv.y) : uv;\n'
                  '}\n') + source
    source = re.sub(r'\btexture(?:2D|Cube)(Lod)?\s*\(', lambda m: 'textureLod(' if m[1] else 'texture(', source)
    if stage == 'frag':
        source = 'layout(location=0) out vec4 greaResult;\n' + source.replace('gl_FragColor', 'greaResult')
    path = work / ('pass.' + stage)
    path.write_text('#version 450\n'+source, newline='\n')
    spv = work / 'program.spv'
    _compile([tools[0], '-G', '--auto-map-locations', '--auto-map-bindings', *defines, '-S', stage, '-o', spv, path], work, stage)
    generated = _compile([tools[1], spv, '--hlsl', '--shader-model', '50'], work, stage)
    hlsl = re.sub(r'\s*:\s*register\([tsbu]\d+\)', '', generated)
    hlsl = re.sub(r'\b_(\w+)_sampler\b',r'sampler\1',hlsl)
    if stage == 'vert':
        inputs = re.search(r'struct SPIRV_Cross_Input\s*\{(.*?)\};',hlsl,re.S)
        if not inputs: raise ValueError('vertex input layout missing')
        def attribute(m):
            kind, name = m[1],m[2]
            semantic = {'a_position':'POSITION','a_color':'COLOR','a_uv0':'TEXCOORD0','a_texCoord':'TEXCOORD0'}.get(name)
            if semantic is None and kind=='float' and inputs[1].count(';')==1: semantic='TEXCOORD0'
            if semantic is None: raise ValueError('unsupported vertex input '+name)
            return f'{kind} {name} : {semantic};'
        body=re.sub(r'(float[234]?) (\w+) : TEXCOORD\d+;',attribute,inputs[1])
        if re.search(r'\b(?:uint|int|float[234]x[234])\b',body):raise ValueError('unsupported vertex input type')
        hlsl=hlsl[:inputs.start(1)]+body+hlsl[inputs.end(1):]
        transform = ('#define cc_matViewProj transpose(UNITY_MATRIX_MVP)' if ' : POSITION;' in body else
                     'float4x4 _GreaSourceToWorld;\n#define cc_matViewProj transpose(mul(UNITY_MATRIX_VP, _GreaSourceToWorld))')
        hlsl = hlsl.replace('uniform float4x4 cc_matViewProj;', transform)
    return hlsl.replace(' main(', ' grea'+stage+'(')


# Translated shaders already written per project, by content, so identical passes share one asset.
_written = {}


def translate(project, material, effect, *, validate_shader=None, destination=None, fragment_texture_origin=None):
    """Translate one technique to a Unity shader; returns its asset path.

    ``destination`` names the asset without extension, normally inside the effect's own folder; an identical
    translation already written for this project is reused instead of duplicated.
    """
    if fragment_texture_origin not in (None, 'top-left'):
        raise ValueError('unsupported fragment texture origin')
    steps=effect.get('techniques') or []
    technique=material.get('_techniqueIndex',0)
    if not isinstance(steps,list) or type(technique) is not int or not 0<=technique<len(steps) or not isinstance(steps[technique],dict):
        raise ValueError('unknown technique')
    passes=steps[technique].get('passes',[])
    if not isinstance(passes,list) or not passes or not isinstance(passes[0],dict):raise ValueError('missing render pass')
    if len(passes)!=1:raise ValueError('requires multiple render passes')
    render_pass=passes[0]
    programs=[p for p in effect.get('shaders',[]) if isinstance(p,dict) and isinstance(p.get('name'),str) and p['name']==render_pass.get('program')]
    if len(programs)!=1 or not isinstance(programs[0].get('glsl1'),dict):raise ValueError('missing GLSL ES 1.00 shader pair')
    # CCMaterial.onLoad switches technique first, then applies data by pass index.
    settings=(material.get('_techniqueData') or {}).get('0',{})
    values=dict(settings.get('defines',{}))
    if 'USE_INSTANCING' in values: values['USE_INSTANCING']=False
    if any(not re.fullmatch(r'[a-zA-Z_]\w*',k) or type(v) not in (bool,int) for k,v in values.items()):
        raise ValueError('unsupported shader define')
    tools=[shutil.which('glslangValidator'),shutil.which('spirv-cross')]
    if not all(tools):raise ValueError('glslangValidator and spirv-cross required')
    defines=['-D'+k+'='+str(int(v)) for k,v in sorted(values.items())]
    blend=(render_pass.get('blendState',{}).get('targets') or [{}])[0]
    factors={0:'Zero',1:'One',768:'SrcColor',769:'OneMinusSrcColor',770:'SrcAlpha',771:'OneMinusSrcAlpha',
             772:'DstAlpha',773:'OneMinusDstAlpha',774:'DstColor',775:'OneMinusDstColor'}
    blend_state = 'Blend Off'
    if blend.get('blend'):
        keys = ('blendSrc', 'blendDst', 'blendSrcAlpha', 'blendDstAlpha')
        values = [factors.get(blend.get(key, default)) for key, default in zip(keys, (770, 771, 770, 771))]
        if not all(values) or any(blend.get(key, 32774) != 32774 for key in ('blendEq', 'blendAlphaEq')):
            raise ValueError('unsupported blend state')
        blend_state = f'Blend {values[0]} {values[1]}, {values[2]} {values[3]}'
    depth=render_pass.get('depthStencilState',{})
    if depth.get('depthTest') or depth.get('stencilTestFront') or depth.get('stencilTestBack'):raise ValueError('requires source depth or stencil')
    with TemporaryDirectory(prefix='grea-effect-') as tmp:
        pair={st:_stage(programs[0]['glsl1'].get(st),st,defines,Path(tmp),tools,
                        flip_fragment=fragment_texture_origin == 'top-left') for st in ('vert','frag')}
    # Link varyings by their original names even when the stages declare them in different orders.
    vert_out=re.search(r'struct SPIRV_Cross_Output\s*\{(.*?)\};',pair['vert'],re.S)
    frag_in=re.search(r'struct SPIRV_Cross_Input\s*\{(.*?)\};',pair['frag'],re.S)
    if frag_in and vert_out:
        locations=dict(re.findall(r'\b(\w+) : (TEXCOORD\d+);',vert_out[1]))
        def varying(m):
            if m[1] not in locations:raise ValueError('unlinked varying '+m[1])
            return m[1]+' : '+locations[m[1]]+';'
        body=re.sub(r'\b(\w+) : TEXCOORD\d+;',varying,frag_in[1])
        pair['frag']=pair['frag'][:frag_in.start(1)]+body+pair['frag'][frag_in.end(1):]
    textures=sorted(set(re.findall(r'Texture2D<float4> (\w+);',pair['vert']+pair['frag'])))
    properties = [f'{t} ("{t}", 2D) = "white" {{}}' for t in textures]
    if fragment_texture_origin:
        properties.append('[HideInInspector] _GreaFragmentTopLeft ("Top-left fragment samples", Float) = 1')
    uniforms = dict((name, kind) for kind, name in re.findall(r'\buniform (float[234]?) (\w+);', pair['vert']+pair['frag']))
    renamed = {}
    for name, spec in (render_pass.get('properties') or {}).items():
        kind = uniforms.get(name)
        if not kind:
            continue
        components = (spec or {}).get('value', [])
        if not isinstance(components, list):
            components = [components]
        if not all(type(v) in (float, int) for v in components):
            raise ValueError('unsupported default for shader property '+name)
        # ShaderLab keywords are case insensitive (for example the source uniform "offset").
        # Keep the original display name and expose the same deterministic ID to the runtime.
        prop = '_GreaProperty_' + name
        if any(re.search(r'\b'+re.escape(prop)+r'\b', stage) for stage in pair.values()):
            raise ValueError('source uniform collides with translated property '+prop)
        renamed[name] = prop
        if kind == 'float':
            properties.append(f'{prop} ("{name}", Float) = {components[0] if components else 0}')
        else:
            vector = ','.join(str(v) for v in (components + [0]*4)[:4])
            properties.append(f'{prop} ("{name}", Vector) = ({vector})')
    if renamed:
        identifiers = re.compile(r'\b(?:' + '|'.join(map(re.escape, renamed)) + r')\b')
        pair = {stage: identifiers.sub(lambda m: renamed[m[0]], code) for stage, code in pair.items()}
    props='\n'.join(properties)
    cull={0:'Off',1028:'Front',1029:'Back'}.get(render_pass.get('rasterizerState',{}).get('cullMode',1029))
    if cull is None:raise ValueError('unsupported rasterizer state')
    shader='''Shader "GreaRecovery/CreatorEffect/IDENTITY" {
Properties {
PROPERTIES
_StencilComp ("Stencil comparison", Float) = 8
_Stencil ("Stencil", Float) = 0
_StencilOp ("Stencil operation", Float) = 0
_StencilWriteMask ("Stencil write mask", Float) = 255
_StencilReadMask ("Stencil read mask", Float) = 255
_ColorMask ("Color mask", Float) = 15
}
SubShader { Tags {"Queue"="Transparent" "RenderType"="Transparent" "IgnoreProjector"="True"}
Stencil { Ref [_Stencil] Comp [_StencilComp] Pass [_StencilOp] ReadMask [_StencilReadMask] WriteMask [_StencilWriteMask] }
ColorMask [_ColorMask]
CULL
ZTest Always
ZWRITE
BLEND
Pass {
HLSLPROGRAM
#pragma target 4.5
#pragma vertex greavert
#pragma fragment greafrag
#include "UnityCG.cginc"
#if defined(SHADER_STAGE_VERTEX)
VERTEX
#else
FRAGMENT
#endif
ENDHLSL
} } }
'''
    for k,v in [('PROPERTIES',props),('CULL','Cull '+cull),('ZWRITE','ZWrite '+('On' if depth.get('depthWrite') else 'Off')),
                ('BLEND',blend_state),('\nVERTEX\n','\n'+pair['vert']+'\n'),('\nFRAGMENT\n','\n'+pair['frag']+'\n')]:shader=shader.replace(k,v,1)
    if validate_shader is not None:
        validate_shader(shader)
    key=sha(shader.encode())[:32]
    done=_written.setdefault(str(Path(project).resolve()),{})
    if key in done and (Path(project)/done[key]).is_file():
        return done[key]
    asset=(destination or SHADERS+'Generated/'+key)+'.shader'
    dest=Path(project)/asset
    if dest.exists() and dest.read_text()!=shader.replace('IDENTITY',key,1):
        asset=(destination or SHADERS+'Generated/'+key)+'_'+key[:8]+'.shader'
        dest=Path(project)/asset
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(shader.replace('IDENTITY',key,1), newline='\n')
    done[key]=asset
    return asset
