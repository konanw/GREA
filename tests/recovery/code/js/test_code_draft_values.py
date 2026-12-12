import json
import subprocess
import pytest

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_compile import toolchain


def test_source_truthiness_and_short_circuit_match_synthetic_javascript(tmp_path):
    js = '''function check(){
var calls=0;function next(){calls++;return 9;}
var a=0&&next(),b=""||next(),c=[]&&next(),d={}||next();
var count=0;for(var i=3;i;i--)count++;while(count)count--;do{count++;}while(0);
return [a,b,c,calls,!!d,!![],!!{},!!"0",!!"",!!NaN,!!-0,!!null,!!false,!!Infinity,
  (""?1:2),(3?4:5),count,(null??7),(0??8),(""??9)];
}'''
    prepared = compare_fixture(tmp_path, js)
    assert prepared['report']['expressionAdapters'][0]['recoveredSourceFunctions'] == 0
    assert prepared['report']['diagnostics']['countsByCode']['source_short_circuit_value'] == 7


@pytest.mark.parametrize('js', [
    '''function check(){var value;function bare(){return;}function empty(){}function explicit(){return null;}
var o={missing:undefined,empty:null};o[undefined]=7;o[null]=8;
return [value===undefined,value===null,bare()===undefined,empty()===undefined,explicit()===null,
o.absent===undefined,o.empty===null,("missing" in o),("absent" in o),o[undefined],o[null],o];}''',
    '''function check(){var calls=0;function next(){calls++;return null;}var result=void next();
return [typeof undefined,typeof null,typeof next(),calls,result===undefined,typeof false,
typeof "s",typeof 1,typeof {},typeof [],typeof next,!!undefined,undefined??7,null??8,0??9];}''',
    '''function check(){function args(a){return [a===undefined,a===null,arguments.length,
arguments[1]===undefined,arguments[0]===undefined];}return [args(),args(null),args(undefined),args(2,3)];}''',
    '''function check(){return [undefined==null,undefined===null,false==0,true=="1",0=="",2==" 2 ",
1=="1.0",1=="1x",Infinity=="Infinity",Infinity=="infinity",0=="\\u0085",0=="\\ufeff",2=="2e0",2==".2e1"]; }''',
    '''function check(){function local(undefined){return [undefined,typeof undefined,undefined===null];}
var o={value:undefined};function fallback(x){return x===void 0?5:x;}
return [local(3),local(null),fallback(),fallback(null),fallback(0),o.value==null,o.value===null];}''',
])
def test_undefined_type_tags_and_primitive_equality_match_source(tmp_path, js):
    compare_fixture(tmp_path, js)


@pytest.mark.parametrize('js', [
    '''var AliasRulesStatic=(function(){function C(){}C.value=2;C.read=function(){return C.value;};return C;})();
var StaticAlias=AliasRulesStatic;var OtherAlias=StaticAlias;
function check(){OtherAlias.value+=3;return [AliasRulesStatic.value,StaticAlias.read(),OtherAlias.read()];}''',
    '''var AliasRulesInstances=(function(){function C(){this.value=3;}C.prototype.read=function(){return this.value;};return C;})();
var InstanceAlias=AliasRulesInstances;function check(){var a=new InstanceAlias();var b=new AliasRulesInstances();return [a.read(),b.read()];}''',
    '''function check(){var Rules=(function(){function C(value){this.value=value;}C.prototype.read=function(){return this.value;};return C;})();
var Alias=Rules;var a=new Alias(3);return [a.read(),Alias===Rules];}''',
])
def test_class_aliases_share_storage_and_keep_lexical_values(tmp_path, js):
    compare_fixture(tmp_path, js)


def test_captured_constructor_is_invoked_as_a_source_value(tmp_path):
    compare_fixture(tmp_path, '''function check(){
var C=(function(){function Item(value){this.value=value;}return Item;})();
function make(Constructor){return [1,2].map(function(n){return new Constructor(n+5).value;});}
return make(C);
}''')


