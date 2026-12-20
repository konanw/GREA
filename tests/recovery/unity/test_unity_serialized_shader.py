import json
import struct
import subprocess
import sys
from argparse import Namespace

import pytest

lz4 = pytest.importorskip('lz4.block')
pytest.importorskip('UnityPy')

from grea.recovery.unity import unity_serialized_shader as serialized  # noqa: E402
from grea.recovery.unity.unity_gles_shader import program_path, shaderlab  # noqa: E402

GLES3 = '''#ifdef VERTEX
#version 300 es
uniform vec4 hlslcc_mtx4x4unity_ObjectToWorld[4];
uniform vec4 hlslcc_mtx4x4unity_MatrixVP[4];
in highp vec4 in_POSITION0;
in highp vec2 in_TEXCOORD0;
out highp vec2 vs_TEXCOORD0;
void main(){ gl_Position = in_POSITION0; vs_TEXCOORD0 = in_TEXCOORD0; }
#endif
#ifdef FRAGMENT
#version 300 es
uniform lowp sampler2D _MainTex;
uniform mediump vec4 _Color;
in highp vec2 vs_TEXCOORD0;
layout(location = 0) out mediump vec4 SV_Target0;
void main(){ SV_Target0 = texture(_MainTex, vs_TEXCOORD0) * _Color; }
#endif
'''
GLES2 = GLES3.replace('#version 300 es\n', '#version 100\n').replace('in highp', 'attribute highp', 2) \
    .replace('out highp vec2', 'varying highp vec2').replace('in highp vec2 vs', 'varying highp vec2 vs') \
    .replace('layout(location = 0) out mediump vec4 SV_Target0;', '#define SV_Target0 gl_FragData[0]') \
    .replace('texture(', 'texture2D(')


def subprogram(code, gpu):
    data = code.encode() + b'\0'
    body = struct.pack('<ii', 202012090, gpu) + b'\0' * 16 + struct.pack('<i', 0)
    body += struct.pack('<i', len(data)) + data
    return body + b'\0' * (-len(body) % 4)


def blob_for(programs, gpu):
    """One-segment LZ4 program table in Unity's segmented blob layout."""
    header = 4 + 12 * len(programs)
    payload, entries = b'', []
    for code in programs:
        raw = subprogram(code, gpu)
        entries.append((header + len(payload), len(raw), 0))
        payload += raw
    table = struct.pack('<I', len(programs)) + b''.join(struct.pack('<III', *e) for e in entries) + payload
    return lz4.compress(table, store_size=False), len(table)


GLES3_PROGRAMS = [GLES3, GLES3.replace('* _Color', '* _Color * 2.0')]


def state_yaml(pad):
    def value(name, val, depth, label="'<noninit>'"):
        at = ' ' * depth
        return f'{at}{name}:\n{at}  val: {val}\n{at}  name: {label}\n'
    return (f'{" " * pad}serializedVersion: 2\n{" " * pad}m_Name: \n{" " * pad}rtBlend0:\n'
            + ''.join(value(k, v, pad + 2) for k, v in (('srcBlend', 5), ('destBlend', 10), ('srcBlendAlpha', 1),
                                                        ('destBlendAlpha', 0), ('colMask', 15)))
            + value('culling', 0, pad, '_Cull') + value('zTest', 4, pad) + value('zWrite', 0, pad)
            + f'{" " * pad}stencilOp:\n'
            + ''.join(value(k, v, pad + 2) for k, v in (('pass', 0), ('fail', 0), ('zFail', 0), ('comp', 8)))
            + value('stencilReadMask', 255, pad) + value('stencilWriteMask', 255, pad) + value('stencilRef', 0, pad)
            + f'{" " * pad}gpuProgramID: 1234\n{" " * pad}m_Tags:\n{" " * pad}  tags:\n'
            f'{" " * pad}    LightMode: Always\n')


