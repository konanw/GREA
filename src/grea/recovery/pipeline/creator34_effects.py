"""Translate the explicitly supported Creator 3.4.1 UI effect subset."""

import copy
import re

from .creator24_effects import translate as translate_glsl


# Creator 3 GFX uses its own enums, not the GL constants in Creator 2.
_BLEND = {0: 0, 1: 1, 2: 770, 3: 772, 4: 771, 5: 773,
          6: 768, 7: 774, 8: 769, 9: 775}


def _one_pass(value, field):
    if value is None:
        return {}
    if not isinstance(value, list) or len(value) > 1 or any(not isinstance(x, dict) for x in value):
        raise ValueError('unsupported Creator 3 material ' + field)
    return value[0] if value else {}


def _empty_override(value):
    if isinstance(value, dict):
        return all(_empty_override(v) for v in value.values())
    if isinstance(value, list):
        return all(_empty_override(v) for v in value)
    return False


def _only_keys(value, allowed, message):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError(message)


def translate(project, material, effect, destination=None):
    """Compile one source pass; unsupported source state is rejected explicitly.

    This emits a shader only. Asset publication and native material binding are
    separate work and are not implied by a successful translation.
    """
    if not isinstance(material, dict) or not isinstance(effect, dict):
        raise ValueError('invalid Creator 3 effect or material')
    defines = _one_pass(material.get('_defines'), 'defines')
    if not _empty_override(_one_pass(material.get('_states'), 'states')):
        raise ValueError('Creator 3 material state overrides are not supported')
    if not _empty_override(_one_pass(material.get('_props'), 'properties')):
        raise ValueError('Creator 3 material property overrides are not supported')
    if defines.get('USE_LOCAL'):
        raise ValueError('Creator 3 local-transform variant is not supported')
    if defines.get('USE_INSTANCING'):
        raise ValueError('Creator 3 instancing variant is not supported')
    technique = material.get('_techIdx', 0)
    steps = effect.get('techniques')
    if not isinstance(steps, list) or type(technique) is not int or not 0 <= technique < len(steps):
        raise ValueError('unknown Creator 3 technique')
    source = copy.deepcopy(effect)
    step = source['techniques'][technique]
    if not isinstance(step, dict) or not isinstance(step.get('passes'), list) or len(step['passes']) != 1:
        raise ValueError('Creator 3 effect requires one pass')
    render_pass = step['passes'][0]
    _only_keys(render_pass, ('program', 'properties', 'blendState', 'depthStencilState', 'rasterizerState'),
               'unsupported Creator 3 pass state')
    depth = render_pass.get('depthStencilState', {})
    _only_keys(depth, ('depthTest', 'depthWrite', 'stencilTestFront', 'stencilTestBack'),
               'unsupported Creator 3 depth or stencil state')
    # Both depth flags default to true in Creator 3.4.1; UI uses explicit false.
    if depth.get('depthTest', True) is not False or depth.get('depthWrite', True) is not False or \
            depth.get('stencilTestFront', False) is not False or depth.get('stencilTestBack', False) is not False:
        raise ValueError('Creator 3 source depth or stencil is not supported')
    raster = render_pass.get('rasterizerState', {})
    _only_keys(raster, ('cullMode',), 'unsupported Creator 3 rasterizer state')
    cull = raster.get('cullMode', 2)
    if type(cull) is not int or cull != 0:
        raise ValueError('Creator 3 cull mode has not been verified')
    render_pass['rasterizerState'] = {'cullMode': 0}
    state = render_pass.get('blendState', {})
    _only_keys(state, ('targets',), 'unsupported Creator 3 blend state')
    targets = state.get('targets', [{}])
    if not isinstance(targets, list) or len(targets) != 1:
        raise ValueError('Creator 3 effect requires one blend target')
    target = targets[0]
    _only_keys(target, ('blend', 'blendSrc', 'blendDst', 'blendSrcAlpha', 'blendDstAlpha',
                        'blendEq', 'blendAlphaEq', 'blendColorMask'), 'unsupported Creator 3 blend target')
    if target.get('blendEq', 0) != 0 or target.get('blendAlphaEq', 0) != 0 or target.get('blendColorMask', 15) != 15:
        raise ValueError('unsupported Creator 3 blend equation or color mask')
    mapped = {'blend': target.get('blend', False)}
    if type(mapped['blend']) is not bool:
        raise ValueError('unsupported Creator 3 blend switch')
    for name, default in (('blendSrc', 1), ('blendDst', 0), ('blendSrcAlpha', 1), ('blendDstAlpha', 0)):
        factor = target.get(name, default)
        if type(factor) is not int or factor not in _BLEND:
            raise ValueError('unsupported Creator 3 blend factor')
        mapped[name] = _BLEND[factor]
    render_pass['blendState'] = {'targets': [mapped]}
    programs = [p for p in source.get('shaders', []) if isinstance(p, dict) and p.get('name') == render_pass.get('program')]
    if len(programs) != 1 or not isinstance(programs[0].get('glsl1'), dict):
        raise ValueError('missing Creator 3 GLSL ES 1.00 program')
    declarations = {d.get('name'):d for d in programs[0].get('defines', []) if isinstance(d, dict)}
    names = set(declarations)
    if set(defines) - names:
        raise ValueError('unknown Creator 3 shader define')
    for stage in ('vert', 'frag'):
        text = programs[0]['glsl1'].get(stage)
        if not isinstance(text, str):
            raise ValueError('missing Creator 3 shader stage')
        conditions = re.findall(r'^\s*#\s*(?:if|elif|ifdef|ifndef)\s+([^\n]+)', text, re.M)
        used = {name for condition in conditions for name in re.findall(r'\b[A-Za-z_]\w*\b', condition)}
        used -= {'defined', 'true', 'false'}
        if used - names or any(declarations[name].get('type') != 'boolean' and name not in defines for name in used):
            raise ValueError('Creator 3 shader has an unpinned define')
        if re.search(r'\bsampler2D\s+cc_spriteTexture\b', text):
            if re.search(r'\b(?:texture|_MainTex)\b', text):
                raise ValueError('Creator 3 sprite sampler collides with Unity texture name')
            programs[0]['glsl1'][stage] = re.sub(r'\bcc_spriteTexture\b', 'texture', text)
    adapter = {'_techniqueIndex': technique, '_techniqueData': {'0': {'defines': defines}}}
    def validate(shader):
        # Built-in matrices and other engine globals need real host bindings.
        # The stock view-projection uniform is already replaced by Unity's MVP.
        unbound = sorted(set(re.findall(r'\buniform\s+\w+\s+(cc_\w+)\s*;', shader)))
        if unbound:
            raise ValueError('unbound Creator 3 engine uniforms: '+', '.join(unbound))
        uniforms = set(re.findall(r'\buniform\s+\w+\s+(\w+)\s*;', shader))
        missing = sorted(name for name in uniforms if not name.startswith('_GreaProperty_'))
        if missing:
            raise ValueError('unbound Creator 3 material uniforms: '+', '.join(missing))
        textures = set(re.findall(r'\bTexture2D<[^>]+>\s+(\w+)\s*;', shader))
        if textures - {'_MainTex'}:
            raise ValueError('unbound Creator 3 material textures: '+', '.join(sorted(textures - {'_MainTex'})))
    return translate_glsl(project, adapter, source, validate_shader=validate, destination=destination)
