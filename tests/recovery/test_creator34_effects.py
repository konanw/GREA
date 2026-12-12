import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from grea.recovery.pipeline.creator34_effects import translate
from grea.recovery.pipeline import creator_loadable_assets


def effect():
    return {
        'techniques': [{'passes': [{
            'program': 'ui',
            'rasterizerState': {'cullMode': 0},
            'depthStencilState': {'depthTest': False, 'depthWrite': False},
            'blendState': {'targets': [{'blend': True, 'blendSrc': 2, 'blendDst': 4,
                                        'blendDstAlpha': 4}]},
        }]}],
        'shaders': [{'name': 'ui', 'defines': [{'name': 'USE_LOCAL', 'type': 'boolean'}], 'glsl1': {
            'vert': '''attribute vec3 a_position; attribute vec2 a_texCoord;
                uniform mat4 cc_matViewProj; varying vec2 uv;
                void main() { uv = a_texCoord; gl_Position = cc_matViewProj * vec4(a_position, 1.0); }''',
            'frag': '''uniform sampler2D cc_spriteTexture; varying vec2 uv;
                void main() { vec4 c = texture2D(cc_spriteTexture, uv); c.rgb *= 0.25; c.a *= 0.4; gl_FragColor = c; }''',
        }}],
    }


def material():
    return {'_defines': [{}], '_props': [{}], '_states': [{
        'blendState': {'targets': [{}]}, 'depthStencilState': {}, 'rasterizerState': {},
    }]}


@pytest.mark.skipif(not shutil.which('glslangValidator') or not shutil.which('spirv-cross'), reason='shader providers required')
def test_translates_creator3_enums_and_sprite_sampler_without_mutating_input():
    source = effect()
    with TemporaryDirectory() as folder:
        root = Path(folder)
        name = translate(root, material(), source)
        shader = (root / name).read_text()
        assert 'Blend SrcAlpha OneMinusSrcAlpha, One OneMinusSrcAlpha' in shader
        assert '_MainTex.Sample(sampler_MainTex,' in shader
        assert 'a_texCoord : TEXCOORD0' in shader
        assert translate(root, material(), source) == name
        assert 'cc_spriteTexture' in source['shaders'][0]['glsl1']['frag']


def test_refuses_unsupported_creator3_state_instead_of_guessing():
    cases = []
    data = effect(); data['techniques'][0]['passes'][0]['depthStencilState'].pop('depthTest'); cases.append((data, material(), 'depth'))
    data = effect(); data['techniques'][0]['passes'][0]['blendState']['targets'][0]['blendSrc'] = 10; cases.append((data, material(), 'blend factor'))
    data = effect(); data['techniques'][0]['passes'][0]['blendState']['targets'][0]['blendColorMask'] = 3; cases.append((data, material(), 'color mask'))
    data = effect(); data['techniques'][0]['passes'][0]['rasterizerState']['cullMode'] = 2; cases.append((data, material(), 'cull mode'))
    data = material(); data['_defines'] = [{'USE_LOCAL': True}]; cases.append((effect(), data, 'local-transform'))
    data = material(); data['_props'] = [{'gain': 2}]; cases.append((effect(), data, 'property overrides'))
    data = material(); data['_states'][0]['rasterizerState']['cullMode'] = 1; cases.append((effect(), data, 'state overrides'))
    data = material(); data['_defines'] = [{'OTHER': True}]; cases.append((effect(), data, 'shader define'))
    data = effect(); data['shaders'][0]['glsl1']['frag'] = '#if UNKNOWN_ENGINE_MACRO\n#endif\n' + data['shaders'][0]['glsl1']['frag']; cases.append((data, material(), 'unpinned define'))
    with TemporaryDirectory() as folder:
        for source, mat, reason in cases:
            with pytest.raises(ValueError, match=reason):
                translate(Path(folder), mat, source)
        assert not (Path(folder) / 'Assets').exists()


@pytest.mark.skipif(not shutil.which('glslangValidator') or not shutil.which('spirv-cross'), reason='shader providers required')
def test_unbound_engine_uniform_is_rejected_before_shader_publication(tmp_path):
    source = effect()
    source['shaders'][0]['glsl1']['frag'] = '''uniform vec3 cc_cameraPos; varying vec2 uv;
        void main() { gl_FragColor = vec4(cc_cameraPos, 1.0); }'''
    with pytest.raises(ValueError, match='unbound Creator 3 engine uniforms'):
        translate(tmp_path, material(), source)
    assert not (tmp_path / 'Assets').exists()


@pytest.mark.skipif(not shutil.which('glslangValidator') or not shutil.which('spirv-cross'), reason='shader providers required')
def test_unbound_material_uniform_is_rejected_before_shader_publication(tmp_path):
    source = effect()
    source['shaders'][0]['glsl1']['frag'] = '''uniform float gain; varying vec2 uv;
        void main() { gl_FragColor = vec4(gain, uv.x, uv.y, 1.0); }'''
    with pytest.raises(ValueError, match='unbound Creator 3 material uniforms'):
        translate(tmp_path, material(), source)
    assert not (tmp_path / 'Assets').exists()


@pytest.mark.skipif(not shutil.which('glslangValidator') or not shutil.which('spirv-cross'), reason='shader providers required')
def test_bundle_publishes_supported_shader_and_reports_unsupported_material(tmp_path):
    (tmp_path / 'Assets/Game/Scripts/SourcePackage/Unity').mkdir(parents=True)
    good = dict(material(), _effectAsset={'__uuid__': 'effect'})
    bad = dict(material(), _effectAsset={'__uuid__': 'effect'}, _props=[{'gain': 2}])
    def asset(kind, key, body):
        return dict(kind=kind, sourceId='ui:'+key, bundle='ui', key=key,
                    document={'root': 0, 'instances': [body]})
    source = dict(sourceProfile='cocos-3.4.1-bundle', conversionBaseline='3.8', assets=[
        asset('cc.EffectAsset', 'effect', effect()),
        asset('cc.Material', 'good', good), asset('cc.Material', 'bad', bad),
    ])
    report = creator_loadable_assets.install(tmp_path, source, [], tmp_path, [])
    entries = {item['uuid']: item for item in json.loads((tmp_path / report['index']).read_text())['entries']}
    assert entries['good']['storage'] == 'material'
    assert (tmp_path / entries['good']['shader']).is_file()
    assert entries['effect']['storage'] == 'effect'
    assert entries['effect']['techniqueShaders'] == [entries['good']['shader']]
    assert 'bad' not in entries
    assert 'property overrides' in report['pendingEffectPasses34']['ui:bad']
    assert report['creator34MaterialShaders'] == dict(translated=1, runtimeBinding='not_run', nativeBinding='not_run')
