import hashlib
import json
from pathlib import Path

import pytest


def test_generic_method_name_does_not_consume_return_type_or_explicit_interface():
    from grea.recovery.code.wasm.unity_method_overlay import declaration_method_name
    assert declaration_method_name('public Dictionary<T1, T2> GetValues() { }') == 'GetValues'
    assert declaration_method_name('public void Set<T1, T2>(T1 a, T2 b) { }') == 'Set'
    assert declaration_method_name('private object System.Collections.Generic.IEnumerator<System.Object>.get_Current() { }') == 'System.Collections.Generic.IEnumerator<System.Object>.get_Current'

from grea.features.code.overlay_apply import apply
from grea.recovery.code.wasm.unity_method_overlay import function_table, lift_bool_accessor
from recovery.test_wasm_code_sources import fixture_metadata, fixture_module, section


def test_bool_accessors_require_complete_instructions_and_source_field_types():
    fields = {12:'gray', 20:'dirty'}
    assert lift_bool_accessor(bytes.fromhex('0020002d000c0f0b'), fields, 'bool get_Gray()') == 'return gray;'
    assert lift_bool_accessor(bytes.fromhex('00200020013a00140b'), fields, 'void set_Dirty(bool value)') == 'dirty=value;'
    body = bytes.fromhex('00200120002d000c470440200041013a0014200020013a000c0b0b')
    assert lift_bool_accessor(body, fields, 'void set_Gray(bool value)') == 'if(value!=gray){dirty=true;gray=value;}'
    for raw in (body+b'\0', body[:-1], body.replace(b'\x41\x01', b'\x41\x00')):
        with pytest.raises(ValueError):
            lift_bool_accessor(raw, fields, 'void set_Gray(bool value)')
    with pytest.raises(ValueError):
        lift_bool_accessor(body, {12:'gray'}, 'void set_Gray(bool value)')


def test_table_offsets_and_later_active_segments():
    header = b'\0asm\x01\0\0\0'
    assert function_table(header + section(9, bytes.fromhex('020041030b0205070041040b0109'))) == {3:5,4:9}
    for payload in ('010141000b0101','0100417f0b0101'):
        with pytest.raises(ValueError):
            function_table(header + section(9, bytes.fromhex(payload)))


def test_overlay_checks_full_batch_before_writes_and_can_retry(tmp_path):
    def sha(raw):
        return hashlib.sha256(raw).hexdigest()
    def pin(name, raw):
        (tmp_path/name).write_bytes(raw)
        return dict(path=name, sha256=sha(raw))
    wasm,body,index,_ = fixture_module()
    at = wasm.index(section(10, bytes((1,len(body)))+body))
    wasm = wasm[:at]+section(9,bytes.fromhex('010041030b0100'))+wasm[at:]
    segments=[pin('segment',wasm)]
    metadata=pin('meta', fixture_metadata())
    dump=pin('dump',b'// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: 0x3 Offset: 0x3\npublic static FP op_Addition(FP x, FP y) { }\n}\n')
    project=tmp_path/'candidate';target=project/'Assets/FP.cs';target.parent.mkdir(parents=True)
    original=b'public class FP {}';new=b'public class FP { /* reviewed */ }'
    target.write_bytes(original);(tmp_path/'trans').write_bytes(new)
    guid='a'*32;Path(str(target)+'.meta').write_text('guid: '+guid+'\n')
    method=dict(signature='public static FP op_Addition(FP x, FP y) { }', slot=3, metadataMethodIndex=0,
                sha256=sha(body), token='0x06000001', segmentSha256=sha(wasm), functionIndex=0)
    row=dict(asset='Assets/FP.cs',guid=guid,type='SampleCore.FP',typeIndex=0,translation='trans',
             before=sha(original),after=sha(new),methods=[method])
    manifest=tmp_path/'manifest.json'
    def write(scripts):
        manifest.write_text(json.dumps(dict(dump=dump,metadata=metadata,segments=segments,scripts=scripts)))
    write([row,dict(row,asset='Assets/missing/FP.cs')])
    with pytest.raises((ValueError, FileNotFoundError)):apply(project,manifest)
    assert target.read_bytes()==original
    for bad in (dict(method,slot=4),dict(method,token='0x06000002'),dict(method,sha256='0'*64),dict(method,segmentSha256='1'*64),dict(method,functionIndex=1)):
        write([dict(row,methods=[bad])])
        with pytest.raises(ValueError):apply(project,manifest)
        assert target.read_bytes()==original
    write([row])
    spec = json.loads(manifest.read_text())
    spec['assemblyDefinitions'] = [{}]
    manifest.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match='assembly boundaries'):
        apply(project, manifest)
    assert target.read_bytes() == original  # reject assembly plan before source mutation
    write([row]);assert apply(project,manifest)==apply(project,manifest)=={'scripts':1,'methods':1}
    assert target.read_bytes()==new
    support=project/'Assets/Support.cs';support.write_bytes(b'old support')
    support_meta=Path(str(support)+'.meta');support_meta.write_text('guid: '+'b'*32+'\n')
    (tmp_path/'support-new.cs').write_bytes(b'new support')
    (tmp_path/'support.meta').write_bytes(support_meta.read_bytes())
    spec=json.loads(manifest.read_text());spec['companions']=[dict(asset='Assets/Support.cs',role='reviewed-runtime-support',guid='b'*32,before=sha(b'old support'),after=sha(b'new support'),translation='support-new.cs',metaTranslation='support.meta',metaSha256=sha(support_meta.read_bytes()))]
    manifest.write_text(json.dumps(spec))
    assert apply(project,manifest)==apply(project,manifest)==dict(scripts=1,methods=1,runtimeSupportFiles=1)
    assert support.read_bytes()==b'new support' and support_meta.read_bytes()==(tmp_path/'support.meta').read_bytes()
    support.write_bytes(b'user edit')
    with pytest.raises(ValueError):apply(project,manifest)
    assert support.read_bytes()==b'user edit' and target.read_bytes()==new
    write([row])
    target.write_text('local edit')
    with pytest.raises(ValueError):apply(project,manifest)
    assert target.read_text()=='local edit'