def shader_asset(name, passes, platforms=(), blob=b'', lengths=(), default='0.1'):
    """Unity-style text Shader; ``passes`` lists [(gpu, blob_index, keyword_hex)] per pass."""
    body = []
    for programs in passes:
        groups = ''.join(('          - - ' if j == 0 else '            - ') + f'm_BlobIndex: {i}\n'
                         f'              m_KeywordIndices: {k}\n              m_ShaderRequirements: 33\n'
                         f'              m_GpuProgramType: {g}\n' for j, (g, i, k) in enumerate(programs))
        body.append('      - m_State:\n' + state_yaml(10)
                    + '        progVertex:\n          m_SubPrograms: []\n          m_PlayerSubPrograms:\n'
                    + '          - []\n' + groups
                    + '          m_ParameterBlobIndices:\n          - \n          - 00000000\n'
                    + '        m_Type: 0\n        m_UseName: \n        m_Name: \n')
    hexes = lambda vals: ''.join(struct.pack('<I', v).hex() for v in vals)  # noqa: E731
    return (f'%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!48 &4800000\nShader:\n'
            f'  m_ObjectHideFlags: 0\n  m_Name: {name}\n  serializedVersion: 4\n  m_ParsedForm:\n'
            '    m_PropInfo:\n      m_Props:\n      - m_Name: _MainTex\n        m_Description: \'It\'\'s main\'\n'
            '        m_Attributes: []\n        m_Type: 4\n        m_Flags: 0\n'
            + ''.join(f"        'm_DefValue[{i}]': {default if i == 0 else 0}\n" for i in range(4))
            + '        m_DefTexture:\n          m_DefaultName: white\n          m_TexDim: 2\n'
            '      - m_Name: _Color\n        m_Description: Tint\n        m_Attributes:\n        - HDR\n'
            '        m_Type: 0\n        m_Flags: 0\n'
            + ''.join(f"        'm_DefValue[{i}]': 1\n" for i in range(4))
            + '        m_DefTexture:\n          m_DefaultName: \n          m_TexDim: 1\n'
            '    m_SubShaders:\n    - m_Passes:\n' + ''.join(body)
            + '      m_Tags:\n        tags:\n          QUEUE: Transparent\n          RenderType: Transparent\n'
            '      m_LOD: 0\n    m_KeywordNames:\n    - _ALPHA\n    - _BETA\n'
            f'    m_KeywordFlags: 00y\n    m_Name: {name}\n    m_CustomEditorName: \n    m_FallbackName: \n'
            '    m_Dependencies: []\n'
            f'  platforms: {hexes(platforms)}\n  offsets:\n' + ''.join(f'  - {hexes([0])}\n' for _ in platforms)
            + '  compressedLengths:\n' + ''.join(f'  - {hexes([n])}\n' for n, _ in lengths)
            + '  decompressedLengths:\n' + ''.join(f'  - {hexes([n])}\n' for _, n in lengths)
            + f'  compressedBlob: {blob.hex()}\n  m_Dependencies:\n  - {{fileID: 4800000, guid: {"0" * 32}, type: 2}}\n')


def write_asset(root, relative, text, guid):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.with_name(path.name + '.meta').write_text(
        f'fileFormatVersion: 2\nguid: {guid}\nNativeFormatImporter:\n  mainObjectFileID: 4800000\n'
        '  assetBundleName: shared.ab\n  assetBundleVariant: \n')
    return path


def compiled_asset(name='Fixture/Tint'):
    blob, size = blob_for(GLES3_PROGRAMS, 4)
    return shader_asset(name, [[(4, 0, ''), (4, 1, '0000')]], platforms=[9], blob=blob, lengths=[(len(blob), size)])


