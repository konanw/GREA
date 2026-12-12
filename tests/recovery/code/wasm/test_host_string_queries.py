import json
import os
import subprocess

import pytest

from grea.host.provider_tools import acorn_file, node_executable
from grea.recovery.code.wasm import host_imports
from grea.recovery.code.wasm.host_string_queries import consumers, return_wrapper
from recovery.code.wasm.test_erased_receiver import run_managed


SOURCE = '''define("options",function(require,module,exports){var opt={title:"原始",nested:[1,!1]};World.Options=opt,World.Text=JSON.stringify(opt);});
define("engine",function(require,module,exports){function engine(){
    function lengthBytesUTF8(s){for(var n=0,i=0;i<s.length;++i){var c=s.charCodeAt(i);
        c>=55296&&c<=57343&&(c=65536+((1023&c)<<10)|1023&s.charCodeAt(++i)),c<=127?++n:n+=c<=2047?2:c<=65535?3:4}return n}
    function stringToUTF8Array(s,h,p,m){if(!(m>0))return 0;for(var start=p,end=p+m-1,i=0;i<s.length;++i){var c=s.charCodeAt(i);
        if(c>=55296&&c<=57343)c=65536+((1023&c)<<10)|1023&s.charCodeAt(++i);
        if(c<=127){if(p>=end)break;h[p++]=c}else if(c<=2047){if(p+1>=end)break;h[p++]=192|c>>6,h[p++]=128|63&c}
        else if(c<=65535){if(p+2>=end)break;h[p++]=224|c>>12,h[p++]=128|c>>6&63,h[p++]=128|63&c}
        else{if(p+3>=end)break;h[p++]=240|c>>18,h[p++]=128|c>>12&63,h[p++]=128|c>>6&63,h[p++]=128|63&c}}
        return h[p]=0,p-start}
    function stringToUTF8(s,p,n){return stringToUTF8Array(s,HEAPU8,p,n)}
    var Encoder={pack:function(s){var n=lengthBytesUTF8(s)+1,p=_malloc(n);return stringToUTF8(s,p,n),p}};
    var cache={info:null};
    function first(){var v="default",o=World.Options;return o&&(v=o.title),Encoder.pack(v)}
    function second(){var v="",o=World.Options;return o&&(v=Encoder.pack(o.title)),v}
    function third(){var v="",o=World.Text;return o&&(v=Encoder.pack(o)),v}
    function fourth(){var v="",i=cache.info;if(i||(i=Device.read(),cache.info=i),i){var o=World.Options;
        v=o&&o.suffix&&""!=o.suffix?Encoder.pack(i.label+o.suffix):Encoder.pack(i.label)}return v}
    var entries={a:first,b:second,c:third,d:fourth};
    function bind(){var table={host:entries};Module.instantiateWasm(table,null)}bind()
}engine()});'''


def project(tmp_path, source=SOURCE):
    script, request, output, linkage = [tmp_path/n for n in ('source.js','request.json','host.js','links.json')]
    script.write_text(source)
    request.write_text(json.dumps(dict(projection='host-string-queries',frameworkModule='engine',importTable='entries',
        initializerModule='options',optionsObject='World.Options',serializedObject='World.Text',stringEncoder='Encoder.pack',
        snapshotCache='cache.info',snapshotQuery='Device.read',imports=[dict(module='host',name=c) for c in 'abcd'])))
    run = subprocess.run([node_executable(),host_imports.HERE/'host_imports.cjs',script,request,output,linkage],
                         env=dict(os.environ,GREA_ACORN_FILE=acorn_file()),capture_output=True,text=True)
    return run, output, linkage