def compare_fixture(tmp_path, js):
    source = tmp_path/'fixture.js'
    source.write_text(js)
    # Only this authored fixture is executed; game source is never evaluated.
    expected = json.loads(subprocess.run(['node', '-e', js+'console.log(JSON.stringify(check()));'],
        check=True, capture_output=True, text=True).stdout)
    prepared = prepare(source)
    row = next(r for r in prepared['report']['functions'] if r['sourceName'] == 'check')
    detail = json.loads(prepared['files'][row['detailsPath']])['records'][row['detailsIndex']]
    receiver = row['targetClass'] if detail['static'] else '(new '+row['targetClass']+'())'
    paths = []
    for rel, data in prepared['files'].items():
        if rel.endswith('.cs'):
            p = tmp_path/rel;p.parent.mkdir(parents=True, exist_ok=True);p.write_bytes(data);paths.append(p)
    harness = tmp_path/'Check.cs'
    helper = prepared['report']['expressionAdapters'][0]['path'].rsplit('/', 1)[-1][:-3]
    # Match JSON.stringify's array/null and object/omission rules only at the
    # comparison boundary. The generated values retain distinct undefined.
    normalization = '''static object JsonValue(object value) {
if (HELPER.IsUndefined(value)) return null;
if (value is System.Collections.IDictionary) {
 var result=new System.Collections.Generic.Dictionary<string,object>();
 foreach(System.Collections.DictionaryEntry entry in (System.Collections.IDictionary)value)
  if(!HELPER.IsUndefined(entry.Value)) result[(string)entry.Key]=JsonValue(entry.Value);
 return result;
}
if (value is System.Collections.IList) {
 var result=new System.Collections.Generic.List<object>();
 foreach(object item in (System.Collections.IList)value)result.Add(JsonValue(item));
 return result;
}
return value;
}'''.replace('HELPER', helper)
    harness.write_text('using '+prepared['report']['namespace']+'; class Check {'+normalization+'static void Main(){'
        'System.Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(JsonValue((object)'+receiver+'.'+row['targetMethod']+'())));}}')
    paths.append(harness)
    tools, refs = toolchain()
    rsp = tmp_path/'check.rsp';target = tmp_path/'Check.dll'
    rsp.write_text('\n'.join(['-nologo', '-target:exe', '-out:"'+str(target)+'"',
        *['-r:"'+r+'"' for r in refs], *['"'+str(p)+'"' for p in paths]]))
    compiled = subprocess.run([tools['dotnet'],tools['compiler'],'@'+str(rsp)], capture_output=True,text=True,timeout=60)
    assert compiled.returncode == 0, compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    result = subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert result.returncode == 0, result.stdout+result.stderr
    assert json.loads(result.stdout) == expected
    return prepared