def test_shader_promotion_stabilizes_guid_and_remaps_only_main_pointer(tmp_path, monkeypatch):
    from grea.recovery.unity import unity_shader_export

    form, blob = serialized.from_text_asset_text(compiled_asset())
    identity = serialized.form_identity(form)
    origin = dict(containerSha256='c' * 64, serializedFile='CAB-fixture', pathId='42')
    monkeypatch.setattr(unity_shader_export, '_sources', lambda _: ({identity: [(origin, form, blob)]}, []))
    results = []
    for i, guid in enumerate(('a' * 32, 'b' * 32)):
        project = tmp_path / str(i)
        old = write_asset(project, 'Assets/Resources/tint.asset', compiled_asset(), guid)
        mat = write_asset(project, 'Assets/mat.mat',
                          f'%YAML 1.1\n  m_Shader: {{fileID: 4800000, guid: {guid}, type: 2}}\n'
                          f'  m_Other: {{fileID: 12, guid: {guid}, type: 2}}\n', 'd' * 32)
        result = unity_shader_export.promote(project, [])
        [entry] = result['shaders']
        assert result['referencesRewritten'] == 1
        assert entry['sources'] == [origin]
        assert not old.exists()
        assert old.with_suffix('.shader').is_file()
        assert f"m_Shader: {{fileID: 4800000, guid: {entry['guid']}, type: 3}}" in mat.read_text()
        assert f'm_Other: {{fileID: 12, guid: {guid}, type: 2}}' in mat.read_text()
        results.append(entry['guid'])
    assert results[0] == results[1]


def test_shader_promotion_rejects_same_name_and_conflicting_programs():
    from grea.recovery.unity.unity_shader_export import select_program

    form, blob = serialized.from_text_asset_text(compiled_asset())
    stripped, stripped_blob = serialized.from_text_asset_text(
        shader_asset('Fixture/Tint', [[(4, 0, ''), (4, 1, '0000')]]))
    wrong = json.loads(json.dumps(form))
    wrong['m_PropInfo']['m_Props'][1]['m_Type'] = 1
    with pytest.raises(ValueError, match='No exact authored form'):
        select_program(stripped, stripped_blob, [({}, wrong, blob)])
    altered, size = blob_for([GLES3, GLES3.replace('* _Color', '* _Color * 3.0')], 4)
    other = dict(blob, compressedBlob=altered, compressedLengths=[[len(altered)]], decompressedLengths=[[size]])
    with pytest.raises(ValueError, match='conflicting GLES programs'):
        select_program(stripped, stripped_blob, [({'pathId': '1'}, form, blob), ({'pathId': '2'}, form, other)])


def test_shaderlab_preserves_texture_dimension_and_true_integer_type():
    from grea.recovery.unity.unity_gles_shader import prop

    form, _ = serialized.from_text_asset_text(compiled_asset())
    texture = form['m_PropInfo']['m_Props'][0]
    cubemap = dict(texture, m_DefTexture=dict(texture['m_DefTexture'], m_TexDim=4))
    assert ', Cube)' in prop(cubemap)
    assert ', any)' in prop(dict(texture, m_DefTexture=dict(texture['m_DefTexture'], m_TexDim=1)))
    with pytest.raises(ValueError, match='Unsupported texture dimension'):
        prop(dict(texture, m_DefTexture=dict(texture['m_DefTexture'], m_TexDim=9)))
    integer = dict(texture, m_Type=5, **{'m_DefValue[0]': 2})
    assert ', Integer) = 2' in prop(integer)
    with pytest.raises(ValueError, match='Invalid serialized property'):
        prop(dict(integer, **{'m_DefValue[0]': 2.5}))


