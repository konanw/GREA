import hashlib
import json
from pathlib import Path
import shutil
import pytest
from grea.recovery.evidence.javascript_provenance import index_source, class_method_owners, source_method_containers

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(not shutil.which('node') or not (ROOT/'tools/cocos/node_modules/acorn/package.json').is_file(),
                                reason='Optional locked Node/Acorn provider required')

SOURCE = '''/* 雪😀 */ var Config; (function(exports) {
 var A=(function(){function C(){this.id=0;} C.decode=function(row){return row.id;}; return C;})();
 exports.Reward=A;
 exports.decodeConfig=function(input){for(var key in input) "rewards"===key && A.decode(input[key]);};
})(Config||(Config={}));'''


def test_exports_and_dispatch_keep_exact_utf8_ranges_without_execution(tmp_path):
    marker=tmp_path/'MUST_NOT_RUN'
    raw=('require("fs").writeFileSync('+json.dumps(str(marker))+',"bad");\n'+SOURCE).encode()
    result=index_source(raw)
    assert len(result['classes'])==1 and len(result['tableDecoders'])==1
    owner=result['classes'][0]
    assert owner['name']=='Reward' and result['tableDecoders'][0]['table']=='rewards'
    span=owner['sourceBytes']
    assert hashlib.sha256(raw[span['start']:span['end']]).hexdigest()==owner['sha256']
    assert not marker.exists()


def test_selected_getter_keeps_literal_partitions_and_unevaluated_branch_evidence():
    raw = '''/* 雪😀 */ function cfg(){
        return this.variant ? (this.table = this.read("onboarding", 3)) : other["read"]("onboarding", 1);
    }
    this.read(dynamicName, selectedPartition());
    this.skip("unselected");
    var deferred = this.variant ? function() { return this.read("later", 9); } : null;
    '''.encode()
    assert 'configAccesses' not in index_source(raw)

    result = index_source(raw, config_getters=('read',))
    consequent, alternate, dynamic, deferred = result['configAccesses']
    assert (consequent['receiver'], alternate['receiver']) == ('this', 'other')
    assert (consequent['table'], consequent['partition'], consequent['branch']) == ('onboarding', 3, 'consequent')
    assert (alternate['table'], alternate['partition'], alternate['branch']) == ('onboarding', 1, 'alternate')
    assert consequent['conditionBinding'] == alternate['conditionBinding'] == 'this.variant'
    assert consequent['conditionEvidence'] == alternate['conditionEvidence']
    span = consequent['conditionEvidence']['sourceBytes']
    assert raw[span['start']:span['end']] == b'this.variant'
    assert (dynamic['table'], dynamic['partition']) == (None, None)
    assert 'branch' not in dynamic and 'partitionEvidence' in dynamic
    assert deferred['table'] == 'later' and 'branch' not in deferred


@pytest.mark.parametrize('old,new',[
 ('exports.Reward=A;', 'exports.Reward=A; A=other;'),
 ('exports.Reward=A;', 'exports.Reward=A; exports.Reward=42;'),
 ('return C;', 'C=other; return C;'),
 ('exports.Reward=A;', '(function(exports){exports.Reward=A;})(other);'),
])
def test_rebinding_or_nested_export_is_not_class_identity(old,new):
    result=index_source(SOURCE.replace(old,new).encode())
    assert result['classes']==[]
    assert result['tableDecoders']==[]


def test_shadowed_alias_inside_decoder_does_not_prove_table_dispatch():
    result=index_source(SOURCE.replace('function(input){','function(input){var A=other;').encode())
    assert len(result['classes'])==1 and result['tableDecoders']==[]


def test_method_ownership_is_containment_and_hash_verified():
    raw=SOURCE.encode();index=index_source(raw)
    needle=b'function(row){return row.id;}'
    start=raw.index(needle)
    method=dict(id='method-1',name='decode',sourceBytes=dict(start=start,end=start+len(needle)),sourceSha256=hashlib.sha256(needle).hexdigest())
    graph=dict(source=dict(sha256=hashlib.sha256(raw).hexdigest()),methods=[method])
    rows=class_method_owners(raw,graph,index)
    assert rows[0]['tables']==['rewards'] and rows[0]['className']=='Reward'
    assert rows[0]['methodImplementation']=='not_verified'
    method['sourceSha256']='0'*64
    with pytest.raises(ValueError,match='hash mismatch'):class_method_owners(raw,graph,index)


def test_named_bundle_and_nested_inherited_constructor_scopes_are_distinct():
    raw = '''/* 汉😀 */ define("engine.js", function(require,module,exports){
      var Outer=(function(Base){ function A(){};
        A.run=function(){var Inner=(function(){function B(){};
          B.run=function(){return 42;}; return B;})();return Inner;};
        return A;
      })(Super);
    });'''.encode()
    index = index_source(raw)
    needle = b'function(){return 42;}'
    start = raw.index(needle)
    method = dict(id='inner', sourceBytes=dict(start=start,end=start+len(needle)),
                  sourceSha256=hashlib.sha256(needle).hexdigest())
    result = source_method_containers(raw, [method], index)[0]
    assert result['containers']['modules']['name'] == 'engine.js'
    assert result['containers']['constructorScopes']['binding'] == 'B'
    assert len(index['constructorScopes']) == 2
    method['sourceSha256'] = '0' * 64
    with pytest.raises(ValueError, match='hash mismatch'):
        source_method_containers(raw, [method], index)