def test_numeric_accessors_check_types_and_preserve_mirrored_index():
    from grea.recovery.code.wasm.unity_method_overlay import lift_numeric_accessor
    fields = {12: ('float', 'Index'), 20: ('int', 'mItemIndex'), 44: ('float', 'mPadding')}
    body = bytes.fromhex('002000200136021420002001b238020c0b')
    assert lift_numeric_accessor(body, fields, 'void set_ItemIndex(int value)') == 'mItemIndex=value;Index=value;'
    assert lift_numeric_accessor(bytes.fromhex('0020002a022c0f0b'), fields, 'float get_Padding()') == 'return mPadding;'
    for bad in (body+b'\0', body.replace(b'\xb2',b'\xb3'), body.replace(b'\x38\x02\x0c',b'\x38\x02\x14')):
        with pytest.raises(ValueError):
            lift_numeric_accessor(bad, fields, 'void set_ItemIndex(int value)')


def test_uint_state_requires_exact_layout_full_body_and_wrapping_increment():
    from grea.recovery.code.wasm.unity_method_overlay import lift_uint_state, lift_numeric_accessor, declarations
    fields = {8: ('uint', 'session'), 12: ('int', 'signed')}
    inc = bytes.fromhex('002000200028020841016a3602080b')
    eq = bytes.fromhex('0020002802082001460f0b')
    assert lift_uint_state(inc, fields, 'public void Begin() { }') == 'unchecked { session++; }'
    assert lift_uint_state(eq, fields, 'public bool IsValid(uint token) { }') == 'return session==token;'
    assert lift_numeric_accessor(bytes.fromhex('0020002802080f0b'), fields, 'public uint get_Id() { }') == 'return session;'
    assert lift_numeric_accessor(bytes.fromhex('00200020013602080b'), fields, 'public void set_Id(uint value) { }') == 'session=value;'
    for bad in (inc+b'\0', inc[:-1], inc.replace(b'\x41\x01',b'\x41\x02'), inc.replace(b'\x36\x02\x08',b'\x36\x02\x0c'),inc.replace(b'\x28\x02',b'\x28\x00')):
        with pytest.raises(ValueError): lift_uint_state(bad, fields, 'public void Begin() { }')
    for sig in ('public static void Begin() { }','public void Begin(uint value) { }','public bool IsValid(int token) { }'):
        with pytest.raises(ValueError): lift_uint_state(eq, fields, sig)
    for bad in (eq+b'\0',eq.replace(b'\x46',b'\x47')):
        with pytest.raises(ValueError): lift_uint_state(bad,fields,'public bool IsValid(uint token) { }')
    with pytest.raises(ValueError): lift_uint_state(inc,{8:('int','session')},'public void Begin() { }')
    with pytest.raises(ValueError): lift_numeric_accessor(bytes.fromhex('0020002802080f0b'),fields,'public int get_Id() { }')
    with pytest.raises(ValueError): lift_numeric_accessor(bytes.fromhex('00200020013602080b'),fields,'public void set_Id(uint other) { }')
    _, layout=declarations('// Namespace: Game\npublic class Token // TypeDefIndex: 0\n{\nprivate uint session; // 0x8\nprivate uint <Id>k__BackingField; // 0xC\n}\n',{0:('Game','Token')})
    assert layout['Game.Token',0]=={8:('uint','session'),12:('uint','recoveredBacking_Id')}


def test_readonly_instance_layout_does_not_include_static_or_constant_fields():
    from grea.recovery.code.wasm.unity_method_overlay import declarations, lift_numeric_accessor
    source = '''// Namespace: Game
internal struct Grid // TypeDefIndex: 0
{
 private readonly int <Width>k__BackingField; // 0x0
 internal readonly uint seed; // 0x4
 private static readonly int StaticWidth; // 0x0
 private static readonly int <StaticHeight>k__BackingField; // 0x8
 internal const int DefaultWidth = 500;
}
'''
    _, fields = declarations(source, {0: ('Game', 'Grid')})
    assert fields['Game.Grid', 0] == {0: ('int', 'recoveredBacking_Width'), 4: ('uint', 'seed')}
    assert lift_numeric_accessor(bytes.fromhex('0020002802000f0b'), fields['Game.Grid', 0],
                                 'internal int get_Width() { }') == 'return recoveredBacking_Width;'