def test_source_and_both_consumers_distinguish_null_and_allocated_empty(tmp_path):
    result, output, links = project(tmp_path)
    assert result.returncode == 0,result.stderr
    files = {}
    def save(name, data):
        files[name]=tmp_path/name
        files[name].write_bytes(data)
        return files[name]
    mapping=json.loads(links.read_bytes())
    cls,_,managed,plugin=consumers(mapping,output.read_bytes(),save)
    serialized='{"title":"原始","nested":[1,false]}'
    assert mapping['stringConfiguration']['serialized']==serialized
    run_managed(tmp_path,managed.read_text()+r'''
class Program {
    static int Main() {
        if (Host.Read0()!="原始" || Host.Read1()!="原始" || Host.Read2()!=Host.Serialized) return 1;
        Host.Options=null; Host.Serialized="";
        if (Host.Read0()!="default" || Host.Read1()!=null || Host.Read2()!=null) return 2;
        int calls=0;
        var fields=new System.Collections.Generic.Dictionary<string,string>();
        Host.Options=fields; fields["title"]=""; fields["suffix"]="后";
        Host.ReadSnapshot=()=>{calls++;return new System.Collections.Generic.Dictionary<string,string>{{"label","机"}};};
        if(Host.Read0()!="" || Host.Read1()!="" || Host.Read3()!="机后" || Host.Read3()!="机后" || calls!=1) return 3;
        fields["title"]="🌟\0tail"; if(Host.Read1()!="🌟")return 4;
        fields["title"]="\uD800"; if(Host.Read0()!=char.ConvertFromUtf32(65536))return 5;
        fields.Remove("title");
        try { Host.Read0(); return 6; } catch (System.ArgumentNullException) { return 0; }
    }
}'''.replace('Host.','Grea.Recovery.'+cls+'.'))
    browser=r'''
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const heap=new Uint8Array(4096);let at=16;
const env=vm.createContext({HEAPU8:heap,_malloc(n){let p=at;at+=n;return p},LibraryManager:{library:{}},mergeInto:Object.assign});
const evaluate=s=>vm.runInContext(s,env);
evaluate('var World={},Device={read(){return {label:"机"}}},methods,Module={instantiateWasm(x){methods=x.host}},define=(k,init)=>init()');
evaluate(fs.readFileSync(process.argv[1],"utf8"));
const proj=evaluate(fs.readFileSync(process.argv[2],"utf8"));evaluate(fs.readFileSync(process.argv[3],"utf8"));
const lib=env.LibraryManager.library, cls=process.argv[4], state=cls+"State";env[state]=lib["$"+state];
function read(p){if(!p)return null;let end=p;while(heap[end])++end;return new TextDecoder().decode(heap.slice(p,end))}
const groups=[Object.values(env.methods),["a","b","c","d"].map(k=>proj["host."+k]),[0,1,2,3].map(i=>lib[cls+"Read"+i])];
const text=env.World.Text;
for(const f of groups){env.World={Options:{title:"原始"},Text:text};assert.equal(read(f[0]()),"原始");assert.equal(read(f[2]()),text);
    env.World.Options=null;env.World.Text="";assert.equal(read(f[0]()),"default");assert.equal(f[1]()|0,0);assert.equal(f[2]()|0,0);
    env.World.Options={title:"",suffix:"后"};const empty=f[1]()|0;assert(empty>0);assert.equal(read(empty),"");
    env.World.Options.title="🌟\0tail";assert.equal(read(f[1]()),"🌟");env.World.Options.title="\ud800";assert.equal(read(f[0]()),String.fromCodePoint(65536));
    env.World.Options.title=undefined;assert.throws(f[1]);assert.equal(read(f[3]()),"机后");}
env.World=undefined;env.Device=undefined;env[state].imports=null;let calls=0;env[state].snapshot={read(){calls++;return {label:"设备"}}};
assert.equal(read(groups[2][2]()),text);assert.equal(read(groups[2][3]()),"设备");assert.equal(read(groups[2][3]()),"设备");assert.equal(calls,1);
'''
    subprocess.run([node_executable(),'-e',browser,tmp_path/'source.js',output,plugin,cls],check=True)


@pytest.mark.parametrize(('old','new'),[
    ('JSON.stringify(opt)','JSON.stringify({})'),('title:"原始"','title:extra()'),
    ('_malloc(n)','_malloc(n+1)'),('h[p]=0','h[p]=1'),
    ('cache.info=i','cache.info=null'),('var entries','cache.info=Device.read(); var entries'),
    ('o&&(v=o.title)','o&&(v=o.other||o.title)'),
])
def test_unproved_encoding_or_query_is_rejected(tmp_path, old, new):
    result,output,_=project(tmp_path,SOURCE.replace(old,new))
    assert result.returncode != 0 and not output.exists()


def test_native_result_ownership_across_direct_and_shared_table_calls():
    result = dict(params=[127],results=[127])
    release = dict(params=[127],results=[])
    table = dict(tables=[dict(module='host',name='functions',elementType=112)])
    info = (None,{8:dict(sha256='decode'),9:dict(sha256='release')},None,dict(utf8ToString=8,freeUtf8=9))
    def check(ops, *, slots=None, types=None):
        return return_wrapper(ops,[127,127],result,dict(functionIndex=7,signature=dict(params=[],results=[127])),
            'private static extern string Read() { }','a',dict(a=info,b=info),
            slots if slots is not None else {24:[('b',8)],25:[('b',9)]},
            dict(a=table,b=table),types or {1:result,0:release})
    direct=[(16,7),(33,1),(32,1),(16,8),(33,2),(32,1),(16,9),(32,2),(11,)]
    shared=direct[:3]+[(65,24),(17,1,0)]+direct[4:6]+[(65,25),(17,0,0)]+direct[7:]
    assert check(direct)['decode']['functionIndex']==8
    assert check(shared)['release']['slot']==25
    for malformed in (direct[:6]+direct[7:],direct[:4]+[(33,1)]+direct[5:],direct[:-2]+[(32,1),(16,9)]+direct[-2:],
                      direct[:5]+[(32,0)]+direct[6:]):
        with pytest.raises(ValueError):check(malformed)
    with pytest.raises(ValueError):check(shared,slots={24:[('b',8),('a',8)],25:[('b',9)]})
    with pytest.raises(ValueError):check(shared,types={1:release,0:result})