@pytest.mark.parametrize('js', [
    '''function check(){var shared=0;var first=inc(2);function inc(x){shared+=x;return shared;}var alias=inc;
return [first,alias(3),inc===alias,inc(4)];}''',
    '''function check(){function even(x){return x?odd(x-1):true;}function odd(x){return x?even(x-1):false;}
return [even(8),odd(8),even(9),odd(9)];}''',
    '''function check(){var f=function self(x){return x?x*self(x-1):1;};return [f(5),f===f];}''',
    '''function check(){var obj={value:5};var f=function(x){return this.value+x;};
var bound=f.bind(obj,4);return [f.call(obj,2),f.apply(obj,[3]),bound(),bound.call({value:100})];}''',
    '''function check(){var a={value:2,step:function(x){this.value+=x;return this.value;}};
var b={value:10,step:a.step};return [a.step(3),b.step(4),a.value,b["value"]];}''',
    '''function check(){var obj={Count:4,Keys:5,ToString:6,value:1};obj["value"]=3;
return [obj.Count,obj.Keys,obj.ToString,obj.value,("Count" in obj)];}''',
    '''function check(){var f=function(a){return [arguments.length,arguments[0],arguments[1]];};
return [f(1,2),f.call(null,3,4),f.apply(null,[5,6])];}''',
    '''function check(){var obj={value:3,make:function(a){return (x)=>this.value+x+arguments[0];}};
var f=obj.make(5);return [f(2),f.call({value:100},2),f.apply(null,[3])];}''',
    '''function check(){var obj={value:1,other:2};var count=0;for(var k in obj){count+=obj[k];}
return [count,("value" in obj),("other" in obj),("absent" in obj)];}''',
    '''function check(){var state={value:2};var extra=0;
state.add=function(x){extra+=x;this.value+=extra;return this.value;};
return [state.add(3),state["add"](4),extra,state.value];}''',
    '''var Counter=(function(){function C(){this.value=3;}
return C.prototype.bump=function(){this.value++;return this.value;},C;})();
function check(){var a=new Counter();var b=new Counter();return [a.bump(),b.bump(),a.value];}''',
    '''function invoke(ctx,cb){return cb.call(ctx);}function advance(ctx,cb){return cb.call(ctx,1);}
var Rules=(function(){function C(){}
C.prototype.run=function(){return invoke(this,function(){return advance(this,function(step){this.total=step+3;return this.total;});});};
C.prototype.read=function(){return this.total;};return C;})();
function check(){var r=new Rules();return [r.run(),r.read()];}''',
    '''function add(a,b){return a+b;}function Host(){}
Host.prototype.run=function(x){return (function(v){this.value=add(v,1);return this.value;}).call(this,x);};
function check(){var h=new Host();return h.run(3);}''',
    '''function check(){var n=0;var f=function(){n++;};f();f();return n;}''',
    '''function countArgs(a){return [arguments.length,a,arguments[1]];}
function check(){return [countArgs(),countArgs(1,2),countArgs([3,4]),countArgs(arguments)];}''',
    '''var Shapes=(function(){function C(){}
C.prototype.count=function(first){return arguments.length;};return C;})();
function check(){var s=new Shapes();return [s.count(),s.count(1,2),s.count([3,4]),s.count(arguments)];}''',
])
def test_function_records_closures_and_native_construction_match_source(tmp_path, js):
    compare_fixture(tmp_path, js)


def test_arguments_objects_are_only_allocated_for_their_lexical_owner(tmp_path):
    js = '''function check(){var f=function(){return arguments.length;};
var o={arguments:7};return [f(1,2),o.arguments];}'''
    prepared = compare_fixture(tmp_path, js)
    bodies = '\n'.join(data.decode() for path, data in prepared['files'].items()
                       if path.endswith('.cs') and '/Support/' not in path)
    assert bodies.count('.Arguments(') == 1


def test_unadapted_ordinary_function_cannot_borrow_outer_frame(tmp_path):
    source = tmp_path/'frames.js'
    source.write_text('''function check(){var o={run:function(){
return async function(){return [this.value,arguments[0]];};}};return o;}''')
    prepared = prepare(source)
    row = next(r for r in prepared['report']['functions'] if r['sourceName'] == 'check')
    body = prepared['files'][row['targetPath']].decode()
    detail = json.loads(prepared['files'][row['detailsPath']])['records'][row['detailsIndex']]
    messages = '\n'.join(d['message'] for d in detail['diagnostics'])
    assert 'Own receiver frame is unresolved' in messages
    assert 'Own arguments frame is unresolved' in messages
    assert '.Arguments(' not in body


