import re
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from grea.recovery.pipeline.creator24_effects import translate


def effect():
    return {
        'techniques': [{'passes': [{
            'program': 'quad',
            'blendState': {'targets': [{'blend': True, 'blendSrc': 1, 'blendDst': 771}]},
            'rasterizerState': {'cullMode': 0},
        }]}],
        'shaders': [{'name': 'quad', 'glsl1': {
            'vert': """
                attribute float a_index;
                uniform mat4 cc_matViewProj;
                varying vec2 v_pos;
                varying vec4 v_color;
                void main() {
                    v_pos = vec2(a_index, 0.0);
                    v_color = vec4(1.0);
                    gl_Position = cc_matViewProj * vec4(v_pos, 0.0, 1.0);
                }
            """,
            'frag': """
                uniform sampler2D atlas;
                varying vec4 v_color;
                varying vec2 v_pos;
                void main() { gl_FragColor = texture2D(atlas, v_pos) * v_color; }
            """,
        }}],
    }


class Creator24EffectsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('glslangValidator') and shutil.which('spirv-cross'), 'shader providers required')
    def test_top_left_color_sampling_does_not_change_vertex_data_fetch(self):
        source = effect()
        code = source['shaders'][0]['glsl1']
        code['vert'] = code['vert'].replace('attribute float a_index;', 'attribute float a_index; uniform sampler2D data;')
        code['vert'] = code['vert'].replace('v_color = vec4(1.0);', 'v_color = texture2DLod(data, v_pos, 0.0);')
        with TemporaryDirectory() as folder:
            project = Path(folder)
            plain = (project / translate(project, {}, source)).read_text()
            adapted = (project / translate(project, {}, source, fragment_texture_origin='top-left')).read_text()
        plain_vertex, plain_fragment = plain.split('#else', 1)
        vertex, fragment = adapted.split('#else', 1)
        self.assertEqual(vertex.split('#if defined(SHADER_STAGE_VERTEX)')[1],
                         plain_vertex.split('#if defined(SHADER_STAGE_VERTEX)')[1])
        self.assertIn('data.SampleLevel(', vertex)
        self.assertIn('= 1', vertex.split('Top-left fragment samples', 1)[1].splitlines()[0])
        self.assertIn('greaFragmentUV(', fragment)
        self.assertIn('1.0f - uv.y', fragment)
        self.assertNotIn('greaFragmentUV(', plain_fragment)
    @unittest.skipUnless(shutil.which('glslangValidator') and shutil.which('spirv-cross'), 'shader providers required')
    def test_publish_linked_source_effect_and_separate_alpha_blend(self):
        with TemporaryDirectory() as folder:
            project = Path(folder)
            name = translate(project, {}, effect())
            shader = (project / name).read_text()
            self.assertIn('a_index : TEXCOORD0', shader)
            self.assertIn('Blend One OneMinusSrcAlpha, SrcAlpha OneMinusSrcAlpha', shader)
            self.assertIn('sampleratlas', shader)
            for varying in ('v_pos', 'v_color'):
                semantics = re.findall(r'\b' + varying + r' : (TEXCOORD\d+)', shader)
                self.assertEqual(len(semantics), 2)
                self.assertEqual(semantics[0], semantics[1])
            self.assertEqual(translate(project, {}, effect()), name)

    @unittest.skipUnless(shutil.which('glslangValidator') and shutil.which('spirv-cross'), 'shader providers required')
    def test_second_technique_uses_first_pass_data_and_preserves_sprite_uniforms(self):
        source = effect()
        render_pass = {'program': 'sprite', 'properties': {'offset': {'value': 2}, 'resolution': {'value': [8, 16]}}}
        source['techniques'].append({'passes': [render_pass]})
        source['shaders'].append({'name': 'sprite', 'glsl1': {
            'vert': '''attribute vec3 a_position; attribute vec2 a_uv0; varying vec2 uv;
                uniform mat4 cc_matViewProj; uniform vec2 resolution; uniform float offset;
                void main() { uv = a_uv0 + offset / resolution; gl_Position = cc_matViewProj * vec4(a_position, 1.0); }''',
            'frag': '''varying vec2 uv;
                #if USE_TEXTURE
                uniform lowp sampler2D texture;
                #endif
                void main() {
                #if USE_TEXTURE
                    gl_FragColor = texture2D(texture, uv);
                #else
                    gl_FragColor = vec4(1.0);
                #endif
                }''',
        }})
        material = {'_techniqueIndex': 1, '_techniqueData': {'0': {'defines': {'USE_TEXTURE': True}}}}
        with TemporaryDirectory() as folder:
            project = Path(folder)
            name = translate(project, material, source)
            shader = (project / name).read_text()
            self.assertIn('_MainTex.Sample(sampler_MainTex,', shader)
            self.assertIn('_GreaProperty_offset ("offset", Float) = 2', shader)
            self.assertIn('_GreaProperty_resolution ("resolution", Vector) = (8,16,0,0)', shader)
            self.assertIn('uniform float _GreaProperty_offset;', shader)
            self.assertIn('transpose(UNITY_MATRIX_MVP)', shader)
            material['_techniqueData']['0']['defines']['USE_TEXTURE'] = False
            plain = translate(project, material, source)
            self.assertNotEqual(plain, name)
            self.assertNotIn('_MainTex.Sample', (project / plain).read_text())

    def test_unsupported_pass_or_missing_compiler_leaves_no_shader(self):
        with TemporaryDirectory() as folder:
            project = Path(folder)
            source = effect()
            source['techniques'][0]['passes'] *= 2
            with self.assertRaisesRegex(ValueError, 'multiple render passes'):
                translate(project, {}, source)
            with patch('shutil.which', return_value=None), self.assertRaisesRegex(ValueError, 'required'):
                translate(project, {}, effect())
            for data,reason in (({'techniques':[None]},'unknown technique'),({'techniques':[{'passes':[None]}]},'missing render pass'),
                                ({'shaders':['external-program']},'missing GLSL')):
                with self.subTest(data=data), self.assertRaisesRegex(ValueError,reason):
                    translate(project,{},dict(effect(),**data))
            self.assertFalse((project / 'Assets').exists())
