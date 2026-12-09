import json
from types import SimpleNamespace as Node
import pytest
from grea.features.config.unity_data import TypedData
from grea.features.config.table_runtime import runtime_schema
from grea.development.configuration_v3 import generate_sources,_check_schema


def node(typ,name,children=()):
    return Node(m_Type=typ,m_Name=name,m_MetaFlag=0,m_ByteSize=-1,m_Children=list(children))


def model():
    fp=lambda name:node('FP',name,[node('SInt64','_serializedValue')])
    array=node('vector','points',[node('Array','Array',[node('int','size'),fp('data')])])
    return TypedData(node('MonoBehaviour','Base',[node('string','m_Name'),fp('speed'),fp('distance'),array]))


def test_embedded_array_and_fixed_point_roundtrip_without_precision_loss():
    m=model();data=dict(m_Name='item',speed={'_serializedValue':9223372036854775807},distance={'_serializedValue':-9223372036854775808},points=[{'_serializedValue':4294967297}])
    payload=m.encode(data)
    assert payload['speed']['_serializedValue']=='9223372036854775807'
    assert payload['points'][0]['_serializedValue']=='4294967297'
    assert m.restore(json.loads(json.dumps(payload)),data)==data
    assert len(m.definitions)==1
    s=runtime_schema(dict(format='unity-typetree-json',jsonSchema=dict(row=m.row,definitions=m.definitions)),'Motion');_check_schema(s)
    generated=generate_sources(s)
    # Repeated source structs use one DTO definition in both supported generators.
    assert generated['ConfigurationDtos.g.cs'].count('public sealed class Definition_')==1
    assert generated['ConfigurationTypes.go'].count('type Definition_')==1
    assert 'integerEncoding' in generated['configuration.schema.json']


def test_bad_integer_and_asset_pointer_fail_explicitly():
    m=model()
    with pytest.raises(ValueError,match='outside TypeTree range'):
        m.encode(dict(m_Name='bad',speed={'_serializedValue':1<<63},distance={'_serializedValue':0},points=[]))
    with pytest.raises(ValueError,match='native binding adapter'):
        TypedData(node('MonoBehaviour','Base',[node('PPtr<Material>','material')]))


def test_nonfinite_curve_value_requires_adapter():
    m=TypedData(node('MonoBehaviour','Base',[node('float','slope')]))
    with pytest.raises(ValueError,match='Nonfinite'):m.encode({'slope':float('inf')})


def test_definition_names_that_sanitize_identically_do_not_collide():
    s=dict(schemaVersion=2,rootName='Root',namespace='Test',definitions={
        'A-B':dict(type='object',properties={'x':dict(type='integer')},required=['x']),
        'A_B':dict(type='object',properties={'text':dict(type='string')},required=['text'])},
        root=dict(type='object',properties={'left':{'$ref':'#/definitions/A-B'},'right':{'$ref':'#/definitions/A_B'}},required=['left','right']))
    _check_schema(s);g=generate_sources(s)
    assert g['ConfigurationDtos.g.cs'].count('public sealed class Definition_')==2
    assert g['ConfigurationTypes.go'].count('type Definition_')==2


def test_reference_sibling_layout_overrides_do_not_reuse_wrong_dto():
    base=dict(type='object',properties={'x':dict(type='integer')},required=['x'])
    changed={'$ref':'#/definitions/Entry','properties':{'text':{'type':'string'}},'required':['text']}
    s=dict(schemaVersion=2,rootName='Root',namespace='Test',definitions={'Entry':base},root=dict(type='object',properties={'first':{'$ref':'#/definitions/Entry'},'second':changed},required=['first','second']))
    _check_schema(s);g=generate_sources(s)
    assert g['ConfigurationDtos.g.cs'].count('public sealed class Definition_')==2
    assert 'public string Text ' in g['ConfigurationDtos.g.cs']
    assert g['ConfigurationTypes.go'].count('type Definition_')==2


@pytest.mark.skipif(not __import__('shutil').which('go'), reason='Go toolchain unavailable')
def test_go_runtime_resolves_references_defaults_and_rejects_bad_keys(tmp_path):
    import subprocess
    from pathlib import Path
    runtime=Path(__file__).parents[3]/'src/grea/development/targets/GreaDevelopmentJsonRuntime.go.template'
    (tmp_path/'runtime.go').write_bytes(runtime.read_bytes())
    (tmp_path/'go.mod').write_text('module fixture\n\ngo 1.22\n')
    (tmp_path/'runtime_test.go').write_text(r'''package configv3
import("testing"; "encoding/json")
func TestReferences(t *testing.T) {
 schema:=[]byte(`{"schemaVersion":2,"definitions":{"A/B~C":{"type":"object","properties":{"value":{"type":"integer","minimum":0,"default":{"policy":"value","value":7}}},"required":[],"additionalProperties":false}},"root":{"type":"dictionary","values":{"$ref":"#/definitions/A~1B~0C"}}}`)
 value,_,err:=ReadConfiguration[map[string]map[string]json.Number]([]byte(`{"item":{}}`),schema)
 if err!=nil || value["item"]["value"]!="7" {t.Fatalf("defaults: %v %v",value,err)}
 for _, data:=range []string{`{"item":{"value":-1}}`,`{"item":{"extra":1}}`} {
  if _,_,err:=ReadConfiguration[any]([]byte(data),schema);err==nil {t.Fatal("invalid accepted",data)}
 }
 for _, invalid:=range []string{`{"root":{"$ref":"#/definitions/missing"}}`,`{"definitions":{"loop":{"$ref":"#/definitions/loop"}},"root":{"$ref":"#/definitions/loop"}}`} {
  if _,_,err:=ReadConfiguration[any]([]byte(`{}`),[]byte(invalid));err==nil {t.Fatal("invalid reference accepted")}
 }
}
''')
    result=subprocess.run(['go','test','./...'],cwd=tmp_path,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stdout+result.stderr