def test_nested_delegate_owner_and_compiler_backing_field_are_checked():
    from grea.recovery.code.wasm.unity_method_overlay import declarations, owner_names
    types = [
        dict(index=0, byvalTypeIndex=39, declaringIl2CppTypeIndex=-1, namespace='Game', name='Frames'),
        dict(index=1, byvalTypeIndex=75, declaringIl2CppTypeIndex=39, namespace='', name='<>c'),
    ]
    selected = owner_names(types, [0, 1])
    assert selected[1] == ('Game','Frames.<>c')
    dump = ('// Namespace: Game\npublic class Frames // TypeDefIndex: 0\n{\n'
            'private float <Height>k__BackingField; // 0x88\n}\n'
            '// Namespace: \nprivate sealed class Frames.<>c // TypeDefIndex: 1\n{\n'
            '// RVA: 0x65 Offset: 0x65\ninternal int <Sort>b__0(Sprite a, Sprite b) { }\n}\n')
    methods, fields = declarations(dump, selected)
    assert methods['Game.Frames.<>c',1,'internal int <Sort>b__0(Sprite a, Sprite b) { }'] == (101,0)
    assert fields['Game.Frames',0][136] == ('float','recoveredBacking_Height')
    with pytest.raises(ValueError, match='disagrees'):
        declarations(dump.replace('Frames.<>c','Other.<>c'), selected)
    types[0]['declaringIl2CppTypeIndex'] = 75
    with pytest.raises(ValueError, match='Cycle'):
        owner_names(types,[1])


def test_inventory_distinguishes_addressed_review_from_missing_slot(tmp_path):
    from grea.recovery.code.wasm.unity_method_overlay import inventory
    wasm,body,_,_ = fixture_module()
    at=wasm.index(section(10,bytes((1,len(body)))+body))
    wasm=wasm[:at]+section(9,bytes.fromhex('010041030b0100'))+wasm[at:]
    def pin(filename, data):
        (tmp_path/filename).write_bytes(data)
        return {'path':filename,'sha256':hashlib.sha256(data).hexdigest()}
    request=tmp_path/'request.json'
    spec=dict(metadata=pin('meta',fixture_metadata()),segments=[pin('module',wasm)],
              types=[dict(type='SampleCore.FP',typeIndex=0)])
    for slot,status in [('0x3','needs-review'),('0x4','unresolved')]:
        spec['dump']=pin('dump',f'// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{{\n// RVA: {slot} Offset: 0x3\npublic static FP op_Addition(FP x, FP y) {{ }}\n}}\n'.encode())
        request.write_text(json.dumps(spec));out=tmp_path/(slot+'.json')
        summary=inventory(request,out,include_body_bytes=True)
        assert summary['automatic']==0
        record=json.loads(out.read_text())['methods'][0]
        assert record['status']==status and record['token']=='0x06000001'
        if status=='needs-review':
            assert record['sha256']==hashlib.sha256(body).hexdigest()
            assert bytes.fromhex(record['bodyHex'])==body
            assert wasm[record['bodyOffset']:record['bodyOffset']+len(body)]==body
        else:
            assert 'sha256' not in record and 'bodyHex' not in record


def test_hidden_return_vector_copy_requires_both_words_and_exact_field():
    from grea.recovery.code.wasm.unity_method_overlay import lift_struct_getter
    body = bytes.fromhex('01017e2001280240ad2001280244ad42208684210320002003a736020020002003422088a73602040b')
    fields = {64: ('Vector2', 'size')}
    assert lift_struct_getter(body, fields, 'Vector2 get_Size()') == 'return size;'
    for invalid in (body + b'\x00', body.replace(b'\x28\x02\x44', b'\x28\x02\x48'),
                    body.replace(b'\x36\x02\x04', b'\x36\x02\x00')):
        with pytest.raises(ValueError):
            lift_struct_getter(invalid, fields, 'Vector2 get_Size()')
    with pytest.raises(ValueError):
        lift_struct_getter(body, {64: ('Color', 'tint')}, 'Vector2 get_Size()')


def test_color_getter_requires_four_words_in_destination_order():
    from grea.recovery.code.wasm.unity_method_overlay import lift_struct_getter
    body = bytes.fromhex(
        '01017e2001280210ad2001280214ad42208684210320002003a736020020002003422088a7360204'
        '2001280218ad200128021cad42208684210320002003a736020820002003422088a736020c0b'
    )
    fields = {16: ('Color', 'tint')}
    assert lift_struct_getter(body, fields, 'Color get_Tint()') == 'return tint;'
    for invalid in (body[:43] + b'\x0b', body.replace(b'\x36\x02\x0c', b'\x36\x02\x08')):
        with pytest.raises(ValueError):
            lift_struct_getter(invalid, fields, 'Color get_Tint()')
    with pytest.raises(ValueError):
        lift_struct_getter(body, fields, 'static Color get_Tint()')