def test_text_asset_reader_normalizes_unity_yaml_and_programs():
    class_id, document = serialized.load_unity_yaml_object(compiled_asset())
    assert class_id == 48 and document['Shader']['m_Dependencies'][0]['type'] == '2'
    form, blob = serialized.from_text_asset_text(compiled_asset())
    props = form['m_PropInfo']['m_Props']
    assert props[0]['m_DefValue[0]'] == 0.1 and props[1]['m_Attributes'] == ['HDR']
    passes = form['m_SubShaders'][0]['m_Passes']
    group = passes[0]['progVertex']['m_PlayerSubPrograms'][1]
    assert [v['m_KeywordIndices'] for v in group] == [[], [0]]
    assert form['m_SubShaders'][0]['m_Tags']['tags'] == [['QUEUE', 'Transparent'], ['RenderType', 'Transparent']]
    assert blob['platforms'] == [9]
    programs = serialized.extract_programs(form, blob)
    assert programs == {4: dict(enumerate(GLES3_PROGRAMS))}
    code, counts = shaderlab(form, lambda index, gpu: programs[gpu][index])
    assert counts == [2]
    assert '#pragma multi_compile_local __ _ALPHA' in code and 'It\'s main' in code


def test_form_identity_ignores_serializer_differences_but_not_authored_values():
    form, _ = serialized.from_text_asset_text(compiled_asset())
    widened = json.loads(json.dumps(form))
    widened['m_PropInfo']['m_Props'][0]['m_DefValue[0]'] = 0.10000000149011612
    widened['m_DisableNoSubshadersMessage'] = False
    state = widened['m_SubShaders'][0]['m_Passes'][0]
    state['m_EditorDataHash'] = [1, 2]
    state['m_State'].pop('serializedVersion')
    state['progVertex']['m_PlayerSubPrograms'] = []
    assert serialized.form_identity(widened) == serialized.form_identity(form)
    state['m_State']['zWrite']['val'] = 1
    assert serialized.form_identity(widened) != serialized.form_identity(form)


def rebuild(tmp_path, monkeypatch, index=None, bundles=()):
    from grea.features.asset import rebuild_shaders
    monkeypatch.setattr(rebuild_shaders, '_bundle_shaders', lambda paths: (index or {}, list(bundles)))
    out = tmp_path / 'out'
    result = rebuild_shaders.rebuild(Namespace(assets=str(tmp_path / 'src'), bundle=None, output=str(out)))
    return result, json.loads((out / 'shaders.json').read_text()), out


def test_rebuild_keeps_guid_and_borrows_only_form_identical_programs(tmp_path, monkeypatch):
    source = tmp_path / 'src'
    write_asset(source, 'Assets/Shaders/own.asset', compiled_asset('Fixture/Own'), 'a' * 32)
    stripped = shader_asset('Fixture/Tint', [[(4, 0, ''), (4, 1, '0000')]])
    write_asset(source, 'Assets/Shaders/stripped.asset', stripped, 'b' * 32)
    write_asset(source, 'Assets/Shaders/orphan.asset', shader_asset('Fixture/Tint', [[(4, 0, '')]], default='0.5'),
                'c' * 32)
    (source / 'Assets/Shaders/other.asset').write_text('%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n')
    donor_form, donor_blob = serialized.from_text_asset_text(compiled_asset())
    index = {serialized.form_identity(donor_form): [
        dict(form=donor_form, blob=donor_blob, source=dict(kind='bundle', sha256='d' * 64, pathId='7'))]}
    result, report, out = rebuild(tmp_path, monkeypatch, index)
    assert result['counts'] == {'rebuilt': 2, 'failed': 1}
    by = {e['asset']: e for e in report['shaders']}
    assert report['otherSerializedAssetsSkipped'] == 1
    own = by['Assets/Shaders/own.asset']
    assert own['programSource'] == {'kind': 'asset'} and own['variants'] == 2
    borrowed = by['Assets/Shaders/stripped.asset']
    assert borrowed['programSource']['pathId'] == '7'
    assert by['Assets/Shaders/orphan.asset']['reason'].startswith('programs-missing')
    meta = (out / 'Assets/Shaders/stripped.shader.meta').read_text()
    assert f'guid: {"b" * 32}\nShaderImporter:' in meta and 'assetBundleName: shared.ab' in meta
    assert (out / 'sources' / ('a' * 32) / '1.glsl').is_file()
    assert not (out / 'Assets/Shaders/orphan.shader').exists()


