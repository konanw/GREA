import json
import subprocess

import pytest

from grea.recovery.code.js.code_graph import draft_records
from grea.recovery.code.js.code_draft_environment import render_module
from grea.recovery.code.js.code_draft_symbols import DraftSymbols
from grea.recovery.code.js.code_drafts import _class_records, _identifier
from grea.recovery.code.js.code_draft_values import source as value_source
from .test_code_draft_compile import toolchain


def module_for(tmp_path, text):
    source=tmp_path/'module.js';source.write_text(text)
    rows=list(draft_records(source,module_ids=['function@0']));header=rows[0]
    _,_,names=_class_records(header)
    planner=DraftSymbols(header,names,_identifier)
    method=header['moduleEnvironments'][0]
    tree=dict(type=method['astType'],id=method['functionIdentifier'],params=method['params'],**method['sourceBytes'],
              body=dict(type='BlockStatement',**method['bodyBytes'],body=[r['ast'] for r in rows if r['record']=='module-part']))
    return render_module(method,tree,source.read_bytes(),class_name='ModuleBody',semantic_runtime='GreaJsValuesTest',planner=planner)


@pytest.mark.parametrize('source,js_check,cs_check', [
    ('''function create(start){var shared=start;var first=read();
function read(){return shared;}var update=function(n){shared+=n;return shared;};
return {read:read,update:update,first:first};}''',
     'const a=create(2),b=create(10);return [a.first,a.update(3),b.read(),a.read(),b.update(1),a.read()];',
     'dynamic a=ModuleBody.Invoke(Values.Undefined,new object[]{2}),b=ModuleBody.Invoke(Values.Undefined,new object[]{10});return new object[]{a.first,a.update(3),b.read(),a.read(),b.update(1),a.read()};'),
    ('''function create(start){var before=odd(3);function even(n){return n?odd(n-1):start;}
function odd(n){return n?even(n-1):start+1;}return [before,even(4),odd(4)];}''',
     'return create(7);',
     'return ModuleBody.Invoke(Values.Undefined,new object[]{7});'),
    ('''function create(start){var sum=0;for(var i=0;i<3;i++){sum+=i;}var item;
for(var item in {a:2,b:3})sum+=item==="a"?2:3;
var read=()=>[i,item,sum,this.tag,arguments.length,start];var start;return read();}''',
     'return create.call({tag:8},4,9);',
     'return ModuleBody.Invoke(new ValuesObject { ["tag"]=8 },new object[]{4,9});'),
    ('''function create(start){var log="";var shared=start;
var Ctor=(function(){log+="f";function C(n){log+="c";this.value=shared+n;}
C.prototype.add=function(n){shared+=n;this.value=shared;return this.value;};return C;})();
var alias=Ctor;var a=new alias(2);var b=new Ctor(3);return [a.add(4),b.add(1),a.value,b.value,log];}''',
     'return create(5);',
     'return ModuleBody.Invoke(Values.Undefined,new object[]{5});'),
    ('''function create(box){box.value+=2;throw "stop";box.value+=100;}''',
     'const box={value:1};try{create(box);}catch(e){}return box.value;',
     'dynamic box=new ValuesObject { ["value"]=1 };try{ModuleBody.Invoke(Values.Undefined,new object[]{box});}catch(System.Exception){}return box.value;'),
    ('''function create(){var vector={x:7,length:function(){return this.x;},read:function(){return this.length();}};
return [vector.length(),vector["length"](),vector.read(),[2,3].length,"food".length];}''',
     'return create();',
     'return ModuleBody.Invoke(Values.Undefined,System.Array.Empty<object>());'),
    pytest.param('''function create(){var reads=0,keys=0;var Ctor=(function(){function List(){this.pending=true;this.extra=3;}
List.prototype.resume=function(){Object.defineProperty(this,"pending",{get:function(){reads++;return true;},configurable:true});
var removed=delete this.pending,computed=delete this[(keys++,"extra")];
return [removed,computed,"pending" in this,"extra" in this,reads,keys];};return List;})();var list=new Ctor();return list.resume();}''',
     'return create();',
     'return ModuleBody.Invoke(Values.Undefined,System.Array.Empty<object>());',
     id='delete-source-owned-properties'),
])
def test_module_parts_preserve_state_order_frames_and_independent_invocations(tmp_path,source,js_check,cs_check):
    module=module_for(tmp_path,source)
    # Authored fixtures only. No source game or excluded library is evaluated.
    expected=json.loads(subprocess.run(['node','-e',source+'console.log(JSON.stringify((function(){'+js_check+'})()));'],check=True,capture_output=True,text=True).stdout)
    path=tmp_path/'Module.cs';path.write_text('\n'.join('using '+u+';' for u in module['usings'])+'\nnamespace Tests.Modules {\n'+module['source']+'\n}')
    support=tmp_path/'Values.cs';support.write_bytes(value_source('Tests.Modules','GreaJsValuesTest'))
    harness=tmp_path/'Check.cs';harness.write_text('using Tests.Modules;using Values=Tests.Modules.GreaJsValuesTest;using ValuesObject=Tests.Modules.GreaJsValuesTestObject;class Check {static object Run(){'+cs_check+'}static void Main(){System.Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(Run()));}}')
    tools,refs=toolchain();target=tmp_path/'Check.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*['-r:"'+r+'"'for r in refs],*['"'+str(p)+'"' for p in [path,support,harness]]]))
    compiled=subprocess.run([tools['dotnet'],tools['compiler'],'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
    assert json.loads(ran.stdout)==expected
    assert module['sourceExecuted'] is False
    assert 'static dynamic Slot_' not in module['source']
    assert all(module['source'].count(row['marker'])==1 for row in module['embeddedFunctions'])


@pytest.mark.parametrize('source',[
    'function create(a){if(a)return 1;return 2;}',
    'function create(){let a=1;return a;}',
    'function create({value}){return value;}',
    'function create(){if(true){function f(){return 1;}}return f();}',
    'function create(){function f(){return 1;}function f(){return 2;}return f();}',
    'async function create(){return 1;}',
    'function* create(){return 1;}',
])
def test_module_rejects_unproven_completion_and_storage_contracts(tmp_path,source):
    with pytest.raises(ValueError):module_for(tmp_path,source)


def test_module_stream_preserves_parent_identity_part_order_and_source_bytes(tmp_path):
    from grea.recovery.io import sha
    text='''function outer(start){var shared=start;function inner(){shared++;return shared;}
var label="中文";return inner;}throw new Error("source must never execute");'''
    source=tmp_path/'modules.js';source.write_text(text);raw=source.read_bytes()
    outer='function@0';inner='function@'+str(raw.index(b'function inner'))
    rows=list(draft_records(source,module_ids=[outer,inner]));header=rows[0]
    modules={m['id']:m for m in header['moduleEnvironments']}
    assert modules[outer]['parentModuleId'] is None and modules[inner]['parentModuleId']==outer
    assert {b['name'] for b in modules[outer]['bindings']}=={'start','shared','inner','label'}
    parts=[r for r in rows if r['record']=='module-part']
    for sid,module in modules.items():
        own=[r for r in parts if r['moduleId']==sid]
        assert [r['index'] for r in own]==list(range(module['statementCount']))
        for row in own:
            span=row['sourceBytes'];assert row['sourceSha256']==sha(raw[span['start']:span['end']])
    reference=next(r for r in parts if r['moduleId']==outer and r['placement']=='hoisted_declaration')['ast']
    assert reference['type']=='SourceModuleFunctionReference' and reference['moduleFunctionId']==inner
    assert 'body' not in reference and reference['id']['name']=='inner'
    assert all(r.get('sourceExecuted') is False for r in rows)


def compile_check(tmp_path, files, namespace, expression):
    sources=[]
    for index,(name,data) in enumerate(files.items()):
        if not name.endswith('.cs'):continue
        target=tmp_path/('Generated'+str(index)+'.cs');target.write_bytes(data);sources.append(target)
    harness=tmp_path/'Check.cs';harness.write_text('using '+namespace+';class Check {static void Main(){System.Console.WriteLine(System.Text.Json.JsonSerializer.Serialize((object)('+expression+')));}}');sources.append(harness)
    tools,refs=toolchain();target=tmp_path/'Check.dll';rsp=tmp_path/'compile.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*['-r:"'+r+'"'for r in refs],*['"'+str(p)+'"'for p in sources]]))
    ran=subprocess.run([tools['dotnet'],tools['compiler'],'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert ran.returncode==0,ran.stdout+ran.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
    return json.loads(ran.stdout)


def test_package_initializer_preserves_colliding_bindings_above_ordinary_scan_budget(tmp_path, monkeypatch):
    from grea.recovery.code.js import code_draft_render

    # A package initializer may contain a whole nested library in one source
    # expression. Simulate the ordinary budget boundary without a giant test.
    monkeypatch.setattr(code_draft_render, 'MAX_NODES', 100)
    increments=''.join('count+=1;' for _ in range(40))
    source=('function create(){var result=(function(){var $=1,_=2,e$=3,e_=4,count=0;'
            + increments + 'return [$,_,e$,e_,count];})();return result;}')
    module=module_for(tmp_path,source)
    assert not any(row['code']=='identifier_binding_scan_budget_exceeded' for row in module['diagnostics'])
    generated=('\n'.join('using '+u+';' for u in module['usings'])+
               '\nnamespace Tests.Modules {\n'+module['source']+'\n}').encode()
    files={'Module.cs':generated,'Values.cs':value_source('Tests.Modules','GreaJsValuesTest')}
    actual=compile_check(tmp_path,files,'Tests.Modules','ModuleBody.Invoke(null,System.Array.Empty<object>())')
    expected=json.loads(subprocess.check_output(['node','-e',source+'console.log(JSON.stringify(create()));'],text=True))
    assert actual==expected==[1,2,3,4,40]


def test_selected_parent_child_modules_compile_as_complete_unique_closures(tmp_path,monkeypatch):
    from grea.recovery.code.js import code_drafts
    from grea.recovery.io import sha
    text='''function outer(start){var shared=start;function child(n){shared+=n;return function(){return shared;};}
var a=child(2);var b=child(3);return [a(),b(),shared];}'''
    source=tmp_path/'modules.js';source.write_text(text);raw=source.read_bytes()
    ids=['function@0','function@'+str(raw.index(b'function child'))]
    parsed=list(draft_records(source,module_ids=ids))
    selection=[dict(id=m['id'],sourceBytes=m['sourceBytes'],sourceSha256=m['sourceSha256']) for m in parsed[0]['moduleEnvironments']]
    original=code_drafts.draft_records
    def select(s):
        for row in original(s):
            if row['record']=='header':row=dict(row,draftModuleCandidates=selection)
            yield row
    monkeypatch.setattr(code_drafts,'draft_records',select)
    prepared=code_drafts.prepare(source)
    report=prepared['report'];assert len(report['moduleEnvironments'])==2
    assert all(r['status']=='embedded_in_owner' for r in report['functions'])
    for row in report['functions']:
        assert sum(data.count(('/* source-function:'+row['methodId']+' */').encode()) for path,data in prepared['files'].items() if path.endswith('.cs'))==1
    root='SourceModule_'+sha(b'function@0')[:12]
    actual=compile_check(tmp_path,prepared['files'],report['namespace'],root+'.Invoke(null,new object[]{4})')
    expected=json.loads(subprocess.check_output(['node','-e',text+'console.log(JSON.stringify(outer(4)));'],text=True))
    assert actual==expected==[9,9,9]


def test_module_scope_splits_sequential_exclusions_and_keeps_business_order(tmp_path):
    from grea.recovery.code.js.code_draft_environment import prepare_modules
    from grea.recovery.code.js.code_draft_scope import DraftScope
    from grea.recovery.io import sha
    text='function outer(box){box.value+=1,excluded(),box.value*=3;var a=2,mini=excluded(),b=a+4;return [box.value,b];}'
    source=tmp_path/'module.js';source.write_text(text);raw=source.read_bytes();spans=[]
    for fragment in (b'excluded()',b'mini=excluded()'):
        start=raw.index(fragment,0 if fragment.startswith(b'excluded') else raw.index(b'var a'))
        spans.append(dict(sourceBytes=dict(start=start,end=start+len(fragment)),sha256=sha(fragment),reason='authored excluded activity fixture'))
    manifest=tmp_path/'scope.json';manifest.write_text(json.dumps(dict(schemaVersion=1,sourceSha256=sha(raw),excludedSpans=spans)))
    scope=DraftScope(raw,manifest);header=next(draft_records(source,module_ids=['function@0']))
    _,_,names=_class_records(header);planner=DraftSymbols(header,names,_identifier)
    files,reports=prepare_modules(source,header['moduleEnvironments'],raw=raw,namespace='TestModules',draft_root='Candidates',semantic_runtime='GreaJsValuesTest',planner=planner,scope=scope,chunk_bytes=256)
    files['Values.cs']=value_source('TestModules','GreaJsValuesTest')
    assert len(reports)==1 and len(reports[0]['excluded'])==2 and not reports[0]['blocked']
    assert len(reports[0]['targetPaths'])>=4
    root=reports[0]['targetClass'];expression=root+'.Invoke(null,new object[]{new GreaJsValuesTestObject { ["value"]=2 }})'
    assert compile_check(tmp_path,files,'TestModules',expression)==[9,6]
    assert b'excluded()' not in b'\n'.join(files.values())


def test_package_instance_call_keeps_source_member_names_and_arguments(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare

    source = tmp_path / 'boot.js'
    source.write_text('''define("boot.js",function(require,module){
        var Connector=(function(){
            function Transport(){this.headers=[];}
            Transport.prototype.setRequestHeader=function(key,value){this.headers.push([key,value]);};
            Transport.prototype.send=function(first,second){return [this.headers,first,second];};
            return Transport;
        })();
        var Bootstrap=(function(){
            function Startup(){}
            Startup.prototype.connect=function(){
                var transport=new Connector();
                transport.setRequestHeader("Demo",2);
                return transport.send(7,8);
            };
            return Startup;
        })();
        module.exports=new Bootstrap().connect();
    });require("boot.js");''')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    host = draft['report']['hostProfile']
    factory, = host['rootFactories']
    check = f'''using {host['namespace']};
    public static class SourceInstanceCalls {{
        public static object Run() {{
            {host['targetClass']}.InstallForSource();
            {host['valueAdapter']}.DefineModule("boot.js",{factory['targetClass']}.Create());
            return {host['valueAdapter']}.RequireModule("boot.js",null);
        }}
    }}'''
    assert compile_check(tmp_path, {**draft['files'], 'SourceInstanceCalls.cs': check.encode()},
                         host['namespace'], 'SourceInstanceCalls.Run()') == [[['Demo', 2]], 7, 8]


def test_module_constructor_values_keep_fields_and_complete_owned_inventory(tmp_path,monkeypatch):
    from grea.recovery.code.js import code_drafts
    from grea.recovery.code.js.code_draft_audit import audit
    from grea.recovery.io import sha
    text='''function outer(){var C=(function(){function C(value){this.value=value;}
C.total=3;C.prototype.read=function(){C.total+=this.value;return C.total;};return C;})();
var Alias=C;var a=new Alias(4);return [a.read(),C.total,Alias===C];}'''
    source=tmp_path/'module.js';source.write_text(text);raw=source.read_bytes()
    header=next(draft_records(source,module_ids=['function@0']));method=header['moduleEnvironments'][0]
    original=code_drafts.draft_records
    def select(s):
        for row in original(s):
            if row['record']=='header':row=dict(row,draftModuleCandidates=[method])
            yield row
    monkeypatch.setattr(code_drafts,'draft_records',select)
    result=code_drafts.emit(source,tmp_path/'candidate')
    root=tmp_path/'candidate';manifest=json.loads((root/'manifest.json').read_text())
    assert all(r['owner'] for r in manifest['files'])
    report=json.loads(next(root.glob('Analysis/Code/Drafts/*/csharp-drafts.json')).read_text())
    assert report['classes'][0]['representation']=='source_constructor_value_in_module'
    assert all(r['initializationPlacement']=='module_source_statement' for r in report['fields'])
    files={r['path']:(root/r['path']).read_bytes() for r in manifest['files']}
    module='SourceModule_'+sha(b'function@0')[:12]
    assert compile_check(tmp_path,files,report['namespace'],module+'.Invoke(null,new object[0])')==[7,7,True]
    _,refs=toolchain()
    spec=dict(schemaVersion=1,candidates=[dict(path=str(root),manifestSha256=sha((root/'manifest.json').read_bytes()))],compiler=dict(profile=True,references=[dict(path=p,sha256=sha(__import__('pathlib').Path(p).read_bytes())) for p in refs]))
    request=tmp_path/'audit.json';request.write_text(json.dumps(spec))
    from grea.development.csharp import run_semantic
    response=audit(request,sha(request.read_bytes()),tmp_path/'audit',compile_runner=run_semantic)
    checked=json.loads(__import__('pathlib').Path(response['report']).read_text())
    assert checked['compiler']['sourceEmission']['uniqueAndComplete'],checked['compiler']['sourceEmission']
    assert checked['compiler']['sourceEmission']['factoryDefinitions']==1
    assert checked['compiler']['summary']['totalErrors']==0


def test_a_call_on_a_proven_component_receiver_is_a_marked_member_call(tmp_path):
    from grea.recovery.code.js.code_draft_render import component_calls
    source = 'function create(start){var o={n:start,ping:function(k){return this.n+k;}};return o.ping(2);}'
    at = len(source[:source.index('ping(2)')].encode())
    with component_calls({at: dict(uuid='u1', name='ping')}):
        module = module_for(tmp_path, source)
    # The JavaScript member call, marked with the class the receiver is proven to be; the lowering retargets it.
    assert f'/* source-call:u1.ping@{at} */GreaJsValuesTest.InvokeMember((object)(' in module['source']
    path = tmp_path / 'Module.cs'
    path.write_text('\n'.join('using ' + u + ';' for u in module['usings']) + '\nnamespace Tests.Modules {\n' + module['source'] + '\n}')
    support = tmp_path / 'Values.cs'; support.write_bytes(value_source('Tests.Modules', 'GreaJsValuesTest'))
    harness = tmp_path / 'Check.cs'
    harness.write_text('using Tests.Modules;using Values=Tests.Modules.GreaJsValuesTest;class Check {static void Main(){'
                       'System.Console.WriteLine(System.Text.Json.JsonSerializer.Serialize((object)ModuleBody.Invoke(Values.Undefined,new object[]{5})));}}')
    tools, refs = toolchain(); target = tmp_path / 'Check.dll'; rsp = tmp_path / 'compile.rsp'
    rsp.write_text('\n'.join(['-nologo', '-target:exe', '-out:"' + str(target) + '"', *['-r:"' + r + '"' for r in refs],
                              *['"' + str(p) + '"' for p in [path, support, harness]]]))
    compiled = subprocess.run([tools['dotnet'], tools['compiler'], '@' + str(rsp)], capture_output=True, text=True, timeout=60)
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    (tmp_path / 'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0', framework=dict(name='Microsoft.NETCore.App', version='8.0.0')))))
    ran = subprocess.run([tools['dotnet'], str(target)], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert json.loads(ran.stdout) == 7
