"""Storage declarations need exact source writes and a proven this owner."""
import json
from grea.recovery.code.js.code_graph import draft_records
from grea.recovery.code.js.code_drafts import prepare


SOURCE = b'''var Rules=(function(){function C(value){this.value=value;}
C.prototype.read=function(){return this.value;};
C.prototype.assign=function(value){this.value=value;this.callback=function(x){return x+1;};return this.value;};
C.set=function(value){this.value=value;return this.value;};
C.prototype.lexical=function(){return ()=>{this.arrowField=1;return this.arrowField;};};
C.prototype.ordinary=function(){return function(){this.foreignField=1;return this.foreignField;};};
C.prototype.unproven=function(){return this.unknownRead;};
return C;})();'''


def test_receiver_fields_share_names_without_promoting_runtime_initializers(tmp_path):
    source=tmp_path/'input.js';source.write_bytes(SOURCE)
    records=list(draft_records(source));fields=[r['field'] for r in records if r['record']=='field']
    assert {f['name'] for f in fields}=={'value','callback','arrowField'}
    assert {f['static'] for f in fields if f['name']=='value'}=={False,True}
    assert all(f['initializationContext']=='runtime_write' for f in fields)
    prepared=prepare(source)
    report=prepared['report']
    field_rows=report['fields']
    value_rows=[f for f in field_rows if f['sourceName']=='value']
    targets={(f['static'],f['targetMember']) for f in value_rows}
    assert len(targets)==2 and len({name for _,name in targets})==2
    cs='\n'.join(v.decode() for k,v in prepared['files'].items() if k.endswith('.cs'))
    for _,name in targets:
        assert 'dynamic '+name+';' in cs
        assert '.'+name+' = value' in cs
    assert 'dynamic UnknownRead;' not in cs and 'dynamic ForeignField;' not in cs
    assert all(f['initializationPlacement']=='runtime_method' for f in field_rows)
    assert all(f['status']=='runtime_write_preserved_in_method' for f in field_rows)


def test_assignment_to_runtime_global_does_not_become_instance_field(tmp_path):
    source=tmp_path/'input.js';source.write_text('function run(){this.anything=1;}')
    rows=list(draft_records(source))
    assert not rows[0]['draftFields']


def test_lexical_alias_and_unclassified_constructor_use_exact_owner(tmp_path):
    source=tmp_path/'input.js'
    source.write_text('''function Host(x){this.value=x;return this.value;}
Host.prototype.alias=function(){var self=this;self.value=2;return function(){return self.value;};};
Host.prototype.changed=function(other){var self=this;self=other;self.foreign=2;return self.foreign;};
Host.prototype.shadow=function(){var self=this;return function(self){self.external=3;return self.external;};};''')
    records=list(draft_records(source));fields=records[0]['draftFields']
    assert {f['name'] for f in fields}=={'value'}
    assert {f['declarationEvidence'] for f in fields}=={'direct_this_assignment','immutable_this_alias_assignment'}
    constructor=next(r['method'] for r in records if r.get('record')=='function' and r['method']['name']=='Host')
    assert constructor['ownerBindingId']==fields[0]['ownerBindingId']
    prepared=prepare(source);report=prepared['report']
    paths={r['targetPath'] for r in report['functions'] if r['sourceName'] in ('Host','alias')}
    assert len(paths)==1
    text=prepared['files'][next(iter(paths))].decode()
    assert 'public dynamic Value;' in text and '(self).Value' in text
    assert 'dynamic Foreign;' not in text and 'dynamic External;' not in text


def test_literal_accessors_keep_function_ids_and_own_storage(tmp_path):
    source=tmp_path/'accessors.js'
    source.write_text('''var Rules=(function(){function C(){}
Object.defineProperty(C.prototype,"amount",{get:function get(){return this.raw;},set:function set(v){this.raw=v;return v;},enumerable:!1,configurable:!0});
Object.defineProperty(C,"total",{get:function get(){this.count=4;return this.count;}});
C.prototype.use=function(v){this.amount=v;return this.amount;};
return C;})();''')
    records=list(draft_records(source));header=records[0]
    assert len(header['draftProperties'])==2
    fields=header['draftFields']
    assert {(r['name'],r['static']) for r in fields}=={('raw',False),('count',True)}
    result=prepare(source)
    props=result['report']['properties']
    assert len(props)==2 and all(r['status']=='source_accessor_forwarders' for r in props)
    functions={r['methodId'] for r in result['report']['functions']}
    assert all(r[k] in functions for r in props for k in ('getFunctionId','setFunctionId') if k in r)
    text='\n'.join(v.decode() for k,v in result['files'].items() if k.endswith('.cs'))
    assert 'public dynamic Amount {' in text and '(this).Amount = v;' in text
    assert 'public static dynamic Total {' in text and 'Rules.Count' in text
    assert 'public dynamic Amount;' not in text


def test_unproven_descriptors_do_not_invent_properties(tmp_path):
    source=tmp_path/'unproven.js'
    source.write_text('''function C(){}
function run(Object){Object.defineProperty(C,"shadowed",{get:function(){return 1;}});}
C.install=function(){Object.defineProperty(C,"runtime",{get:function(){return 2;}});};
Object.defineProperty(C,"duplicate",{get:function(){return 1;}});
Object.defineProperty(C,"duplicate",{get:function(){return 2;}});
Object.defineProperty(C,"mixed",{get:function(){return 1;},value:2});''')
    assert not list(draft_records(source))[0]['draftProperties']


def test_var_redeclaration_initializer_invalidates_this_alias(tmp_path):
    source=tmp_path/'vars.js'
    source.write_text('''function C(){} C.prototype.run=function(other){
var self=this;var self=other;self.foreign=1;return self.foreign;};''')
    rows=list(draft_records(source))
    assert not rows[0]['draftFields']
    assert rows[0]['draftMutatedBindings']


def test_constructor_identifier_is_not_its_same_named_parameter(tmp_path):
    source=tmp_path/'shadow.js'
    source.write_text('''var Rules=(function(){function e(e){this.value=e;return this.value;}
e.prototype.read=function(){return this.value;};return e;})();''')
    rows=list(draft_records(source));header=rows[0]
    constructor=next(r for r in rows if r.get('record')=='function' and r['method']['name']=='e')
    param=constructor['ast']['params'][0]
    assert constructor['ast']['id']['bindingId']!=param['bindingId']
    assert constructor['ast']['id']['bindingId']==header['classes'][0]['constructorBindingId']
    assert {r['name'] for r in header['draftFields']}=={'value'}
    report=prepare(source)
    text='\n'.join(v.decode() for k,v in report['files'].items() if k.endswith('.cs'))
    assert 'public dynamic Value;' in text and '(this).Value = e;' in text