def test_exclude_overlays_deduplicates_and_refuses_changed_source_or_body(tmp_path):
    from grea.recovery.code.wasm.unity_method_overlay import _exclude_overlays
    pins = dict(metadata={'sha256':'m'}, dump={'sha256':'d'}, segments=[{'sha256':'w'}])
    record = dict(type='C',typeIndex=1,metadataMethodIndex=8,token='tok',signature='void F()',
                  slot=4,segmentSha256='w',functionIndex=5,sha256='body')
    spec = dict(**pins, types=[{'typeIndex':1}])
    overlay = dict(**pins, scripts=[dict(type='C',typeIndex=1,methods=[dict(record)])])
    file = tmp_path/'prior.json'
    file.write_text(json.dumps(overlay))
    other = dict(record, metadataMethodIndex=9)
    assert _exclude_overlays(spec, [record,other], [file,file]) == [other]
    overlay['scripts'][0]['methods'][0]['sha256']='wrong'
    file.write_text(json.dumps(overlay))
    with pytest.raises(ValueError, match='identity differs'):
        _exclude_overlays(spec,[record],[file])
    file.write_text(json.dumps(dict(overlay,segments=[])))
    with pytest.raises(ValueError, match='different source'):
        _exclude_overlays(spec,[record],[file])


def test_static_float_expression_requires_one_result_and_no_side_effects():
    from grea.recovery.code.wasm.unity_method_overlay import lift_float_expression
    body = bytes.fromhex('0020012000932002942002942000920b')
    sig = 'public static float Curve(float start, float end, float ratio) { }'
    assert lift_float_expression(body, {}, sig) == 'return ((((end - start) * ratio) * ratio) + start);'
    for invalid in (body[:-1], body + b'\x00', body.replace(b'\x20\x02',b'\x20\x03'),
                    bytes.fromhex('00200020010b'), bytes.fromhex('00200010010b'),
                    bytes.fromhex('00200020013802000b'), bytes.fromhex('00920b')):
        with pytest.raises(ValueError):
            lift_float_expression(invalid, {}, sig)
    with pytest.raises(ValueError):
        lift_float_expression(body, {}, sig.replace('static ', ''))


def test_native_signature_preserves_generic_arguments_and_ref_direction():
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    script = {'guid':'f'*32, 'type':'Game.Motion'}
    method = {'metadataMethodIndex':17, 'signature':
        'internal static Dictionary<int, string> Run(Action<Color, object> callback, '
        'ref Vector3 point, int[,] layout, string message = "two, words") { }'}
    row = native_signature(script, method)
    assert row['isStatic'] and row['index']==17 and row['name']=='Run'
    assert row['result']=='Dictionary<int,string>'
    assert row['parameters']==['Action<Color,object>','ref Vector3','int[,]','string']
    with pytest.raises(ValueError):
        native_signature(script,dict(method,signature='static Run { }'))


def test_native_signatures_extend_an_immutable_baseline_and_preflight_retries(tmp_path):
    from grea.features.code.overlay_apply import write_native_signatures
    first = dict(scriptGuid='b'*32, index=8, parameters=['Vector2'])
    second = dict(first,index=9,parameters=['Vector3'])
    write_native_signatures(tmp_path,[first])
    baseline = tmp_path/'expected-method-signatures.json'
    original = baseline.read_bytes()
    write_native_signatures(tmp_path,[first,second,second])
    write_native_signatures(tmp_path,[second])
    files = list((tmp_path/'expected-method-signatures.d').glob('*.json'))
    assert len(files)==1 and json.loads(files[0].read_text())['methods']==[second]
    with pytest.raises(ValueError,match='Conflicting'):
        write_native_signatures(tmp_path,[dict(first,index=10),dict(second,parameters=['int'])])
    assert list((tmp_path/'expected-method-signatures.d').glob('*.json'))==files
    with pytest.raises(ValueError,match='Conflicting'):
        write_native_signatures(tmp_path,[dict(first,parameters=['string'])])
    assert baseline.read_bytes()==original
    baseline.unlink()
    with pytest.raises(ValueError,match='Missing baseline'):
        write_native_signatures(tmp_path,[first])

def test_void_noop_requires_complete_body_and_void_declaration():
    from grea.recovery.code.wasm.unity_method_overlay import lift_void_noop
    signature = 'public override void ModifyMesh(VertexHelper vh) { }'
    for body in (b'\x00\x0b', b'\x00\x01\x01\x0b'):
        assert lift_void_noop(body, {}, signature) == 'return;'
    for body in (b'', b'\x00\x01', b'\x00\x10\x01\x0b', b'\x00\x0b\x01'):
        with pytest.raises(ValueError):
            lift_void_noop(body, {}, signature)
    for declaration in ('public void .ctor() { }', 'public void Read(out int x) { }', 'public int Read() { }', 'void Read'):
        with pytest.raises(ValueError):
            lift_void_noop(b'\x00\x0b', {}, declaration)