def test_mixed_gles_passes_use_per_platform_tables_and_reproduce(tmp_path, monkeypatch):
    blob3, size3 = blob_for(GLES3_PROGRAMS, 4)
    blob2, size2 = blob_for([GLES2, GLES2.replace('* _Color', '* _Color * 0.5')], 5)
    text = shader_asset('Fixture/Mixed', [[(5, 0, ''), (4, 0, '')], [(5, 1, '0000')]], platforms=[5, 9],
                        blob=blob2 + blob3, lengths=[(len(blob2), size2), (len(blob3), size3)])
    text = text.replace(f'  offsets:\n  - {"00" * 4}\n  - {"00" * 4}\n',
                        f'  offsets:\n  - {"00" * 4}\n  - {struct.pack("<I", len(blob2)).hex()}\n')
    write_asset(tmp_path / 'src', 'Assets/mixed.asset', text, 'e' * 32)
    _, report, out = rebuild(tmp_path, monkeypatch)
    entry = report['shaders'][0]
    assert entry['status'] == 'rebuilt' and entry['sourcePrograms'] == {'gles2': 2, 'gles3': 1}
    assert entry['variantsPerPass'] == [1, 1]
    source = out / 'sources' / ('e' * 32)
    assert program_path(source, 1, 5) == source / 'gles2' / '1.glsl'
    from grea.features.asset.reconstruct_shader import reconstruct
    again = reconstruct(Namespace(source=str(source), output=str(tmp_path / 'again')))
    assert again['shaderSha256'] == entry['shaderSha256']


def run_installer(out, *args):
    return subprocess.run([sys.executable, str(out / 'install_shaders.py'), *map(str, args)],
                          capture_output=True, text=True)


def test_installer_moves_serialized_assets_and_refuses_conflicts(tmp_path, monkeypatch):
    write_asset(tmp_path / 'src', 'Assets/Shaders/own.asset', compiled_asset(), 'a' * 32)
    _, report, out = rebuild(tmp_path, monkeypatch)
    project = tmp_path / 'Project'
    write_asset(project, 'Assets/Shaders/own.asset', compiled_asset(), 'a' * 32)
    blocked = run_installer(out, '--project', project)
    assert blocked.returncode == 2 and 'still present' in blocked.stdout
    assert not (project / 'Assets/Shaders/own.shader').exists()
    done = run_installer(out, '--project', project, '--move-assets-to', tmp_path / 'Moved',
                         '--receipt', tmp_path / 'receipt.json')
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / 'Moved/Assets/Shaders/own.asset.meta').is_file()
    assert (project / 'Assets/Shaders/own.shader').read_text() == (out / report['shaders'][0]['shader']).read_text()
    assert json.loads((tmp_path / 'receipt.json').read_text())['installed'][0]['guid'] == 'a' * 32
    assert run_installer(out, '--project', project).returncode == 0
    clash = project / 'Assets/Other.mat.meta'
    clash.write_text(f'fileFormatVersion: 2\nguid: {"a" * 32}\n')
    collided = run_installer(out, '--project', project)
    assert collided.returncode == 2 and 'already used' in collided.stdout


