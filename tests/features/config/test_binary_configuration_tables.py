import hashlib
import json
import struct
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from grea.features.config import binary_tables, table_runtime, verify_tables, organize_tables
from grea.development.configuration_v3 import validate


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture_schema():
    return dict(byteOrder='big', magic=11759, version=1, sourceType='Fixture.Table',
                evidence=[dict(path='proof.json', sha256='')], fields=[
        dict(name='Id', type='uint32'),
        dict(name='Nested', type='record', count=2, fields=[
            dict(name='Name', type='string32z'), dict(name='Value', type='fixed32')]),
        dict(name='Mask', type='uint64'), dict(name='Rate', type='float32')])


def payload():
    # Independent fixture bytes include UTF-8, both signed extremes and uint64 max.
    body = struct.pack('>II', 7, 4) + '鹅'.encode() + b'\0' + struct.pack('>q', -(2**63))
    body += struct.pack('>I', 1) + b'\0' + struct.pack('>qQf', 2**63-1, 2**64-1, .125)
    return struct.pack('>5I', 11759, len(body)+20, 1, 1, 0x1234) + body


def test_nested_table_roundtrip_preserves_precision_and_utf8():
    document, header = binary_tables.decode_table(payload(), fixture_schema())
    assert document['rows'][0]['Nested'][0] == {'Name':'鹅','Value':{'rawValue':str(-(2**63))}}
    assert document['rows'][0]['Mask'] == str(2**64-1)
    assert binary_tables.encode_table(json.loads(json.dumps(document)), fixture_schema(), header) == payload()


@pytest.mark.parametrize('mutation', ['size','truncated','tail','array','nul'])
def test_wrong_layout_or_payload_never_silently_succeeds(mutation):
    raw=bytearray(payload()); schema=fixture_schema()
    if mutation=='size':struct.pack_into('>I',raw,4,len(raw)+1)
    if mutation=='truncated':raw=raw[:-1];struct.pack_into('>I',raw,4,len(raw))
    if mutation=='tail':raw+=b'!';struct.pack_into('>I',raw,4,len(raw))
    if mutation=='array':schema['fields'][1]['count']=1
    if mutation=='nul':raw[31]=1
    with pytest.raises((ValueError,UnicodeError)):
        binary_tables.decode_table(raw,schema)


@pytest.mark.parametrize('encoding,valid,invalid', [
    ('int64', [str(-(2**63)), str(2**63-1),'0'], [str(-(2**63)-1),str(2**63),'-0','01','+1','1\n','1.0','١']),
    ('uint64', ['0',str(2**64-1)], ['-1',str(2**64),'00',' 1'])])
def test_decimal_string_boundaries_are_validated(encoding,valid,invalid):
    schema={'schemaVersion':2,'id':'integer-text','root':{'type':'string','integerEncoding':encoding}}
    for value in valid:
        assert validate(schema,json.dumps(value).encode())['status']=='ok'
    for value in invalid:
        assert validate(schema,json.dumps(value).encode())['status']!='ok'


