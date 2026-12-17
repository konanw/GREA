"""Generated C# against Node for the source global environment and library.

The runner accepts the authored fixtures below and pinned conformance cases.
Each fixture runs once under Node and once as generated C#, after host time has
advanced far enough for its timers and promise jobs to settle.
"""
import json
import subprocess

import pytest

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_compile import toolchain


def run_fixture(tmp_path, js):
    source = tmp_path/'fixture.js'
    source.write_text(js)
    program = js + ';var __r=check();setTimeout(function(){require("fs").writeSync(1,JSON.stringify(__r)+"\\n");},300);'
    node = subprocess.run(['node', '--input-type=commonjs', '-'], input=program.encode('utf-8'),
                          check=True, capture_output=True)
    expected = json.loads(node.stdout.strip().splitlines()[-1])
    prepared = prepare(source)
    row = next(r for r in prepared['report']['functions'] if r['sourceName'] == 'check')
    detail = json.loads(prepared['files'][row['detailsPath']])['records'][row['detailsIndex']]
    receiver = row['targetClass'] if detail['static'] else '(new '+row['targetClass']+'())'
    paths = []
    for rel, data in prepared['files'].items():
        if rel.endswith('.cs'):
            p = tmp_path/rel;p.parent.mkdir(parents=True, exist_ok=True);p.write_bytes(data);paths.append(p)
    helper = prepared['report']['expressionAdapters'][0]['path'].rsplit('/', 1)[-1][:-3]
    harness = tmp_path/'Check.cs'
    harness.write_text('using '+prepared['report']['namespace']+'''; class Check {
static object JsonValue(object value) {
 if (HELPER.IsUndefined(value)) return null;
 if (value is double && (double.IsNaN((double)value) || double.IsInfinity((double)value))) return null;
 if (value is System.Collections.IDictionary) {
  var result=new System.Collections.Generic.Dictionary<string,object>();
  foreach(System.Collections.DictionaryEntry entry in (System.Collections.IDictionary)value)
   if(!HELPER.IsUndefined(entry.Value) && !(entry.Value is HELPERFunction)) result[(string)entry.Key]=JsonValue(entry.Value);
  return result;
 }
 if (value is System.Collections.IList) {
  var result=new System.Collections.Generic.List<object>();
  foreach(object item in (System.Collections.IList)value)result.Add(JsonValue(item));
  return result;
 }
 return value;
}
static void Main(){
 object value=(object)RECEIVER.METHOD();
 HELPER.Tick(250);
 System.Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(JsonValue(value)));
}}'''.replace('HELPER', helper).replace('RECEIVER', receiver).replace('METHOD', row['targetMethod']))
    paths.append(harness)
    tools, refs = toolchain()
    rsp = tmp_path/'check.rsp';target = tmp_path/'Check.dll'
    rsp.write_text('\n'.join(['-nologo', '-target:exe', '-out:"'+str(target)+'"',
        *['-r:"'+r+'"' for r in refs], *['"'+str(p)+'"' for p in paths]]))
    compiled = subprocess.run([tools['dotnet'], tools['compiler'], '@'+str(rsp)], capture_output=True, text=True, timeout=120)
    assert compiled.returncode == 0, compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0', framework=dict(name='Microsoft.NETCore.App', version='8.0.0')))))
    result = subprocess.run([tools['dotnet'], str(target)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout+result.stderr
    assert binary64(json.loads(result.stdout.strip().splitlines()[-1])) == binary64(expected)
    return prepared


def binary64(value):
    """Both sides print the same binary64; only the decimal spelling beyond 2^53 differs."""
    if isinstance(value, list):
        return [binary64(item) for item in value]
    if isinstance(value, dict):
        return {key: binary64(item) for key, item in value.items()}
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > 2**53:
        return float(value)
    return value


ARRAYS = [
    '''function check(){var host={prev:[3,1,2]};var indices=host.prev.map(function(x,i){return i;});
var calls=0;var returned=indices.sort.bind(host)(function(a,b){calls++;return a-b;});
return [returned===host,calls,indices,host.prev];}''',
    '''function check(){var parent={1:"a"};var values=Object.create(parent);values[0]="z";values[3]=void 0;values.length=5;
var sorted=Array.prototype.sort.call(values);
return [sorted===values,values[0],values[1],2 in values,values[2]===void 0,3 in values,4 in values,values.length];}''',
    '''function check(){var locked={0:"b",length:3};Object.defineProperty(locked,"2",{value:"a",configurable:false});
var rejected=[];try{Array.prototype.sort.call(locked);}catch(e){rejected.push(e.name);}
try{Array.prototype.sort.call(null);}catch(e){rejected.push(e.name);}
try{Array.prototype.sort.call({},1);}catch(e){rejected.push(e.name);}
return [rejected,locked[0],locked[1],locked[2]];}''',
    '''function check(){var a=[3,1,2];a.push(5,4);var s=a.slice().sort();var r=a.map(function(x,i){return x*2+i;});
return [a.length,s,r,a.filter(function(x){return x%2;}),a.reduce(function(p,c){return p+c;},0),a.indexOf(5),a.includes(9),
a.join("-"),a.concat([7],8),a.reverse(),a.pop(),a.shift(),a.unshift(0),a,a.splice(1,2,"x","y","z"),a,
[1,[2,[3,[4]]]].flat(),Array.isArray(a),Array.isArray({}),a.some(function(x){return x==="y";}),a.every(function(x){return x;})];}''',
    '''function check(){var a=[5,1,10,2];var b=a.slice().sort(function(x,y){return x-y;});var c=["b","a","C"].sort();
var d=[{k:2,n:"a"},{k:1,n:"b"},{k:2,n:"c"},{k:1,n:"d"}].sort(function(x,y){return x.k-y.k;}).map(function(o){return o.n;});
var e=new Array(3);e[1]=7;var f=Array.from("abc");var g=Array.from({length:3},function(_,i){return i*i;});
var h=[];h[2]=1;h.length=5;var i=[1,2,3];i.length=1;
return [a.slice().sort(),b,c,d,e.length,e[1],f,g,h.length,i,[1,2,3].find(function(x){return x>1;}),[1,2,3].findIndex(function(x){return x>5;}),
[1,2,3].lastIndexOf(3),[1,2,3,4].fill(0,1,3),Array.of(1,2),Array.from([3,4].entries()),Array.from([3,4].keys()),[1,2,3].at(-1),[1,2,3].reduceRight(function(p,c){return p+"-"+c;})];}''',
    '''function check(){var out=[];var arr=[1,2,3];for(var v of arr){out.push(v*2);}for(var k in arr){out.push(k);}
for(var ch of "hé"){out.push(ch);}var o={a:1,b:2};for(var key in o)out.push(key+o[key]);
var copy=Array.prototype.slice.call(arguments.length?arguments:[9,8],0);
function args(){return Array.prototype.slice.call(arguments,1);}
return [out,copy,args(1,2,3),Math.max.apply(null,[1,5,3]),Math.min.apply(Math,arr),[].concat.apply([],[[1],[2,3]])];}''',
]

STRINGS = [
    '''function check(){var text="ignored",split="".split,indirect=text.split,upper="a".toUpperCase;
var number=(255).toString,boolean=true.valueOf,record={split:7};
return [split===String.prototype.split,split===indirect,split.call("a-b","-"),upper.call("hi"),
number.call(255,16),boolean.call(false),record.split,"x".absent===undefined];}''',
    '''function check(){var s="Hello, World";
return [s.length,s.charAt(1),s.charCodeAt(1),s.indexOf("o"),s.lastIndexOf("o"),s.slice(-5),s.substring(7,2),s.substr(-5,3),
s.toUpperCase(),s.toLowerCase(),s.split(", "),s.split(""),s.split("o",2),"  x ".trim(),"x".padStart(3,"ab"),"x".padEnd(4),"ab".repeat(3),
s.replace("o","0"),s.includes("World"),s.startsWith("Hell"),s.endsWith("d"),s[0],"a-b-c".split("-").join("+"),"abc".concat(1,null),
String(12.5),String(null),String(undefined),String(true),String([1,[2,3]]),String({}),"b".localeCompare("a"),"x".at(0)];}''',
    '''function check(){
return ["a1b22c333".replace(/\\d+/g,"#"),"a1b22".replace(/(\\d)/,"[$1]"),"x-y".replace(/(\\w)-(\\w)/,"$2-$1"),
"aBc".replace(/b/i,function(m){return m.toUpperCase()+"!";}),"2024-01-05".match(/(\\d+)-(\\d+)-(\\d+)/).slice(1),
"a,b;c".split(/[,;]/),/^\\d+$/.test("123"),/^\\d+$/.test("12a"),"aXbXc".match(/X/g),"none".match(/X/g),"abc".search(/c/),
"1 2  3".split(/\\s+/),"camelCaseText".replace(/[A-Z]/g,function(c){return "_"+c.toLowerCase();}),
new RegExp("a+","g").exec("caat")[0],"a.b".replace(".","\\\\$&"),"aaa".replaceAll("a","b"),/a/.source,/a/gi.flags];}''',
]

NUMBERS = [
    '''function check(){
return [1/2,7/2,10/5,7%3,-7%3,5.5%2,2147483647+1,2147483647*2,65536*65536,-2147483648-1,0.1+0.2,1e21,1e-7,123456789012345680000,
(1.005).toFixed(2),(2.5).toFixed(0),(1.45).toFixed(1),(255).toString(16),(255).toString(2),(0.5).toString(2),(1234.5678).toFixed(2),
parseInt("42px"),parseInt("ff",16),parseInt("0x1f"),parseFloat("3.14abc"),parseFloat(".5"),Number("12"),Number(""),Number(" 7 "),Number(true),Number(null),
Number.isInteger(5),Number.isInteger(5.5),Number.MAX_SAFE_INTEGER,isNaN("x"),isFinite("5"),(25).toString(),String(-0),String(1e21),String(0.000001),String(1e-7),
(12.345).toPrecision(3),(0.00001).toPrecision(2),(123456).toExponential(2)];}''',
    '''function check(){
return [Math.floor(-1.5),Math.ceil(1.2),Math.round(2.5),Math.round(-2.5),Math.round(1.4),Math.trunc(-1.9),Math.abs(-3),Math.max(1,2,3),Math.min(),Math.max(),
Math.pow(2,10),Math.sqrt(16),Math.sign(-2),Math.hypot(3,4),Math.cbrt(27),Math.log2(8),Math.PI>3,Math.imul(65536,65536),Math.clz32(1),
1+"2","1"+2,1+null,"a"+null,"a"+undefined,"a"+true,true+1,[1,2]+"x",1+[2],"5"*"2","6"/2,"3"-1,-"4",+"1e2",
"a"<"b","10"<"9",10<9,"10"<9,null>=0,2>1>0,1<2<3,"B"<"a",3>"2"];}''',
    '''function check(){var d=new Date(Date.UTC(2024,0,31,12,30,45,123));var e=new Date(2024,1,29,8,5,9);var f=new Date("2024-03-10T08:00:00Z");
var g=new Date(d.getTime());g.setUTCDate(g.getUTCDate()+1);var h=new Date(2024,0,1);h.setMonth(h.getMonth()+13);
return [d.getTime(),d.toISOString(),d.getUTCFullYear(),d.getUTCMonth(),d.getUTCDate(),d.getUTCDay(),d.getUTCHours(),d.getUTCMilliseconds(),
e.getFullYear(),e.getMonth(),e.getDate(),e.getDay(),e.getHours(),e.getMinutes(),e.getSeconds(),f.getTime(),g.toISOString(),
h.getFullYear(),h.getMonth(),JSON.stringify({d:d}),f-d,new Date("2024-01-05").getTime(),new Date(2024,0,5).getTime()===new Date("2024-01-05T00:00:00").getTime(),
typeof Date.now(),new Date(NaN).getTime()===new Date("bad").getTime(),e.getTimezoneOffset(),Date.parse("2024-03-10T08:00:00+08:00")];}''',
]

OBJECTS = [
    '''function check(){var text=JSON.stringify({a:1,b:[1,"x",null,true,{c:2.5}],d:undefined,e:function(){},f:"q\\"\\n",g:null});
var parsed=JSON.parse('{"x":[1,2,{"y":"z"}],"n":-1.5e2,"t":true,"u":null,"s":"a\\\\u0041"}');
var pretty=JSON.stringify({a:[1,2],b:{}},null,2);var revived=JSON.parse("[1,2,3]",function(k,v){return typeof v==="number"?v*2:v;});
var failed;try{JSON.parse("{bad");failed=false;}catch(e){failed=e instanceof SyntaxError;}
return [text,parsed,pretty,revived,failed,JSON.stringify("x"),JSON.stringify(null),JSON.stringify([undefined]),JSON.stringify({a:1,b:2},["b"])];}''',
    '''function check(){var o={_v:1,get v(){return this._v*2;},set v(x){this._v=x;},["k"+1]:5,m(){return 7;}};o.v=10;
var copy=Object.assign({},o,{z:1});var spread={...{a:1,b:2},b:3};delete copy.z;var keys=Object.keys(o);
var m=new Map([["a",1]]);m.set("b",2).set(1,"n").set("a",9);var s=new Set([1,2,2,3]);s.add(4);s.delete(1);
var order=[];m.forEach(function(v,k){order.push(k+":"+v);});var w=new WeakMap();var key={};w.set(key,5);
var pairs=[];for(var e of m){pairs.push(e[0]);}
return [o.v,o._v,o.k1,o.m(),keys,copy.v,spread,("z" in copy),m.size,m.get("a"),m.has(1),m.get(1),order,s.size,s.has(2),Array.from(s),
Array.from(m.keys()),w.get(key),w.has({}),pairs,Object.entries({a:1}).map(function(p){return p.join("=");}),Object.values({a:1,b:2})];}''',
    '''function check(){var out=[];var Base=function(n){this.n=n;};Base.prototype.name=function(){return "B"+this.n;};
try{throw new Error("boom");}catch(e){out.push(e.message,e.name,e instanceof Error,String(e));}
try{null.x;}catch(e){out.push(e instanceof TypeError);}
try{undefinedFunctionName();}catch(e){out.push(e instanceof ReferenceError,e.name);}
try{throw {code:7};}catch(e){out.push(e.code);}
try{throw "text";}catch(e){out.push(e);}finally{out.push("finally");}
var te=new TypeError("bad");out.push(te instanceof Error,te.name,te.message,typeof missingGlobal,typeof Math,typeof parseInt);
var b=new Base(2);out.push(b.name(),b instanceof Base,[] instanceof Array,({}) instanceof Object,new Date(0) instanceof Date);
outer:for(var i=0;i<3;i++){for(var j=0;j<3;j++){if(j===1)continue outer;if(i===2)break outer;out.push(i+""+j);}}
block:{out.push("in");if(out.length)break block;out.push("never");}
var n=0;for(var k in {a:1,b:2}){n++;}out.push(n,k);
return out;}''',
    '''function check(){var buffer=new ArrayBuffer(16),bytes=new Uint8Array(buffer);
var types=[Int8Array,Uint8Array,Uint8ClampedArray,Int16Array,Uint16Array,Int32Array,Uint32Array,Float32Array,Float64Array];
var result=types.map(function(T){var a=T.of(2,4);return [a.constructor===T,Object.getPrototypeOf(a)===T.prototype,
T.prototype.constructor===T,T.prototype.BYTES_PER_ELEMENT,a.subarray(1).constructor===T,a.slice(1).constructor===T,
a.map(function(x){return x+1;}).constructor===T,a.filter(function(x){return x>2;}).constructor===T,
a instanceof T,a instanceof Array,Array.isArray(a),typeof a.push];});
var sub=bytes.subarray(1,4);sub[0]=9;
return [result,bytes[1],bytes instanceof Int8Array,bytes.constructor===Uint8Array,sub.buffer===buffer,
Object.getPrototypeOf(Uint8Array.prototype)===Object.getPrototypeOf(Float32Array.prototype)];}''',
    '''function check(){var buffer=new ArrayBuffer(8);var view=new DataView(buffer);view.setUint16(0,513);view.setInt32(4,-2,true);
var bytes=new Uint8Array(buffer);var floats=new Float32Array([1.5,2.5]);var ints=new Int16Array(3);ints[0]=70000;ints.set([1,2],1);
var sub=bytes.subarray(4,6);sub[0]=9;var u32=new Uint32Array([4294967295]);var clamp=new Uint8ClampedArray([300,-5,1.5]);
return [Array.from(bytes),view.getUint16(0),view.getUint8(1),view.getInt32(4,true),floats.length,floats[1],Array.from(ints),bytes[4],
bytes.length,bytes.byteLength,floats.byteLength,u32[0],Array.from(clamp),Array.prototype.slice.call(bytes,0,2),bytes instanceof Uint8Array,
encodeURIComponent("a b&c/中"),decodeURIComponent("%E4%B8%AD%20x"),encodeURI("a b/c?d=1")];}''',
]

ASYNC = [
    '''function check(){var log=[];
Promise.resolve(1).then(function(v){log.push("then"+v);return v+1;}).then(function(v){log.push("then"+v);throw new Error("x");})
 .catch(function(e){log.push("catch"+e.message);return 5;}).finally(function(){log.push("finally");}).then(function(v){log.push("end"+v);});
new Promise(function(resolve){setTimeout(function(){resolve("late");},20);}).then(function(v){log.push(v);});
Promise.all([1,Promise.resolve(2),new Promise(function(r){setTimeout(function(){r(3);},10);})]).then(function(v){log.push("all"+v.join(""));});
Promise.race([new Promise(function(r){setTimeout(function(){r("slow");},30);}),new Promise(function(r){setTimeout(function(){r("fast");},5);})]).then(function(v){log.push(v);});
var ticks=0;var id=setInterval(function(){ticks++;if(ticks===3){clearInterval(id);log.push("ticks"+ticks);}},15);
var cancelled=setTimeout(function(){log.push("never");},1);clearTimeout(cancelled);
setTimeout(function(a,b){log.push("args"+a+b);},0,1,2);log.push("sync");
return log;}''',
]


@pytest.mark.parametrize('js', ARRAYS)
def test_array_library_matches_source(tmp_path, js):
    run_fixture(tmp_path, js)


@pytest.mark.parametrize('js', STRINGS)
def test_string_and_pattern_library_matches_source(tmp_path, js):
    run_fixture(tmp_path, js)


@pytest.mark.parametrize('js', NUMBERS)
def test_number_math_and_date_library_matches_source(tmp_path, js):
    run_fixture(tmp_path, js)


@pytest.mark.parametrize('js', OBJECTS)
def test_object_collection_error_and_binary_library_matches_source(tmp_path, js):
    run_fixture(tmp_path, js)


@pytest.mark.parametrize('js', ASYNC)
def test_promise_jobs_and_host_timers_match_source_order(tmp_path, js):
    run_fixture(tmp_path, js)


def test_unregistered_host_global_is_a_source_reference_error_and_registration_resolves_it(tmp_path):
    prepared = run_fixture(tmp_path, '''function check(){var seen;try{seen=engineNamespace.version;}catch(e){seen=e.name+":"+e.message;}return [seen,typeof engineNamespace];}''')
    text = '\n'.join(v.decode() for k, v in prepared['files'].items() if k.endswith('.cs'))
    assert '.Global.engineNamespace' in text and 'public static void DefineGlobal(string name, object value)' in text
    assert prepared['report']['diagnostics']['countsByCode']['source_global_lookup'] >= 2


def test_legacy_proto_accessor_preserves_promise_and_object_prototypes(tmp_path):
    run_fixture(tmp_path, """function check(){
var promise=Promise.resolve(1),proto=promise.__proto__;
proto.$event=function(x){return this===promise?x+3:-1;};
var first=promise.$event(4),same=proto===Promise.prototype;
var desc=Object.getOwnPropertyDescriptor(Object.prototype,"__proto__");
var parent={tag:9},obj={};obj.__proto__=parent;var inherited=obj.tag;
obj.__proto__=123;var ignored=obj.__proto__===parent;
var bare=Object.create(null);bare.__proto__=parent;
return [first,same,desc.enumerable,desc.configurable,typeof desc.get,typeof desc.set,
        inherited,ignored,Object.getPrototypeOf(bare)===null,bare.__proto__===parent];}
""")


def test_legacy_proto_accessor_respects_shadowing_and_mutation_failures(tmp_path):
    run_fixture(tmp_path, """function check(){
var descriptor=Object.getOwnPropertyDescriptor(Object.prototype,"__proto__"),events=[];
var shadow={};Object.defineProperty(shadow,"__proto__",{value:3,writable:true,configurable:true});
shadow.__proto__=4;events.push(shadow.__proto__,Object.getPrototypeOf(shadow)===Object.prototype);
var a={},b={};a.__proto__=b;try{b.__proto__=a;}catch(e){events.push(e.name);}
var sealed=Object.preventExtensions({});try{sealed.__proto__={};}catch(e){events.push(e.name);}
try{descriptor.get.call(null);}catch(e){events.push(e.name);}
events.push(descriptor.get.call("abc")===String.prototype);
descriptor.set.call(1,{});descriptor.set.call(a,42);events.push(a.__proto__===b);
return events;}
""")


def test_source_property_names_with_dollar_keep_identity_receiver_and_order(tmp_path):
    run_fixture(tmp_path, '''function check(){
var order=[],obj={$value:2,_value:40,
  get $method(){order.push("get");return function(n){this.$value+=n;return this.$value;};}};
var first=obj.$method((order.push("arg"),3)),old=obj.$value++;
obj.$value=10;var sum=(obj.$value+=2),cached=obj.$value;
var replaced=false;function receiver(){order.push("receiver");return obj;}
var second=receiver().$method((order.push("arg2"),4));
return [first,old,sum,cached,second,obj.$value,obj._value,order.join(","),replaced];}''')


@pytest.mark.parametrize('js', [
    '''"use strict";
function check(){globalThis.present=1;present=2;
  try{$absent=42;return "assigned";}catch(e){return [e.name,typeof $absent,present];}}''',
    '''function check(){
  function strict(){"first directive";"use strict";
    return function(){try{absent=42;return "assigned";}catch(e){return e.name;}};}
  function sloppy(){var marker=0;"use strict";$created=7;return $created;}
  return [strict()(),typeof absent,sloppy(),globalThis.$created];}''',
])
def test_global_assignment_uses_the_lexical_strict_mode(tmp_path, js):
    run_fixture(tmp_path, js)


def test_array_holes_remain_distinct_from_explicit_undefined(tmp_path):
    run_fixture(tmp_path, '''function check(){
var a=new Array(3);a[1]=7;var visits=[];
a.forEach(function(v,i){visits.push(i);a.push(9);});
var b=[,undefined,4];delete b[2];b.length=4;b[5]=6;
var mapped=b.map(function(v,i){return i;});
var slice=b.slice();var reversed=b.slice().reverse();var joined=b.concat([,8]);
var sorted=b.slice().sort();var removed=slice.splice(1,3);
return [Object.keys(a),visits,Object.keys(b),1 in b,2 in b,
Object.getOwnPropertyDescriptor(b,2)===undefined,b.indexOf(undefined),new Array(2).includes(undefined),
Object.keys(mapped),b.reduce(function(x,y){return y;}),b.reduceRight(function(x,y){return x;}),
Object.keys(reversed),Object.keys(joined),Object.keys(sorted),Object.keys(removed),Object.keys(slice),
b.flat(),Array.from(b),JSON.stringify(b)];}''')


def test_find_variants_retain_starting_length_and_value(tmp_path):
    run_fixture(tmp_path, '''function check(){
var a=[3,2,1], forward=[], reverse=[], growth=[];
var first=a.find(function(v,i){forward.push([i,v]);if(i===0)a.length=1;return false;});
var at=a.findIndex(function(v,i){growth.push(i);if(i===0)a.push(4);return false;});
var b=[1,2,3];
var last=b.findLast(function(v,i){reverse.push([i,v]);b.length=0;return i===1;});
var c=[1,2];var old=c.find(function(v,i){c[i]=8;return true;});
var lastIndex=c.findLastIndex(function(v,i){c.length=0;return i===0;});
var record={length:3,0:"first",2:"old"};var live=[];
Array.prototype.find.call(record,function(v,i){
  live.push(v);if(i===0){record[1]="added";delete record[2];record.length=1;}return false;});
return [forward,first,at,growth,reverse,last,old,lastIndex,live];}''')


def test_promise_executor_shares_one_resolution_across_adoption(tmp_path):
    run_fixture(tmp_path, '''function check(){var result=[];
function record(x){result.push(x);}
new Promise(function(resolve,reject){resolve(Promise.resolve("ready"));reject("cancel");}).then(record,record);
new Promise(function(resolve){resolve({then:function(ok,bad){ok("thenable");bad("second");}});
  throw new Error("after resolve");}).then(record,record);
new Promise(function(resolve,reject){reject("first reject");resolve("ignored");}).then(record,record);
new Promise(function(resolve){resolve(new Promise(function(ok){setTimeout(function(){ok("late");},5);}));
  resolve("second resolve");}).then(record,record);
return result;}''')

def test_component_event_listener_collection_iterators(tmp_path):
    run_fixture(tmp_path, """function check(){
var set=new Set(["a","b"]), it=set[Symbol.iterator](), values=[it.next().value];
set.delete("a");set.delete("b");set.add("c");values.push(it.next().value);
set.clear();set.add("d");values.push(it.next().value,it.next().done);set.add("late");values.push(it.next().done);
var map=new Map([["event",set]]), entries=map.entries(), pair=entries[Symbol.iterator]().next().value;
return [values,pair[0],Array.from(pair[1].values()),Array.from(map.keys()),entries.next().done];
}""")


def test_fixture_source_exceeding_windows_argument_limit(tmp_path, monkeypatch):
    js = '/*' + 'x' * 32767 + '*/\nfunction check(){return 42;}'
    run = subprocess.run

    def with_windows_command_limit(args, **kwargs):
        if args[0] == 'node':
            command = subprocess.list2cmdline(args)
            if len(command.encode('utf-16-le')) // 2 >= 32767:
                error = FileNotFoundError('simulated Windows command line limit')
                error.winerror = 206
                raise error
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', with_windows_command_limit)
    run_fixture(tmp_path, js)