def test_native_signature_preserves_unnamed_display_class_parameter():
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    signature = 'internal static int <Merge>g__Add|25_0(UIVertex vertex, ref Flip.<>c__DisplayClass25_0 ) { }'
    record = native_signature({'type': 'Flip', 'guid': '1' * 32}, {'signature': signature, 'metadataMethodIndex': 3})
    assert record['name'] == '<Merge>g__Add|25_0'
    assert record['parameters'] == ['UIVertex', 'ref Flip.<>c__DisplayClass25_0']


def test_generic_declarations_keep_complete_owner_and_method_identity():
    from grea.recovery.code.wasm.unity_method_overlay import declarations, declaration_method_name
    dump=('// Namespace: Example\npublic class Cache<TKey, TValue> : Dictionary<TKey, TValue> // TypeDefIndex: 2\n{\n'
          '// RVA: 0x3 Offset: 0x3\npublic TOut Map<TIn, TOut>(TIn input) { }\n}\n')
    rows,_=declarations(dump,{2:('Example','Cache`2')})
    assert rows['Example.Cache`2',2,'public TOut Map<TIn, TOut>(TIn input) { }']==(3,0)
    assert declaration_method_name('public TOut Map<TIn, TOut>(TIn input) { }')=='Map'
    assert declaration_method_name('private void <Run>b__0() { }')=='<Run>b__0'
    with pytest.raises(ValueError,match='disagrees'):
        declarations(dump,{2:('Example','Cache`1')})


def test_dump_inherited_generic_parameters_on_nested_closure():
    from grea.recovery.code.wasm.unity_method_overlay import declarations
    dump='// Namespace: \nprivate sealed class Pool.<>c<T> // TypeDefIndex: 1\n{\n// RVA: 0x5 Offset: 0x5\nprivate void .ctor() { }\n}\n'
    rows,_=declarations(dump,{1:('Game','Pool`1.<>c')})
    assert rows['Game.Pool`1.<>c',1,'private void .ctor() { }']==(5,0)
    with pytest.raises(ValueError):declarations(dump,{1:('Game','Pool`2.<>c')})


def test_native_compiler_closure_alias_keeps_source_identity_and_signature():
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    script=dict(type='Game.Pool',guid='a'*32)
    method=dict(type='Game.Pool.<>c',metadataMethodIndex=7,signature='internal int <Sort>b__0(Sprite a, Sprite b) { }',native=dict(owner='Game.Pool',name='CompareFrame',isStatic=True))
    result=native_signature(script,method)
    assert result['sourceOwner']=='Game.Pool.<>c' and result['sourceName']=='<Sort>b__0'
    assert result['owner']=='Game.Pool' and result['name']=='CompareFrame' and result['isStatic']
    assert result['parameters']==['Sprite','Sprite'] and result['result']=='int' and result['index']==7
    with pytest.raises(ValueError):native_signature(script,dict(method,native=dict(owner='Other.Type',name='Compare',isStatic=True)))
    with pytest.raises(ValueError):native_signature(script,dict(method,signature='public int Sort(Sprite a, Sprite b) { }'))


def test_explicit_closure_type_mapping_keeps_source_and_reference_direction():
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    script = {'type': 'Flip', 'guid': '1'*32}
    method = dict(metadataMethodIndex=3,
                  signature='internal static int <Merge>g__AddOrGetVertex|25_0(UIVertex vertex, ref Flip.<>c__DisplayClass25_0 ) { }',
                  native=dict(owner='Flip', name='AddOrGetVertex', isStatic=True,
                              parameterTypes={'Flip.<>c__DisplayClass25_0':'Flip.MergeContext'}))
    result = native_signature(script, method)
    assert result['parameters'] == ['UIVertex', 'ref Flip.MergeContext']
    assert result['sourceParameters'] == ['UIVertex', 'ref Flip.<>c__DisplayClass25_0']
    assert result['sourceName'] == '<Merge>g__AddOrGetVertex|25_0'
    assert result['name'] == 'AddOrGetVertex' and result['isStatic']


@pytest.mark.parametrize('mapping', [
    {'UIVertex':'Flip.OtherVertex'},
    {'Flip.<>c__DisplayClass25_0':'Other.MergeContext'},
    {'Flip.<>c__DisplayClass25_0':'ref Flip.MergeContext'},
    {'Flip.<>c__DisplayClass25_0':'Flip.Nested.Context'},
    {'Flip.<>c__DisplayClass25_0':None},
    {'Flip.<>c__DisplayClass25_1':'Flip.MergeContext'},
    ['Flip.<>c__DisplayClass25_0'],
])
def test_closure_mapping_rejects_ordinary_types_wrong_owner_and_unused_entries(mapping):
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    script = {'type': 'Flip', 'guid': '1'*32}
    method = dict(metadataMethodIndex=3,
                  signature='internal static int <Merge>g__AddOrGetVertex|25_0(UIVertex vertex, ref Flip.<>c__DisplayClass25_0 ) { }',
                  native=dict(owner='Flip', name='AddOrGetVertex', isStatic=True, parameterTypes=mapping))
    with pytest.raises(ValueError): native_signature(script, method)