def test_keyword_axes_vertex_lod_and_unwritten_fragment_inputs():
    from grea.recovery.unity.unity_gles_shader import exclusive_keyword_groups, translate_program
    variants = [('GRAY_OFF',), ('GRAY_OFF', 'CLIP'), ('GRAY_ON',), ('CLIP', 'GRAY_ON')]
    assert exclusive_keyword_groups({'GRAY_OFF', 'GRAY_ON', 'CLIP'}, variants) == [{'GRAY_OFF', 'GRAY_ON'}]
    assert exclusive_keyword_groups({'A', 'B'}, [('A',), ()]) == []
    raw = GLES2.replace('vs_TEXCOORD0 = in_TEXCOORD0;', 'vs_TEXCOORD0 = texture2DLod(_MainTex, in_TEXCOORD0, 0.0).xy;')
    raw = raw.replace('#ifdef FRAGMENT', '#ifdef FRAGMENT\nvarying highp vec4 vs_COLOR0;', 1)
    raw = raw.replace('uniform mediump vec4 _Color;\n', 'uniform mediump vec4 _Color;\n', 1).replace(
        '#ifdef VERTEX\n#version 100\n', '#ifdef VERTEX\n#version 100\nuniform lowp sampler2D _MainTex;\n', 1)
    raw = raw.replace('* _Color; }', '* _Color * vs_COLOR0; }')
    code = translate_program(raw)
    assert 'texture2DLod' not in code and 'Grea2DLod(_MainTex' in code
    assert 'float4 vs_COLOR0 : COLOR0;' in code.split('struct Varyings', 1)[1]


def test_upper_case_shadowcaster_tag_uses_builtin_shadow_variants():
    form, _ = serialized.from_text_asset_text(compiled_asset())
    names = form['m_KeywordNames']
    names[:] = ['SHADOWS_DEPTH', 'SHADOWS_CUBE']
    form['m_SubShaders'][0]['m_Passes'][0]['m_State']['m_Tags']['tags'] = [['LIGHTMODE', 'SHADOWCASTER']]
    group = form['m_SubShaders'][0]['m_Passes'][0]['progVertex']['m_PlayerSubPrograms'][1]
    group[0]['m_KeywordIndices'], group[1]['m_KeywordIndices'] = [0], [1]
    code, _ = shaderlab(form, lambda index, gpu: GLES3_PROGRAMS[index])
    assert '#pragma multi_compile_shadowcaster' in code and 'multi_compile_local' not in code


def test_installer_rewrites_only_installed_shader_storage_type(tmp_path, monkeypatch):
    write_asset(tmp_path / 'src', 'Assets/Shaders/own.asset', compiled_asset(), 'a' * 32)
    _, _, out = rebuild(tmp_path, monkeypatch)
    project = tmp_path / 'Project'
    (project / 'Assets').mkdir(parents=True)
    material = project / 'Assets/Look.mat'
    other = '{fileID: 4800000, guid: ' + 'f' * 32 + ', type: 2}'
    material.write_text('%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n  m_Shader: {fileID: 4800000, guid: '
                        + 'a' * 32 + ', type: 2}\n  m_Parent: ' + other + '\n')
    binary = project / 'Assets/blob.bytes'
    binary.write_bytes(b'\0{fileID: 4800000, guid: ' + b'a' * 32 + b', type: 2}')
    planned = run_installer(out, '--project', project, '--dry-run')
    assert planned.returncode == 0 and '"referencesRemapped": 1' in planned.stdout
    assert 'type: 2}\n  m_Parent' in material.read_text()
    assert run_installer(out, '--project', project, '--receipt', tmp_path / 'r.json').returncode == 0
    text = material.read_text()
    assert 'guid: ' + 'a' * 32 + ', type: 3}' in text and other in text
    assert binary.read_bytes().endswith(b'type: 2}')
    remapped = json.loads((tmp_path / 'r.json').read_text())['referenceStorageRemapped']
    assert remapped == [dict(path='Assets/Look.mat', references=1, before=remapped[0]['before'],
                             after=remapped[0]['after'])]


BLOCK = '''#define UNITY_UNIFORM
layout(std140) uniform UnityPerMaterial {
	UNITY_UNIFORM vec4 _MainTex_ST;
	UNITY_UNIFORM mediump vec4 Xhlslcc_UnusedX_Unused;
};
'''