def test_named_system_registration_owns_its_factory_inside_an_outer_package():
    raw = '''/* 目録 */ define("pack",function(){System.register("view",["ui"],function(out){
        return {setters:[],execute:function(){out("asset","ui/panel")}};
    }); System.register("dynamic",[variable],function(){});other.register("decoy",[],function(){});});'''.encode()
    index = index_source(raw)
    assert [item['name'] for item in index['modules']] == ['pack', 'view']
    assert index['modules'][1]['dependencies'] == ['ui']
    needle = b'function(){out("asset","ui/panel")}'
    start = raw.index(needle)
    method = dict(id='view-method', sourceBytes=dict(start=start, end=start+len(needle)),
                  sourceSha256=hashlib.sha256(needle).hexdigest())
    owner = source_method_containers(raw, [method], index)[0]['containers']['modules']
    assert owner['name'] == 'view'
    assert 'execution_not_verified' in owner['relation']


@pytest.mark.parametrize('body', [
    'function A(){}; A=other; return A;',
    'function A(){}; var A; return A;',
    'function A(){}; if(flag)return A; return other;',
    'function A(){}; function A(){}; return A;',
    'function A(){}; return decorate(A);',
])
def test_rebound_or_unproven_constructor_is_not_a_lexical_owner(body):
    assert index_source(('var Owner=(function(){'+body+'})();').encode())['constructorScopes'] == []


def test_unknown_method_retains_empty_containers_and_duplicate_ranges_reject():
    raw = b'define("lib.js",function(){run=function(){return 1;};});'
    index = index_source(raw); needle = b'function(){return 1;}'
    start = raw.index(needle)
    method = dict(id='m', sourceBytes=dict(start=start,end=start+len(needle)),
                  sourceSha256=hashlib.sha256(needle).hexdigest())
    empty = dict(index, modules=[], constructorScopes=[])
    assert source_method_containers(raw, [method], empty)[0]['containers'] == {}
    index['modules'].append(dict(index['modules'][0]))
    with pytest.raises(ValueError, match='Ambiguous'):
        source_method_containers(raw, [method], index)


def test_exact_function_context_and_enclosing_decorator_are_not_runtime_types():
    from grea.recovery.evidence.javascript_provenance import source_method_contexts
    raw='/* 雪😀 */ function decorate(d){d.value=function(){return 1;};} var fn=function(){return 2;};'.encode()
    index=index_source(raw); needle=b'function(){return 1;}'
    start=raw.index(needle)
    method=dict(id='m',sourceBytes=dict(start=start,end=start+len(needle)),sourceSha256=hashlib.sha256(needle).hexdigest())
    result=source_method_contexts(raw,[method],index)[0]
    assert result['functionScope']['binding']=='d.value'
    assert result['enclosingFunction']['binding']=='decorate'
    assert result['status']=='exact_syntax_context'
    assert 'runtime type' in result['boundary']
    altered=json.loads(json.dumps(index));altered['functionScopes'].append(altered['functionScopes'][0])
    with pytest.raises(ValueError,match='Duplicate'):source_method_contexts(raw,[method],altered)
    altered=json.loads(json.dumps(index));altered['functionScopes'][0]['contextEvidence']['sha256']='0'*64
    with pytest.raises(ValueError,match='hash mismatch'):source_method_contexts(raw,[method],altered)


def test_function_only_namespace_is_indexed_without_inventing_exported_class():
    result=index_source(b'var Helpers;(function(x){x.run=function(){return 1;};})(Helpers||(Helpers={}));')
    assert result['namespaces'][0]['binding']=='Helpers'
    assert result['classes']==[]


def test_assignment_graph_span_joins_exact_parent_expression_not_nearest_function():
    from grea.recovery.evidence.javascript_provenance import source_method_contexts
    raw=b'function outer(d){d.value=function(){return 1;};}'
    index=index_source(raw);needle=b'd.value=function(){return 1;}'
    start=raw.index(needle)
    method=dict(id='m',sourceBytes=dict(start=start,end=start+len(needle)),sourceSha256=hashlib.sha256(needle).hexdigest())
    result=source_method_contexts(raw,[method],index)[0]
    assert result['functionScope']['binding']=='d.value'
    assert result['enclosingFunction']['binding']=='outer'
    assert result['matchKind']=='containing_expression'
    method['sourceBytes']['end']+=1
    method['sourceSha256']=hashlib.sha256(raw[start:method['sourceBytes']['end']]).hexdigest()
    assert source_method_contexts(raw,[method],index)[0]['status']=='unmatched_source_span'
