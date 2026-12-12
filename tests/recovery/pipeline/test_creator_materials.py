"""Creator materials become Unity material assets; Creator built-in 2D effects use Unity's own rendering."""
import re

from grea.recovery.pipeline.creator_materials import (
    GRAY_SHADER, authored, builtin, gray_shader, write_material)

SHADER = '''Shader "GreaRecovery/CreatorEffect/x" {
Properties {
_MainTex ("_MainTex", 2D) = "white" {}
noiseTexture ("noiseTexture", 2D) = "white" {}
_GreaProperty_speed ("speed", Float) = 0
_GreaProperty_glowColor ("glowColor", Vector) = (0,0,0,0)
_GreaProperty_resolution ("resolution", Vector) = (0,0,0,0)
_StencilComp ("Stencil comparison", Float) = 8
}
SubShader { Pass {} } }
'''


def test_builtin_effects_map_to_unity_rendering():
    assert builtin({'_name': 'builtin-2d-sprite'}) == 'ui'
    assert builtin({'_name': 'builtin-clear-stencil'}) == 'ui'
    assert builtin({'_name': 'builtin-2d-gray-sprite'}) == 'gray'
    assert builtin({'_name': 'shader-2d-bgFlow'}) is None
    # 3D effects have no exact uGUI equivalent and stay translated.
    assert builtin({'_name': 'builtin-unlit'}) is None


def test_gray_shader_is_one_fixed_asset(tmp_path):
    assert gray_shader(tmp_path) == gray_shader(tmp_path) == GRAY_SHADER
    shader = tmp_path / GRAY_SHADER
    assert 'Shader "GreaRecovery/GraySprite"' in shader.read_text()
    assert re.search(r'^guid: [0-9a-f]{32}$', shader.with_name(shader.name + '.meta').read_text(), re.M)


def test_authored_values_use_translated_names_and_decode_colors(tmp_path):
    shader = 'Assets/Game/Content/Shaders/X/X.shader'
    (tmp_path / shader).parent.mkdir(parents=True)
    (tmp_path / shader).write_text(SHADER)
    image = 'Assets/Game/Content/Images/noise.png'
    (tmp_path / image).parent.mkdir(parents=True)
    (tmp_path / image).write_bytes(b'png')
    props = {'speed': 0.2, 'glowColor': {'__value_type__': 4, 'values': [4278255360]},
             'resolution': {'__value_type__': 0, 'values': [1920, 1080]},
             'noiseTexture': {'__uuid__': 'noise'}, 'unknown': 1}
    values, colors, pending = authored(tmp_path, shader, props, {'noise': image}.get)
    assert values['floats'] == {'_GreaProperty_speed': 0.2}
    assert values['vectors']['_GreaProperty_glowColor'] == [0, 1, 0, 1]
    assert values['vectors']['_GreaProperty_resolution'] == [1920, 1080, 0, 0]
    assert set(values['textures']) == {'noiseTexture'} and colors == ['glowColor'] and pending == ['unknown']

    path = write_material(tmp_path, 'Assets/Game/Content/Materials/X/glow.mat', 'glow', 'a' * 32, values, 'main:glow')
    text = (tmp_path / path).read_text()
    assert 'm_Shader: {fileID: 4800000, guid: ' + 'a' * 32 + ', type: 3}' in text
    assert '- _GreaProperty_speed: 0.2' in text and '- _GreaProperty_glowColor: {r: 0, g: 1, b: 0, a: 1}' in text
    assert 'm_Texture: {fileID: 2800000, guid: ' + values['textures']['noiseTexture'] in text
    assert 'mainObjectFileID: 2100000' in (tmp_path / (path + '.meta')).read_text()