@pytest.mark.parametrize('js', [
    '''function check(){var count=0;var Item=(function(){count++;
function C(value){this.value=value+count;}
C.prototype.add=function(n){this.value+=n;return this.value;};return C;})();
var a=new Item(4);var b=new Item(9);return [a.add(2),b.add(3),a.value,count];}''',
    '''function check(){var count=0;function C(value){count++;this.value=value;return {value:value+10};}
C.prototype.read=function(){return this.value;};var a=new C(4);return [a.value,count];}''',
    '''function check(){function C(value){this.value=value;return 7;}
C.prototype.read=function(){return this.value;};var a=new C(4);return [a.read(),a.constructor===C];}''',
    '''function check(){var events="";function make(start){events+="f";function C(){events+="c";this.value=start;}
C.prototype.add=function(n){start+=n;this.value=start;return start;};events+="p";return C;}
var A=make(1);var B=make(10);var a=new A();var b=new B();return [a.add(2),b.add(4),events];}''',
])
def test_lexical_constructor_groups_preserve_initializer_and_shared_storage(tmp_path, js):
    prepared = compare_fixture(tmp_path, js)
    rows = [r for r in prepared['report']['functions'] if r['kind'] == 'indexed_method']
    assert rows and all(r['emissionContract'] == 'lexical_constructor_member' for r in rows)
    for row in rows:
        body = prepared['files'][row['targetPath']].decode()
        assert body.count('source-function:'+row['methodId']+' ') == 1


@pytest.mark.parametrize('js', [
    '''function check(){function install(api){var total=1;
api.next=function(n){total+=n;this.last=total;return total;};}
var a={last:0};install(a);var b={last:0,next:a.next};return [a.next(2),b.next(3),a.last,b.last];}''',
    '''function check(){var output={};var order="";(function(e){order+="i";
e.run=function(n){order+="r";return n+order.length;};e.after=order;})(output);
return [output.run(2),output.after,order];}''',
    '''function check(){var C=function(x){this.value=x;};C.prototype.read=function(){return this.value;};
var a=new C(2);C.prototype.tag=3;var b=new C(4);C.prototype={tag:8};var c=new C(5);
return [a.read(),b.read(),a.tag,c.tag,a instanceof C,c instanceof C,("read" in a)];}''',
    '''function check(){function C(x,y){this.value=x+y;}C.prototype.read=function(){return this.value;};
var Bound=C.bind({value:100},3);var a=new Bound(4);return [a.read(),a instanceof C];}''',
    '''function check(){function C(){this.x=2;}C.prototype.y=3;C.prototype.read=function(){return this.x;};
var a=new C();var sum=0;var names="";for(var k in a){names+=k;if(k!=="read")sum+=a[k];}
return [sum,names,("read" in a),("x" in a),("constructor" in a)];}''',
])
def test_lexical_values_prototypes_and_bound_constructors_match_source(tmp_path, js):
    compare_fixture(tmp_path, js)


@pytest.mark.parametrize('js', [
    '''function check(){var log="";function key(n){log+=n;return n;}
var output="";switch(key(2)){case key(1):output+="a";break;default:output+="d";
case key(2):output+="b";case key(3):output+="c";}return [log,output];}''',
    '''function check(){var log="";var output="";function key(n){log+=n;return n;}
switch(key(9)){case key(1):output+="a";break;default:output+="d";
case key(2):output+="b";case key(3):output+="c";}return [log,output];}''',
    '''function check(){var n=0;for(var i=0;i<4;i++){switch(i){case 0:continue;case 1:
for(var j=0;j<3;j++){n++;break;}break;case 2:switch(n){case 1:n+=2;break;default:n=100;}break;default:n+=3;}n+=10;}return n;}''',
    '''function check(){var n=0;switch(2){case 1:n=100;break;case (n++,2):try{n+=3;break;}finally{n+=5;}default:n=200;}return n;}''',
    '''function check(){var C=function(x){this.value=x;};C.make=function(x){return new this(x);};return C.make(3).value;}''',
    '''function check(){var n=2;var x=new function(value){this.value=value+n;}(4);return x.value;}''',
    '''function check(){var a={};return [a===a,a==={},1===1.0,1==="1",0===false,NaN===NaN,NaN!==NaN,"x"==="x"]; }''',
])
def test_source_switch_and_constructor_expressions_match_source(tmp_path, js):
    compare_fixture(tmp_path, js)


def test_pure_helper_closure_owns_receiver_and_shared_mutation(tmp_path):
    compare_fixture(tmp_path, '''function maker(n){var item={value:n,read:function(){return this.value;}};
return function(x){item.value+=x;return item.read();};}
function check(){var a=maker(2);var b=maker(10);return [a(3),b(4),a(5)];}''')