@pytest.mark.skipif(not shutil.which('go'), reason='Go toolchain unavailable')
def test_generated_go_integer_strings_match_python_contract(tmp_path):
    runtime=Path(__file__).parents[3]/'src/grea/development/targets/GreaDevelopmentJsonRuntime.go.template'
    (tmp_path/'runtime.go').write_bytes(runtime.read_bytes())
    (tmp_path/'go.mod').write_text('module fixture\n\ngo 1.22\n')
    (tmp_path/'runtime_test.go').write_text(r'''package configv3
import("encoding/json";"testing")
func TestIntegerEncoding(t *testing.T){
 for _, encoding:=range []string{"int64","uint64"}{
  schema:=[]byte(`{"schemaVersion":2,"id":"fixture","root":{"type":"string","integerEncoding":"`+encoding+`"}}`)
  valid:=[]string{"0","9223372036854775807"}
  invalid:=[]string{"-0","01","+1","1\n","1.0","١","18446744073709551616"}
  if encoding=="int64"{valid=append(valid,"-9223372036854775808");invalid=append(invalid,"9223372036854775808","-9223372036854775809")}else{valid=append(valid,"18446744073709551615");invalid=append(invalid,"-1")}
  for _, text:=range valid {raw,_:=json.Marshal(text);value,_,err:=ReadConfiguration[string](raw,schema);if err!=nil||value!=text{t.Fatalf("valid %s %q: %v",encoding,text,err)}}
  for _, text:=range invalid {raw,_:=json.Marshal(text);_,_,err:=ReadConfiguration[string](raw,schema);if err==nil{t.Fatalf("invalid %s %q accepted",encoding,text)}}
 }
}
''')
    result=subprocess.run(['go','test','./...'],cwd=tmp_path,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stdout+result.stderr


def export_args(tmp_path):
    proof=tmp_path/'proof.json';proof.write_text('{"source":"fixture"}')
    data=tmp_path/'table.bin';data.write_bytes(payload())
    schema=fixture_schema();schema['evidence'][0]['sha256']=digest(proof)
    plan=tmp_path/'plan.json'
    plan.write_text(json.dumps(dict(schemaVersion=1,schemas={'fixture':schema},tables=[dict(
        identity='source:1',name='Fixture',path=str(data),sha256=digest(data),schema='fixture',
        logicalPath='Config/Fixture',runtimeKey='config/fixture')])))
    return SimpleNamespace(plan=str(plan),expected_plan=digest(plan),output=str(tmp_path/'export'))


def test_source_evidence_drift_stops_before_output(tmp_path):
    args=export_args(tmp_path);(tmp_path/'proof.json').write_text('changed')
    with pytest.raises(ValueError,match='evidence changed'):
        binary_tables.export(args)
    assert not Path(args.output).exists()


def test_export_and_runtime_keep_json_as_only_table_data(tmp_path):
    args=export_args(tmp_path);result=binary_tables.export(args)
    receipt=Path(result['report'])
    prepared=table_runtime.prepare(SimpleNamespace(source=args.output,receipt=str(receipt),expected_receipt=digest(receipt),
        editor_version='6000.6.2f1',output=str(tmp_path/'runtime')))
    project=Path(prepared['project'])
    files=list(project.rglob('ConfigurationJsonRuntime.g.cs'));assert len(files)==1
    assert 'integerEncoding' in (project/'Assets/Game/Scripts/Services/Configuration/ConfigurationCatalog.cs').read_text()
    assert not list(project.rglob('*.bin')) and not list(project.rglob('*.asset'))
    wire=fixture_schema();schema=table_runtime.runtime_schema(wire,'Fixture')
    document,_=binary_tables.decode_table(payload(),wire)
    assert validate(schema,json.dumps(document).encode())['status']=='ok'
    document['rows'][0]['Nested'][0]['Value']['rawValue']=str(2**63)
    assert validate(schema,json.dumps(document).encode())['status']!='ok'


def test_native_failure_keeps_evidence_and_cleans_probe(tmp_path,monkeypatch):
    project=tmp_path/'Unity';(project/'ProjectSettings').mkdir(parents=True)
    (project/'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: 6000.6.2f1')
    table=project/'Assets/Game/Content/Config/Test.json';table.parent.mkdir(parents=True);table.write_text('{}')
    plan=tmp_path/'plan.json';plan.write_text(json.dumps({'records':[{'target':table.relative_to(project).as_posix(),'sha256':digest(table)}]}))
    editor=tmp_path/'Editor';editor.write_text('editor')
    args=SimpleNamespace(project=str(project),plan=str(plan),expected_plan=digest(plan),unity_editor=str(editor),
        phase='cold',budget_seconds=60,output=str(tmp_path/'native'))
    def run(*unused,**kwargs):
        kwargs['stdout'].write(b'native failed');return SimpleNamespace(returncode=1)
    monkeypatch.setattr(verify_tables.subprocess,'run',run)
    with pytest.raises(ValueError,match='Native table verification failed'):verify_tables.verify(args)
    assert (tmp_path/'native/process.log').read_bytes()==b'native failed'
    assert not (project/'Assets/Game/Editor').exists()
    assert table.read_text()=='{}'


def test_distinct_catalog_keeps_shared_reader_and_isolated_types(tmp_path):
    args=export_args(tmp_path);result=binary_tables.export(args);receipt=Path(result['report'])
    common=dict(source=args.output,receipt=str(receipt),expected_receipt=digest(receipt),editor_version='6000.6.2f1')
    base=Path(table_runtime.prepare(SimpleNamespace(**common,output=str(tmp_path/'base')))['project'])
    custom=dict(catalog_name='SkillCatalog',catalog_namespace='Game.Configuration.Skill',catalog_asset='Assets/Game/Content/Config/Skill/Catalog.asset')
    other=Path(table_runtime.prepare(SimpleNamespace(**common,**custom,output=str(tmp_path/'other')))['project'])
    shared='Assets/Game/Scripts/Domain/Configuration/ConfigurationJsonRuntime.g.cs'
    assert (base/shared).read_bytes()==(other/shared).read_bytes()
    code=(other/'Assets/Game/Scripts/Services/Configuration/SkillCatalog.cs').read_text()
    assert 'namespace Game.Configuration.Skill {' in code and 'class SkillCatalog :' in code
    assert not (other/'Assets/Game/Scripts/Services/Configuration/ConfigurationCatalog.cs').exists()
    for change in [dict(catalog_name='ConfigurationCatalog'),dict(catalog_namespace='Game.Configuration'),dict(catalog_asset='Assets/Game/Content/Config/Common/TableCatalog.asset')]:
        with pytest.raises(ValueError,match='Separate catalog requires'):
            table_runtime.prepare(SimpleNamespace(**common,**dict(custom,**change),output=str(tmp_path/'invalid')))
        assert not (tmp_path/'invalid').exists()


def organized_fixture(tmp_path):
    args=export_args(tmp_path);result=binary_tables.export(args)
    receipt=Path(result['report']);doc=json.loads(receipt.read_text());first=doc['records'][0]
    original=json.loads(Path(args.output,first['target']).read_text())
    for key,rows in [('second',original['rows']),('empty',[])]:
        target='Assets/Game/Content/Config/'+key+'.json';path=Path(args.output,target)
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(organize_tables.encoded({'schemaVersion':1,'rows':rows}))
        doc['records'].append(dict(first,identity=key,runtimeKey=key,target=target,sha256=digest(path),rows=len(rows)))
    receipt.write_text(json.dumps(doc))
    manifest=tmp_path/'organization.json';manifest.write_text(json.dumps(dict(schemaVersion=1,exports=[dict(source=args.output,receipt=str(receipt),sha256=digest(receipt))])))
    return SimpleNamespace(manifest=str(manifest),expected_manifest=digest(manifest),max_file_mib=4,max_keys_per_file=2,output=str(tmp_path/'organized'))


def test_organization_preserves_empty_tables_keys_rows_and_identity(tmp_path):
    args=organized_fixture(tmp_path);result=organize_tables.organize(args)
    assert (result['tables'],result['types'],result['files'])==(3,1,2)
    report=json.loads(Path(result['report']).read_text());assert len({r['identity'] for r in report['records']})==3
    for row in report['records']:
        group=json.loads(Path(args.output,row['target']).read_text())
        table=group['tables'][row['runtimeKey']]
        assert len(table['rows'])==row['rows']
        assert hashlib.sha256(organize_tables.encoded(table)).hexdigest()==row['sourceJsonSha256']
    prepared=table_runtime.prepare(SimpleNamespace(source=args.output,receipt=result['report'],expected_receipt=digest(Path(result['report'])),
        editor_version='6000.6.2f1',output=str(tmp_path/'runtime')))
    project=Path(prepared['project']);assert len(list((project/'Assets/Game/Content/Config').rglob('*.json')))==2
    assert len(list(project.rglob('ConfigurationJsonRuntime.g.cs')))==1


def test_organization_rejects_duplicate_runtime_key_before_output(tmp_path):
    args=organized_fixture(tmp_path);manifest=Path(args.manifest);doc=json.loads(manifest.read_text());doc['exports']*=2
    manifest.write_text(json.dumps(doc));args.expected_manifest=digest(manifest)
    with pytest.raises(ValueError,match='Duplicate identity'):organize_tables.organize(args)
    assert not Path(args.output).exists()