def test_integer_constant_requires_complete_body_and_primitive_return():
    from grea.recovery.code.wasm.unity_method_overlay import lift_integer_constant
    assert lift_integer_constant(bytes.fromhex('0041000f0b'), {}, 'public int Get() { }') == 'return 0;'
    assert lift_integer_constant(bytes.fromhex('00417f0b'), {}, 'public uint Get() { }') == 'return 4294967295u;'
    assert lift_integer_constant(bytes.fromhex('0041010b'), {}, 'public bool Get(int ignored) { }') == 'return true;'
    assert lift_integer_constant(bytes.fromhex('004180808080780b'), {}, 'public int Get() { }') == 'return -2147483648;'
    for raw in ['0041020b', '0041000b00', '00410010010b', '01017f41000b', '004180808080100b', '004180']:
        with pytest.raises(ValueError):
            lift_integer_constant(bytes.fromhex(raw), {}, 'public bool Get() { }')
    for signature in ['public Result Get() { }', 'public object Get() { }', 'public float Get() { }', 'public bool Get(out int value) { }']:
        with pytest.raises(ValueError):
            lift_integer_constant(bytes.fromhex('0041000b'), {}, signature)


@pytest.mark.parametrize('newline', [b'\n', b'\r\n'], ids=['lf', 'crlf'])
def test_overlay_explicit_new_source_preserves_guids_and_can_resume(tmp_path, newline):
    from features.code.test_foundation_code import fixture
    from grea.recovery.code.wasm.rebase_overlay import prepare
    spec,args,target,_,_,pin=fixture(tmp_path)
    result=prepare(args(spec));manifest=Path(result['overlay']);doc=json.loads(manifest.read_text());row=doc['scripts'][0]
    meta=Path(str(target)+'.meta')
    meta.write_bytes(meta.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', newline))
    row.update(create=True,before=None,metaTranslation=str(meta),metaSha256=hashlib.sha256(meta.read_bytes()).hexdigest())
    row['asset']='Assets/New/FP.cs';manifest.write_text(json.dumps(doc));project=target.parents[1]
    with pytest.raises(ValueError,match='GUID already'):apply(project,manifest)
    assert not(project/row['asset']).exists()
    newmeta=pin('new-source.meta',b'guid: '+b'd'*32+newline);row.update(guid='d'*32,metaTranslation=newmeta['path'],metaSha256=newmeta['sha256']);manifest.write_text(json.dumps(doc))
    assert apply(project,manifest)==apply(project,manifest)
    created=project/row['asset'];assert created.read_bytes()==(manifest.parent/row['translation']).read_bytes();assert Path(str(created)+'.meta').read_bytes()==Path(newmeta['path']).read_bytes()
    Path(str(created)+'.meta').unlink();apply(project,manifest);assert Path(str(created)+'.meta').exists()
    created.write_text('local edit')
    with pytest.raises(ValueError,match='occupied'):apply(project,manifest)


def test_null_reference_lift_never_guesses_enum_or_struct_returns():
    from grea.recovery.code.wasm.unity_method_overlay import lift_null_reference
    for kind in ('string', 'byte[]'):
        assert lift_null_reference(bytes.fromhex('0041000f0b'), {}, 'public '+kind+' Read(string path) { }') == 'return null;'
    for kind in ('int', 'SomeStruct', 'Object', 'T', 'Dictionary<string,int>'):
        with pytest.raises(ValueError):
            lift_null_reference(bytes.fromhex('0041000f0b'), {}, 'public '+kind+' Read() { }')
    for raw in ('0041010f0b', '0041000f0b00', '00410010000b'):
        with pytest.raises(ValueError):
            lift_null_reference(bytes.fromhex(raw), {}, 'public string Read() { }')
    with pytest.raises(ValueError):
        lift_null_reference(bytes.fromhex('0041000b'), {}, 'public string Read(out int value) { }')


def test_out_defaults_require_every_ordered_store_and_complete_return():
    from grea.recovery.code.wasm.unity_method_overlay import lift_out_defaults
    raw=bytes.fromhex('00200141003602002002410036020041000f0b')
    sig='public bool Query(out int a, out int b) { }'
    assert lift_out_defaults(raw, {}, sig)=='a=0;b=0;return false;'
    assert lift_out_defaults(raw[:-4]+b'\x0b', {}, sig.replace('bool','void'))=='a=0;b=0;'
    for changed in (raw+b'\x00', raw.replace(b'\x20\x02',b'\x20\x01'),raw.replace(b'\x36\x02\x00',b'\x36\x02\x04'),raw.replace(b'\x41\x00\x36',b'\x41\x01\x36')):
        with pytest.raises(ValueError):lift_out_defaults(changed, {}, sig)
    for changed in (sig.replace('out int a','int a'),sig.replace('public','public static'),sig.replace('out int b','out int a')):
        with pytest.raises(ValueError):lift_out_defaults(raw, {}, changed)
    assert lift_out_defaults(bytes.fromhex('00200041003602000b'),{},'public static void Clear(out int a) { }')=='a=0;'


def test_overlay_rechecks_editor_after_validation_before_any_write(tmp_path, monkeypatch):
    from features.code.test_foundation_code import fixture
    from grea.recovery.code.wasm.rebase_overlay import prepare
    from grea.development import adoption
    spec, args, target, _, _, _ = fixture(tmp_path)
    prepared = prepare(args(spec))
    project = target.parents[1]
    before = {str(p.relative_to(project)): p.read_bytes() for p in project.rglob('*') if p.is_file()}
    observations = []

    def editor_state(root):
        observations.append(root)
        if len(observations) == 2:
            raise ValueError('Editor opened during source validation')

    monkeypatch.setattr(adoption, 'native_lock', editor_state)
    with pytest.raises(ValueError, match='Editor opened'):
        apply(project, prepared['overlay'], native_signatures=True)
    assert observations == [project, project]
    assert {str(p.relative_to(project)): p.read_bytes() for p in project.rglob('*') if p.is_file()} == before


def test_generic_instance_inventory_apply_and_rejections_before_writes(tmp_path):
    import struct
    from grea.recovery.code.wasm.unity_method_overlay import inventory
    def sha(b):return hashlib.sha256(b).hexdigest()
    def pin(name,b):
        (tmp_path/name).write_bytes(b)
        return dict(path=name,sha256=sha(b))
    raw=generic_metadata_fixture()
    wasm,body,_,_=fixture_module();at=wasm.index(section(10,bytes((1,len(body)))+body))
    wasm=wasm[:at]+section(9,bytes.fromhex('010041030b0100'))+wasm[at:]
    signature='public static FP op_Addition<T>(FP x, FP y) { }'
    dump='// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: -1 Offset: -1\n'+signature+'\n/* GenericInstMethod :\n|\n|-RVA: 0x3 Offset: 0x3 VA: 0x3\n|-FP.op_Addition<int>\n*/\n}\n'
    spec=dict(metadata=pin('meta',raw),dump=pin('dump',dump.encode()),segments=[pin('wasm',wasm)],types=[dict(type='SampleCore.FP',typeIndex=0)],genericInstances=[dict(typeIndex=0,methodOrdinal=0,slot=3,instance='FP.op_Addition<int>')])
    manifest=tmp_path/'manifest.json';manifest.write_text(json.dumps(spec));report=tmp_path/'inventory.json';inventory(manifest,report,include_body_bytes=True)
    method=json.loads(report.read_text())['methods'][0]
    assert method['status']=='needs-review' and method['genericInstance']=='FP.op_Addition<int>' and method['bodyHex']==body.hex()
    assert method['genericContract']==dict(typeParameters=[],methodParameters=[dict(name='T',position=0,flags=0,constraintTypeIndices=[100])])
    project=tmp_path/'Unity';target=project/'Assets/FP.cs';target.parent.mkdir(parents=True);original=b'public class FP {}';target.write_bytes(original);guid='a'*32;Path(str(target)+'.meta').write_text('guid: '+guid+'\n');translation=tmp_path/'translation';translation.write_bytes(b'public class FP { /* reviewed */ }')
    row=dict(type='SampleCore.FP',typeIndex=0,asset='Assets/FP.cs',guid=guid,before=sha(original),after=sha(translation.read_bytes()),translation=str(translation),methods=[method]);spec['scripts']=[row]
    for bad in (dict(method,genericInstance='FP.op_Addition<float>'),dict(method,lift='integer-constant'),dict(method,slot=4)):
        row['methods']=[bad];manifest.write_text(json.dumps(spec))
        with pytest.raises(ValueError):apply(project,manifest)
        assert target.read_bytes()==original
    row['methods']=[method];manifest.write_text(json.dumps(spec));assert apply(project,manifest)==dict(scripts=1,methods=1)


def test_native_signature_keeps_generic_method_arity_without_closure_mapping():
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    row=dict(guid='a'*32,type='Game.Factory')
    result=native_signature(row,dict(signature='public static T Create<T>(int id) { }',metadataMethodIndex=8), normalize_generics=True)
    assert result['name']=='Create' and result['genericArity']==1 and result['result']=='T' and result['parameters']==['int']
    result=native_signature(row,dict(signature='public static Dictionary<T, U> Create<T, U>(T a, U b) { }',metadataMethodIndex=9), normalize_generics=True)
    assert result['name']=='Create' and result['genericArity']==2 and result['result']=='Dictionary<T,U>' and result['parameters']==['T','U']


def generic_metadata_fixture(*, type_owner=False, owner=0):
    import struct
    raw=bytearray(fixture_metadata())
    def table(n,data):
        struct.pack_into('<II',raw,8+n*8,len(raw),len(data));raw.extend(data)
    so,sc=struct.unpack_from('<II',raw,8+2*8)
    table(2,raw[so:so+sc]+b'T\0')
    table(12,struct.pack('<iIhhHH',0,sc,0,1,0,0))
    table(13,struct.pack('<i',100))
    table(14,struct.pack('<iiii',owner,1,0 if type_owner else 1,0))
    to=struct.unpack_from('<I',raw,8+(19 if type_owner else 5)*8)[0]
    struct.pack_into('<i',raw,to+(24 if type_owner else 16),0)
    return raw


@pytest.mark.parametrize('type_owner',[False,True])
@pytest.mark.parametrize('valid_owner',[False,True])
def test_inventory_preserves_constraints_without_a_shared_body(tmp_path,type_owner,valid_owner):
    from grea.recovery.code.wasm.unity_method_overlay import inventory
    def pin(name,data):
        (tmp_path/name).write_bytes(data)
        return dict(path=name,sha256=hashlib.sha256(data).hexdigest())
    raw=generic_metadata_fixture(type_owner=type_owner,owner=0 if valid_owner else 1)
    dump=b'// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: -1 Offset: -1\npublic static FP op_Addition<T>(FP x, FP y) { }\n}\n'
    spec=dict(metadata=pin('metadata',raw),dump=pin('dump',dump),segments=[pin('module',fixture_module()[0])],types=[dict(type='SampleCore.FP',typeIndex=0)])
    request=tmp_path/'request.json';request.write_text(json.dumps(spec));out=tmp_path/'inventory.json'
    if not valid_owner:
        with pytest.raises(ValueError,match='identity'):inventory(request,out)
        assert not out.exists()
        return
    inventory(request,out)
    row=json.loads(out.read_text())['methods'][0]
    assert row['status']=='unresolved' and 'sha256' not in row
    contract=row['genericContract'];populated='typeParameters' if type_owner else 'methodParameters'
    assert contract[populated]==[dict(name='T',position=0,flags=0,constraintTypeIndices=[100])]
    assert contract['methodParameters' if type_owner else 'typeParameters']==[]


def test_shared_owner_file_requires_explicit_pin_and_preserves_declarations(tmp_path):
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    sha=lambda data:hashlib.sha256(data).hexdigest()
    def pin(name,data):
        (tmp_path/name).write_bytes(data);return dict(path=name,sha256=sha(data))
    wasm,body,_,_=fixture_module();at=wasm.index(section(10,bytes((1,len(body)))+body));wasm=wasm[:at]+section(9,bytes.fromhex('010041030b0100'))+wasm[at:]
    spec=dict(metadata=pin('metadata',fixture_metadata()),segments=[pin('segment',wasm)],dump=pin('dump',b'// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: 0x3 Offset: 0x3\npublic static FP op_Addition(FP x, FP y) { }\n}\n'))
    project=tmp_path/'Unity';target=project/'Assets/ProviderRuntime.cs';target.parent.mkdir(parents=True);original=b'namespace SampleCore { public class FP {} public class Other {} }';replacement=original.replace(b'class FP {}',b'class FP { /* reviewed method */ }');target.write_bytes(original);Path(str(target)+'.meta').write_text('guid: '+'a'*32+'\n');(tmp_path/'new.cs').write_bytes(replacement)
    method=dict(signature='public static FP op_Addition(FP x, FP y) { }',slot=3,metadataMethodIndex=0,sha256=sha(body),token='0x06000001',segmentSha256=sha(wasm),functionIndex=0)
    row=dict(asset='Assets/ProviderRuntime.cs',guid='a'*32,type='SampleCore.FP',typeIndex=0,translation='new.cs',before=sha(original),after=sha(replacement),methods=[method]);manifest=tmp_path/'manifest.json'
    def write(r):manifest.write_text(json.dumps(dict(spec,scripts=[r])))
    write(row)
    with pytest.raises(ValueError,match='script path'):apply(project,manifest)
    for patch in [dict(sharedSource='yes'),dict(sharedSource=True,create=True),dict(sharedSource=True,before=None)]:
        write(dict(row,**patch))
        with pytest.raises(ValueError,match='Shared source'):apply(project,manifest)
    for text in [b'namespace SampleCore { public class Other {} }',b'namespace SampleCore { public class FP {} }',b'namespace Wrong { public class FP {} public class Other {} }']:
        (tmp_path/'new.cs').write_bytes(text);write(dict(row,sharedSource=True,after=sha(text)))
        with pytest.raises(ValueError,match='owner declarations'):apply(project,manifest)
        assert target.read_bytes()==original
    (tmp_path/'new.cs').write_bytes(replacement);write(dict(row,sharedSource=True));assert apply(project,manifest)==dict(scripts=1,methods=1)
    assert apply(project,manifest)==dict(scripts=1,methods=1)
    assert native_signature(dict(row,sharedSource=True),method)['sharedSource']is True


def test_native_abstract_signatures_preserve_contract_requirement():
    from grea.recovery.code.wasm.unity_method_overlay import native_signature
    row=native_signature(dict(guid='1'*32,type='N.I'),dict(metadataMethodIndex=12,signature='public abstract void Start(string name);'))
    assert row['checkAbstract']is True and row['parameters']==['string']and row['name']=='Start'