def test_field_function_bodies_are_unique_and_keep_initializer_state(tmp_path):
    prepared = compare_fixture(tmp_path, '''var FieldHost=(function(){function C(){}
C.item={value:1,step:function(n){this.value+=n;return this.value;}};return C;})();
function check(){return [FieldHost.item.step(2),FieldHost.item.step(4),FieldHost.item.value];}''')
    rows=[r for r in prepared['report']['functions'] if r.get('targetLocationKind')=='field_initializer']
    assert rows
    for row in rows:
        assert sum(data.count(('/* source-function:'+row['methodId']+' */').encode())
                   for path,data in prepared['files'].items() if path.endswith('.cs'))==1


def test_unresolved_global_receiver_keeps_one_body_and_its_open_dependency(tmp_path):
    source=tmp_path/'globals.js'
    source.write_text('function install(){var count=1;window.run=function(n){count+=n;return count;};}')
    prepared=prepare(source)
    row=next(r for r in prepared['report']['functions'] if r['kind']=='indexed_method')
    assert row['emissionContract']=='unresolved_global_receiver_member'
    assert row['status']=='embedded_in_owner'
    body=prepared['files'][row['targetPath']].decode()
    assert 'window' in body and 'count' in body
    assert sum(data.count(('/* source-function:'+row['methodId']+' */').encode())
               for path,data in prepared['files'].items() if path.endswith('.cs'))==1


def test_immediate_function_constructor_preserves_body_marker_and_instance(tmp_path):
    compare_fixture(tmp_path,'''function check(){var calls=0;var a=new function(){calls++;this.value=7;};
var b=new function(n){this.value=n;return {value:n+1};}(3);return [a.value,b.value,calls];}''')


def test_factory_result_and_conditional_constructor_preserve_evaluation_order(tmp_path):
    compare_fixture(tmp_path,'''function check(){var log="";var a=new (function(){log+="f";
function C(n){log+="c";this.value=n;}return C;}())(4);
function A(){log+="a";this.value=2;}function B(){log+="b";this.value=3;}
var b=new (false?A:B)();return [a.value,b.value,log];}''')