def program(vertex='gl_Position = in_POSITION0; vs_TEXCOORD0 = in_TEXCOORD0;', fragment='SV_Target0 = texture(_MainTex, vs_TEXCOORD0);',
            vertex_before='', fragment_before=''):
    return ('#ifdef VERTEX\n#version 300 es\n' + vertex_before + 'in highp vec4 in_POSITION0;\nin highp vec2 in_TEXCOORD0;\nout highp vec2 vs_TEXCOORD0;\n'
            'void main(){\n' + vertex + '\nreturn;\n}\n#endif\n#ifdef FRAGMENT\n#version 300 es\n' + fragment_before
            + 'uniform lowp sampler2D _MainTex;\nin highp vec2 vs_TEXCOORD0;\nlayout(location = 0) out mediump vec4 SV_Target0;\n'
            'void main(){\n' + fragment + '\nreturn;\n}\n#endif\n')


def test_constants_of_uniform_blocks_are_declared_by_name():
    from grea.recovery.unity.unity_gles_shader import plain_uniforms, translate_program

    fetch = '#ifdef GL_EXT_shader_framebuffer_fetch\nlayout(location = 0) inout vec4 SV_Target0;\n#else\nlayout(location = 0) out vec4 SV_Target0;\n#endif\n'
    assert plain_uniforms(fetch).strip() == 'layout(location = 0) out vec4 SV_Target0;'
    assert 'Unused' not in plain_uniforms(BLOCK)
    code = translate_program(program(vertex='gl_Position = in_POSITION0; vs_TEXCOORD0 = in_TEXCOORD0 * _MainTex_ST.xy;', vertex_before=BLOCK))
    assert 'float4 _MainTex_ST;' in code and 'UNITY_UNIFORM' not in code and 'std140' not in code


def test_vertex_numbers_constant_tables_and_depth_are_translated():
    from grea.recovery.unity.unity_gles_shader import translate_program

    table = 'const vec4 ImmCB_0[2] = vec4[2] (vec4(1.0,2.0,3.0,4.0), vec4(0.0,0.0,0.0,1.0));\n'
    code = translate_program(program(vertex='gl_Position = ImmCB_0[gl_VertexID]; vs_TEXCOORD0 = in_TEXCOORD0;', vertex_before=table,
                                     fragment='SV_Target0 = vec4(0.0); gl_FragDepth = gl_FragCoord.z;'))
    assert 'uint vertexId : SV_VertexID;' in code and 'ImmCB_0[int(v.vertexId)]' in code
    assert 'static const float4 ImmCB_0[2] = {' in code
    assert 'out float depth:SV_Depth' in code and 'depth = i.pos.z' in code


def test_more_targets_texture_arrays_gradients_and_bits_are_translated():
    from grea.recovery.unity.unity_gles_shader import translate_program

    declared = 'uniform lowp sampler2DArray _Pages;\nlayout(location = 1) out mediump vec4 SV_Target1;\n'
    code = translate_program(program(fragment='SV_Target0 = texture(_Pages, vec3(vs_TEXCOORD0, 1.0)); SV_Target1 = textureGrad(_MainTex, vs_TEXCOORD0, '
                                              'dFdx(vs_TEXCOORD0), dFdy(vs_TEXCOORD0)) * uintBitsToFloat(floatBitsToUint(2.0));', fragment_before=declared))
    assert 'UNITY_DECLARE_TEX2DARRAY(_Pages);' in code and 'UNITY_SAMPLE_TEX2DARRAY(_Pages,' in code
    assert 'out float4 out_SV_Target1:SV_Target1' in code and 'out_SV_Target1=0;' in code
    assert 'tex2Dgrad(_MainTex' in code and 'asfloat(asuint(2.0))' in code


@pytest.mark.parametrize('call', ['texelFetch(_MainTex, ivec2(0), 0)', 'textureGather(_MainTex, vs_TEXCOORD0)'])
def test_glsl_without_a_translation_is_refused_by_name(call):
    from grea.recovery.unity.unity_gles_shader import translate_program

    with pytest.raises(ValueError, match='No translation for GLSL ' + call.split('(')[0]):
        translate_program(program(fragment=f'SV_Target0 = {call};'))
