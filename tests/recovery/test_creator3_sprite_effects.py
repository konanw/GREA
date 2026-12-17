"""Creator 3.x 2D sprite effects become Unity UI shaders with the material's values."""
import copy
import re

import pytest

from grea.recovery.shader import creator3_sprite_effects as effects

VERT = '''
precision highp float;
uniform highp mat4 cc_matViewProj;
attribute vec3 a_position;
attribute vec2 a_texCoord;
attribute vec4 a_color;
varying vec4 color;
varying vec2 uv0;
vec4 vert () {
  vec4 pos = vec4(a_position, 1);
  pos = cc_matViewProj * pos;
  uv0 = a_texCoord;
  color = a_color;
  return pos;
}
void main() { gl_Position = vert(); }'''
FRAG = '''
precision highp float;
varying vec4 color;
varying vec2 uv0;
uniform sampler2D cc_spriteTexture;
uniform vec2 center;
uniform float round; // an HLSL intrinsic name
#if USE_GRAY
  uniform float amount;
#endif
vec4 frag () {
  vec4 o = texture2D(cc_spriteTexture, uv0);
  #if USE_GRAY
    o.rgb = mix(o.rgb, vec3(mod(o.r, 1.0)), amount);
  #endif
  if (distance(uv0, center) < round) discard;
  return o * color;
}
void main() { gl_FragColor = frag(); }'''


def effect(**changes):
    render_pass = dict(program='fx|vs|fs', blendState=dict(targets=[dict(blend=True, blendSrc=2, blendDst=4, blendDstAlpha=4)]),
                       properties=dict(center=dict(type=14, value=[.5, .5]), round=dict(type=13, value=[.1]),
                                       amount=dict(type=13, value=[1])))
    record = dict(__type__='cc.EffectAsset', techniques=[dict(passes=[render_pass])],
                  shaders=[dict(name='fx|vs|fs', defines=[dict(name='USE_GRAY')], glsl1=dict(vert=VERT, frag=FRAG))])
    record['shaders'][0]['glsl1'].update(changes)
    return record


def material(**values):
    return dict(__type__='cc.Material', _effectAsset={'__uuid__': 'fx'}, _defines=[{}], _props=[{}], _states=[{}], **values)


def test_source_names_defaults_and_coordinates_are_kept():
    shader, values = effects.translate(effect(), material(), 'Grea/Recovered/fx')
    assert values == dict(center=[.5, .5], round=[.1], amount=[1.0])
    assert '#define USE_GRAY 0' in shader and 'Blend SrcAlpha OneMinusSrcAlpha, One OneMinusSrcAlpha' in shader
    assert '_round ("round", Float) = 0.1' in shader and '_center ("center", Vector) = (0.5, 0.5, 0, 0)' in shader
    body = shader[shader.index('float4 frag ()'):]
    assert 'distance(uv0, _center) < _round' in body and 'greaTexture(_MainTex, uv0)' in body
    assert 'lerp(o.rgb, greaVec3(greaMod(o.r, 1.0)), _amount)' in body
    assert 'uv0 = float2(i.texcoord.x, 1 - i.texcoord.y);' in shader and 'color = i.tint;' in shader
    assert 'UNITY_UI_CLIP_RECT' in shader and 'Stencil' in shader
    assert not re.search(r'\b(vec[234]|texture2D|precision|varying|uniform)\b|@@', shader)


def test_material_values_override_the_effect():
    record = material()
    record.update(_defines=[dict(USE_GRAY=True)], _props=[dict(round=.3, center={'__value_type__': 0, 'values': [.2, .4]})],
                  _states=[dict(blendState=dict(targets=[dict(blendDst=1)]))])
    shader, values = effects.translate(effect(), record, 'fx')
    assert (values['round'], values['center']) == ([.3], [.2, .4])
    assert '#define USE_GRAY 1' in shader and 'Blend SrcAlpha One, One OneMinusSrcAlpha' in shader
    text = effects.material_text('fx', 'a' * 32, values)
    assert '- _round: 0.3' in text and '- _center: {r: 0.2, g: 0.4, b: 0, a: 0}' in text and 'guid: ' + 'a' * 32 in text


@pytest.mark.parametrize('change, reason', [
    (dict(vert=VERT.replace('return pos;', 'pos.x += 1.0; return pos;')), 'vertex stage'),
    (dict(frag=FRAG.replace('uniform vec2 center;', 'uniform vec2 center; mat4 m;')), 'unsupported GLSL'),
    (dict(frag=FRAG.replace('uniform vec2 center;', 'uniform vec2 center;\nuniform vec4 cc_time;')), 'cc_time'),
    (dict(frag=FRAG.replace('uniform vec2 center;', 'uniform vec2 center;\nuniform sampler2D noise;')), 'noise'),
    (dict(frag=FRAG.replace('gl_FragColor = frag();', 'gl_FragColor = frag() * 2.0;')), 'fragment entry'),
    (dict(frag=None), 'no GLSL'),
])
def test_other_shapes_are_refused(change, reason):
    with pytest.raises(effects.UnsupportedEffect, match=reason):
        effects.translate(effect(**change), material(), 'fx')


def test_unknown_material_data_is_refused():
    for change in (dict(_props=[dict(other=1)]), dict(_props=[dict(round='1')]), dict(_techIdx=2)):
        with pytest.raises(effects.UnsupportedEffect):
            effects.translate(effect(), dict(material(), **change), 'fx')
    multiple = effect()
    multiple['techniques'][0]['passes'].append(copy.deepcopy(multiple['techniques'][0]['passes'][0]))
    with pytest.raises(effects.UnsupportedEffect, match='one pass'):
        effects.translate(multiple, material(), 'fx')


def test_plan_and_files(tmp_path):
    def asset(kind, uuid, record, name):
        return dict(sourceId='main:' + uuid, kind=kind, logicalPath=name, document=dict(root=0, instances=[record]))
    broken = dict(material(), _effectAsset={'__uuid__': 'missing'})
    rows, gaps = effects.plan([asset('cc.EffectAsset', 'fx', effect(), 'effect/fx'),
                               asset('cc.Material', 'one', material(), 'look/glow'),
                               asset('cc.Material', 'two', material(), 'look/Glow'),
                               asset('cc.Material', 'bad', broken, 'look/bad')],
                              {'main:one', 'main:two', 'main:bad', 'main:none'}, 'sample')
    assert set(rows) == {'main:one', 'main:two'} and set(gaps) == {'main:bad', 'main:none'}
    # Names that differ only by case would be one file on a case-insensitive disk.
    assert len({row['materialPath'].casefold() for row in rows.values()}) == 2
    effects.emit(rows.values(), tmp_path)
    row = rows['main:one']
    shader = tmp_path / row['shaderPath']
    assert shader.is_file() and row['shaderGuid'] in (tmp_path / (row['shaderPath'] + '.meta')).read_text()
    assert row['shaderGuid'] in (tmp_path / row['materialPath']).read_text()