@pytest.mark.parametrize('js',[
'''function check(){var parent={inherited:8};var o=Object.create(parent);o.b=2;o[10]=3;o[2]=4;
Object.defineProperty(o,"hidden",{value:5});return [Object.keys(o),Object.values(o),Object.entries(o),
Object.getOwnPropertyNames(o),Object.getPrototypeOf(o)===parent,Object.prototype.hasOwnProperty.call(o,"b"),
Object.prototype.hasOwnProperty.call(o,"inherited"),o.propertyIsEnumerable("hidden"),Object.getOwnPropertyDescriptor(o,"hidden")];}''',
'''function check(){var count=0;var proto={};Object.defineProperty(proto,"score",{get:function(){count++;return this.base+1;},set:function(v){count++;this.base=v-1;},enumerable:true,configurable:true});
var a=Object.create(proto),b=Object.create(proto);a.score=4;b.score=8;
return [a.score,b.score,a.base,b.base,count,Object.keys(a),Object.getOwnPropertyDescriptor(a,"score")===undefined,
Object.getOwnPropertyDescriptor(proto,"score").get===Object.getOwnPropertyDescriptor(proto,"score").get];}''',
'''function check(){var log="";var source={};Object.defineProperty(source,"a",{get:function(){log+="g";return 3;},enumerable:true});
var proto={};Object.defineProperty(proto,"a",{set:function(v){log+="s";this.saved=v;}});var target=Object.create(proto);
var same=Object.assign(target,null,source,{b:4});return [same===target,target.saved,target.b,log,Object.keys(target)];}''',
'''function check(){var o={},failed=false;try{Object.defineProperties(o,{a:{value:1},b:{get:2}});}catch(e){failed=true;}
var fixed={};Object.defineProperty(fixed,"nan",{value:NaN});Object.defineProperty(fixed,"nan",{value:NaN});
Object.defineProperty(fixed,"zero",{value:0});var rejected=false;try{Object.defineProperty(fixed,"zero",{value:-0});}catch(e){rejected=true;}
return [Object.keys(o),failed,rejected,Object.is(NaN,NaN),Object.is(0,-0),Object.is(2,2)];}''',
'''function check(){function Base(n){this.value=n;}Base.code=7;Base.prototype.read=function(){return this.value;};
function Child(n){Base.call(this,n);}Object.setPrototypeOf(Child,Base);Child.prototype=Object.create(Base.prototype);
Object.defineProperty(Child.prototype,"constructor",{value:Child,writable:true,configurable:true});
var a=new Child(4);Child.code+=2;return [a.read(),Child.code,Base.code,a instanceof Child,a instanceof Base,
Object.getPrototypeOf(Child)===Base,Child.prototype.constructor===Child,Object.keys(Child)];}''',
'''function check(){"use strict";var o={x:2};var same=Object.freeze(o);var failed=false;try{o.x=3;}catch(e){failed=true;}
var sealed=Object.seal({x:1});sealed.x=4;return [same===o,o.x,failed,Object.isFrozen(o),Object.isSealed(o),Object.isExtensible(o),
Object.isSealed(sealed),Object.isFrozen(sealed),sealed.x,Object.isFrozen(3),Object.isSealed(null)];}''',
'''function check(){var o=Object(),b=new Object(null),a={x:4};var keys=Object.keys;
function local(Object){return Object.read();}return [o===b,Object(a)===a,keys===Object.keys,keys.call(null,a),
Object.keys("ab"),Object.values("ab"),Object.keys(1),Object.prototype.toString.call(undefined),
Object.prototype.toString.call(null),Object.prototype.toString.call([]),local({read:function(){return 7;}})];}''',
'''function check(){var nullProto=Object.create(null);var o=Object.create({hidden:1});
Object.defineProperty(o,"hidden",{value:2,enumerable:false});var keys=[];for(var k in o)keys.push(k);
return [Object.getPrototypeOf(nullProto)===null,!("toString" in nullProto),("toString" in o),keys,
Object.getOwnPropertyDescriptor(o,"absent")===undefined,Object.getOwnPropertyDescriptors(o).hidden.value];}''',
'''function check(){function Target(){}var seen=false;Object.defineProperty(Target,"input",{
set:function(v){seen=this===Target;this.saved=v;},configurable:true});
var assigned=Object.assign(Target,{input:9});return [assigned===Target,seen,Target.saved,Object.keys(Target)];}''',
'''function check(){var O=Object;var plain=new O(),nil=Object.create(null);function test(o,C){return o instanceof C;}
function F(){}var f=F;Object.setPrototypeOf(F,null);return [plain instanceof Object,nil instanceof Object,
test(plain,O),test(nil,O),F instanceof Object,[] instanceof Object];}''',
'''function check(){var log="";function next(x){log+="n";return x;}var n=-next(0),p=-next(-0);
return [Object.is(n,-0),Object.is(p,0),Object.is(+"-0",-0),+null,-false,+true,-"2",log];}''',
'''function check(){var calls=0;Object.defineProperty(Object.prototype,"__greaOwnLiteral",{
set:function(v){calls++;},configurable:true});var o={__greaOwnLiteral:3,__greaOwnLiteral:4,"a] = b":8};
return [calls,o.__greaOwnLiteral,o["a] = b"],Object.keys(o)];}''',
])
def test_object_intrinsics_descriptors_and_prototypes_match_source(tmp_path,js):
    compare_fixture(tmp_path,js)


def test_frozen_source_array_preserves_identity_descriptors_and_mutation_guards(tmp_path):
    compare_fixture(tmp_path, '''function check(){"use strict";
var nested={n:1},a=[1,,nested];a.label="kept";var same=Object.freeze(a),errors=[];
function attempt(fn){try{fn();errors.push(false);}catch(e){errors.push(e instanceof TypeError);}}
attempt(function(){a[0]=8;});attempt(function(){a[1]=8;});attempt(function(){a.length=1;});
attempt(function(){a.push(9);});attempt(function(){a.pop();});attempt(function(){a.splice(0,1);});
attempt(function(){a.label="changed";});attempt(function(){a.push();});attempt(function(){a.sort();});
var empty=Object.freeze([]);attempt(function(){empty.pop();});attempt(function(){empty.unshift();});
nested.n=4;var index=Object.getOwnPropertyDescriptor(a,"0"),length=Object.getOwnPropertyDescriptor(a,"length");
return [same===a,Object.isFrozen(a),Object.isSealed(a),Object.isExtensible(a),Object.isFrozen([]),
index.writable,index.enumerable,index.configurable,length.writable,length.configurable,
0 in a,1 in a,Reflect.deleteProperty(a,"0"),Reflect.deleteProperty(a,"1"),a.length,a[0],a[2].n,a.label,errors];}''')


@pytest.mark.parametrize('js',[
'''function check(){return [511&-(1&3),0|-(1&3),~(-3.5),~(1.2),~NaN,~Infinity,~null,~undefined,
4294967295|0,4294967296|0,-4294967297|0,2147483648|0,-1>>>0,-1>>>1];}''',
'''function check(){return [1<<33,1<<-1,-2147483648>>31,-1>>>32,"3"&true,6^3,6|3,
1<<NaN,1<<Infinity,1<<"2",1<<33.9];}''',
'''function check(){var log="";function step(n){log+=n;return n;}
var value=step(5)&step(3);return [value,log];}''',
])
def test_primitive_bitwise_and_shift_semantics_match_source(tmp_path,js):
    compare_fixture(tmp_path,js)


def test_native_delegate_properties_keep_existing_call_contract(tmp_path):
    from grea.recovery.code.js.code_draft_values import source
    helper=tmp_path/'Values.cs';helper.write_bytes(source('NativeContracts','GreaJsValuesNative'))
    harness=tmp_path/'Check.cs';harness.write_text('''using System;using NativeContracts;
class Check {static void Main(){int calls=0;Func<object,object> callback=x=>{calls++;return (int)x+1;};
dynamic record=new GreaJsValuesNativeObject();record.run=callback;
dynamic function=new GreaJsValuesNativeFunction(0,(receiver,args,self)=>GreaJsValuesNative.Undefined);function.run=callback;
Console.WriteLine(record.run(3)+","+function.run(4)+","+calls);}}''')
    tools,refs=toolchain();target=tmp_path/'Check.dll';rsp=tmp_path/'check.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',
        *['-r:"'+r+'"' for r in refs],'"'+str(helper)+'"','"'+str(harness)+'"']))
    compiled=subprocess.run([tools['dotnet'],tools['compiler'],'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stderr
    assert ran.stdout.strip()=='4,5,2'


def test_computed_constructor_properties_use_function_receiver(tmp_path):
    compare_fixture(tmp_path, '''function check(){
        function Strategy(){}
        var key="SHOW_ALL", slot="selected";
        Strategy[key]=2;
        Object.defineProperty(Strategy,slot,{get:function(){return this[key];},
            set:function(value){this[key]=value;}});
        var before=Strategy[slot];
        Strategy[slot]=7;
        return [before,Strategy[key],Strategy.SHOW_ALL,Strategy["prototype"].constructor===Strategy];
    }''')


def test_for_in_skips_null_and_undefined_exports(tmp_path):
    compare_fixture(tmp_path, '''function check(){var seen=0;for(var key in null)seen++;
        var initial;for(var other in initial)seen++;return seen;}''')


def test_for_in_skips_timer_removed_by_an_earlier_callback(tmp_path):
    compare_fixture(tmp_path, '''function check(){
        var calls=[];
        var timers={
            first:{update:function(){calls.push("first");delete timers.expired;
                timers.added={update:function(){calls.push("added");}};}},
            expired:{update:function(){calls.push("expired");}},
            last:{update:function(){calls.push("last");}}
        };
        for(var key in timers)timers[key].update();
        return [calls,Object.keys(timers)];
    }''')
