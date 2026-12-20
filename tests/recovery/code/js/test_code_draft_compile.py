"""Real local Roslyn/runtime regressions for draft syntax, not game acceptance."""
import json
import shutil
import subprocess
from pathlib import Path
from dotnet_sdk import require_sdk, run_compiler
from grea.development.csharp import _run_semantic
from grea.recovery.code.js.code_draft_render import render_method
from recovery.code.js.test_code_draft_render import n, ident


def toolchain():
    sdk=require_sdk()
    return sdk.tools,sdk.references


def test_callback_value_dynamic_dispatch_and_fallthrough_execute(tmp_path):
    tools, refs = toolchain()
    arrow = n('ArrowFunctionExpression', params=[ident('x')], body=n('BinaryExpression', operator='+', left=ident('x'), right=n('Literal', value=1)))
    callback = n('FunctionExpression', params=[ident('flag')], body=n('BlockStatement', body=[n('IfStatement', test=ident('flag'), consequent=n('ReturnStatement', argument=n('Literal', value=7)))]))
    methods=[]
    for name, expression in [('Make',arrow),('Optional',callback)]:
        method=render_method(dict(name=name, static=True),n('FunctionExpression',params=[],body=n('BlockStatement',body=[n('ReturnStatement',argument=expression)])),b'')
        methods.append(method['source'])
        assert 'callback_delegate_approximation' in {d['code'] for d in method['diagnostics']}
    switch=n('SwitchStatement', discriminant=ident('x'), cases=[
        n('SwitchCase',test=n('MemberExpression',computed=False,object=ident('Kind'),property=ident('Value')),consequent=[n('ReturnStatement',argument=n('Literal',value=8))])])
    methods.append(render_method(dict(name='SwitchCase',static=True),n('FunctionExpression',params=[ident('x')],body=n('BlockStatement',body=[switch,n('ReturnStatement',argument=n('Literal',value=0))])),b'')['source'])
    qualified_type=n('MemberExpression',computed=False,object=n('MemberExpression',computed=False,object=ident('Domain'),property=ident('Types')),property=ident('Token'))
    methods.append(render_method(dict(name='IsToken',static=True),n('FunctionExpression',params=[ident('value')],body=n('BlockStatement',body=[n('ReturnStatement',argument=n('BinaryExpression',operator='instanceof',left=ident('value'),right=qualified_type))])),b'')['source'])
    source=tmp_path/'Check.cs'
    source.write_text('namespace Domain.Types {public class Token {}} class Kind {public const int Value=1;} class Check {\n'+'\n'.join(methods)+'''
static dynamic Invoke(dynamic callback) {return callback(4);}
static int Main() {
 if (Make()(2)!=3 || Invoke(Make())!=5) return 1;
 if (Optional()(true)!=7 || Optional()(false)!=null) return 2;
 if (SwitchCase(1)!=8 || SwitchCase(2)!=0) return 3;
 if (!IsToken(new Domain.Types.Token()) || IsToken(new object()) || IsToken(null)) return 4;
 return 0;
}}
''')
    target=tmp_path/'Check.dll';rsp=tmp_path/'check.rsp'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*[ '-r:"'+p+'"' for p in refs], '"'+str(source)+'"']))
    result=run_compiler([tools['dotnet'],tools['compiler'],'@'+str(rsp)])
    assert result.returncode==0,result.stdout+result.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    result=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr


def test_compact_audit_counts_all_errors_and_bounds_only_examples(tmp_path):
    tools,refs=toolchain()
    source=tmp_path/'Broken.cs'
    source.write_text('class Broken {void Run(){'+'Missing();'*25+'}}')
    assemblies=[dict(name='Audit',sources=[str(source)],references=refs,defines=[])]
    full,_=_run_semantic(tmp_path,'syntax-audit',assemblies,tools)
    compact,_=_run_semantic(tmp_path,'syntax-audit-summary',assemblies,tools)
    assert len(compact['files'])==1
    issue=next(r for r in compact['semanticDiagnostics'] if r['code']=='CS0103')
    assert issue['count']==25==sum(d['code']=='CS0103' for d in full['semanticDiagnostics'])
    assert len(issue['examples'])==3 and issue['affectedFiles']==1
    assert issue['symbols']==[dict(token='Missing',count=25,affectedFiles=1)]
    assert sum(r['errorCount'] for r in compact['semanticFiles'])==25
    assert compact['semanticFiles'][0]['diagnostics'][0]['count']==25
    assert compact['native']=='not_run'


def test_diagnostic_profile_attributes_real_syntax_markers_and_closes_counts(tmp_path):
    tools,refs=toolchain()
    source=tmp_path/'Broken.cs'
    source.write_text('''using System;
class Host {void Run(){Missing(); /* source-function:method@12 */ ((Action)(()=>{this.absent(); Missing();}))(); dynamic value=Host;
string text="/* source-function:method@999 */";
}}''')
    response,_=_run_semantic(tmp_path,'syntax-audit-profile',[dict(name='Audit',sources=[str(source)],references=refs,defines=[])],tools)
    profile=response['diagnosticProfile'];total=sum(r['count']for r in response['semanticDiagnostics'])
    assert total==4==profile['errorCount']
    assert sum(r['count']for r in profile['frames'])+profile['otherFrameErrors']==total
    assert sum(r['count']for r in profile['shapes'])==total
    assert all(sum(s['count']for s in r['top'])+r['otherErrors']==r['count']for r in profile['symbols'])
    assert sum(r['count']for r in profile['frames']if r['marker']=='method@12')==2
    assert profile['emissionMarkers']==[dict(path='Broken.cs',marker='method@12',copies=1)]
    assert any(r['code']=='CS1061'and r['receiverKind']=='this'for r in profile['shapes'])
    assert any(r['code']=='CS0119'and r['symbolKind']=='NamedType'for r in profile['shapes'])


def test_diagnostic_profile_retains_marker_inventory_in_invalid_constructor_syntax(tmp_path):
    tools,refs=toolchain()
    source=tmp_path/'Broken.cs'
    source.write_text('class Host {dynamic Run(){return new /* source-function:function@42 */ ((System.Func<dynamic>)(()=>{return null;}))();}}')
    response,_=_run_semantic(tmp_path,'syntax-audit-profile',[dict(name='Audit',sources=[str(source)],references=refs,defines=[])],tools)
    profile=response['diagnosticProfile']
    assert profile['emissionMarkers']==[dict(path='Broken.cs',marker='function@42',copies=1)]
    assert profile['errorCount']>0
    assert sum(r['count']for r in profile['frames'])+profile['otherFrameErrors']==profile['errorCount']


def test_proven_receiver_storage_and_function_var_scope_execute(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    tools,refs=toolchain()
    source=tmp_path/'input.js'
    source.write_text('''function decorate(type){return type;}
var Rules=(function(){function C(C){this.value=C;return this.value;}
C.prototype.read=function(){return this.value;};
C.prototype.bump=function(){var self=this;self.value+=1;return self.value;};
C.count=function(){for(var i=0;i<3;i++){}return i;};
C.repeated=function(){var x=1;if(true){var x=2;}var x;return x;};
C.argument=function(x){var x;return x;};
C.replaceArgument=function(x){var x=x+2;return x;};
C.shadow=function(e){var f=function(e){return e+1;};return f(3)+e;};
C.catching=function(e){try{throw "scope-test";}catch(e){var f=e;}return e;};
C.nestedCatch=function(){try{throw "scope-test";}catch(e){try{throw "scope-test";}catch(e){return 7;}}};
C.deferred=function(){var calls=0;if(false){var unused=(calls=calls+1);}return calls;};
C.nested=function(){var value=7;var fn=function(){var local=2;return local;};return fn()+value;};
C.finallyIndex=function(){try{for(var index=0;index<3;index++){}return index;}finally{var seen=index;}};
C.finallyReturns=function(){try{return 1;}finally{return 2;}};
C.finallySwallows=function(stop){try{throw "lost";}finally{if(stop)return 3;}};
C.finallyKeeps=function(stop){var seen=0;try{seen=1;return seen;}finally{seen=5;if(stop)return 4;}};
C.finallyCaught=function(stop){try{throw "x";}catch(e){return 6;}finally{if(stop)return 7;}};
C.finallyLoop=function(){var n=0;for(var i=0;i<3;i++){try{n+=1;if(i==1)throw "x";}finally{if(i==1)continue;n+=10;}}return n;};
C.take=function(n,bad){var r,i=[1,2,3],at=0,s=[],l=true,c=false,d=null;
try{for(;!(l=at>=i.length)&&(s.push(i[at++]),s.length!==n);l=true);}catch(e){c=true;d=e;}
finally{try{if(!l&&(r=bad,bad))return -1;}finally{if(c)throw d;}}return s.length;};
C=decorate(C);return C;})();''')
    result=prepare(source);paths=[]
    for rel,data in result['files'].items():
        if rel.endswith('.cs'):
            path=tmp_path/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);paths.append(path)
    harness=tmp_path/'Check.cs';harness.write_text('using '+result['report']['namespace']+''';
class Check {static int Main(){var r=(Rules)System.Runtime.CompilerServices.RuntimeHelpers.GetUninitializedObject(typeof(Rules));
 if(r.C(5)!=5 || r.Read()!=5 || r.Bump()!=6 || r.Read()!=6)return 1;
 if(Rules.Count()!=3 || Rules.Deferred()!=0 || Rules.Nested()!=9 || Rules.FinallyIndex()!=3)return 2;
 if(Rules.Repeated()!=2 || Rules.Argument(7)!=7 || Rules.ReplaceArgument(7)!=9)return 3;
 if(Rules.Shadow(5)!=9 || Rules.Catching(5)!=5 || Rules.NestedCatch()!=7)return 4;
 // A return or jump in finally replaces what the try did; a finally that completes keeps it.
 if(Rules.FinallyReturns()!=2 || Rules.FinallySwallows(true)!=3 || Rules.FinallyLoop()!=23)return 5;
 if(Rules.FinallyKeeps(false)!=1 || Rules.FinallyKeeps(true)!=4 || Rules.FinallyCaught(false)!=6 || Rules.FinallyCaught(true)!=7)return 6;
 try{Rules.FinallySwallows(false);return 7;}catch(System.Exception){}
 if(Rules.Take(2,false)!=2 || Rules.Take(2,true)!=-1 || Rules.Take(9,true)!=3)return 8;
 return 0;}}
''');paths.append(harness)
    rsp=tmp_path/'check.rsp';target=tmp_path/'Check.dll'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*['-r:"'+p+'"'for p in refs],*['"'+str(p)+'"'for p in paths]]))
    compiled=run_compiler([tools['dotnet'],tools['compiler'],'@'+str(rsp)])
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr


def test_accessors_run_source_bodies_and_preserve_static_receiver_syntax(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    tools,refs=toolchain()
    source=tmp_path/'input.js'
    source.write_text('''var Rules=(function(){function C(x){this.raw=x;return this.raw;}
Object.defineProperty(C.prototype,"amount",{get:function get(){return this.raw*2;},set:function set(x){this.raw=x/2;return x;},enumerable:!1});
Object.defineProperty(C,"count",{get:function get(){this.backing=3;return this.backing;}});
C.prototype.read=function(){return this.amount;};
C.prototype.write=function(x){this.amount=x;return this.raw;};
C.readStatic=function(){return C.count;};return C;})();''')
    result=prepare(source);paths=[]
    for rel,data in result['files'].items():
        if rel.endswith('.cs'):
            path=tmp_path/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);paths.append(path)
    harness=tmp_path/'Check.cs';harness.write_text('using '+result['report']['namespace']+''';
class Check {static int Main(){var r=(Rules)System.Runtime.CompilerServices.RuntimeHelpers.GetUninitializedObject(typeof(Rules));
 if(r.C(5)!=5 || r.Read()!=10 || r.Write(24)!=12 || r.Read()!=24)return 1;
 if(Rules.ReadStatic()!=3 || Rules.Backing!=3)return 2;
 return 0;}}
''');paths.append(harness)
    rsp=tmp_path/'check.rsp';target=tmp_path/'Check.dll'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*['-r:"'+p+'"'for p in refs],*['"'+str(p)+'"'for p in paths]]))
    compiled=run_compiler([tools['dotnet'],tools['compiler'],'@'+str(rsp)])
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr


def test_full_draft_audit_exposes_compiler_top_ten_separately(tmp_path):
    from grea.recovery.code.js.code_drafts import emit
    from grea.recovery.code.js.code_draft_audit import audit
    from grea.recovery.io import sha
    _,refs=toolchain()
    source=tmp_path/'input.js';source.write_text('function run(){missing();missing();return absent;}')
    root=tmp_path/'candidate';emit(source,root)
    request=tmp_path/'request.json';request.write_text(json.dumps(dict(schemaVersion=1,
        candidates=[dict(path=str(root),manifestSha256=sha((root/'manifest.json').read_bytes()))],
        compiler=dict(references=[dict(path=p,sha256=sha(Path(p).read_bytes())) for p in refs]))))
    from grea.development.csharp import run_semantic
    audit(request,sha(request.read_bytes()),tmp_path/'audit',compile_runner=run_semantic)
    report=json.loads((tmp_path/'audit/draft-audit.json').read_text())
    compiler=report['compiler'];ranked=compiler['topTen']
    # Undeclared source identifiers are run-time lookups on the source global
    # object, so they no longer surface as unresolved CLR names.
    assert ranked==[] and compiler['summary']['totalErrors']==0
    assert compiler['summary']['totalErrors']==sum(r['count'] for r in compiler['response']['semanticDiagnostics'])
    assert ranked==sorted(compiler['response']['semanticDiagnostics'],key=lambda r:(-r['count'],-r['affectedFiles'],r['code']))[:10]
    assert report['validation']['nativeAdoptedMethods']==0


def test_direct_call_receiver_and_cross_host_pure_function_execute(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    tools,refs=toolchain()
    source=tmp_path/'input.js'
    source.write_text('''function add(a,b){return a+b;}
function twice(x){return add(x,x);}
function optional(x,extra,scale){void 0===extra&&(extra=3),void 0===scale&&(scale=2);return (x+extra)*scale;}
function optionalText(flag,text){void 0===flag&&(flag=!0),void 0===text&&(text="ok");return flag?text:"off";}
function even(x){return x===0?true:odd(x-1);}
function odd(x){return x===0?false:even(x-1);}
var Rules=(function(){function C(){}
C.prototype.run=function(x){return (function(value){this.amount=twice(value)+1;return this.amount;}).call(this,x);};
C.prototype.read=function(){return this.amount;};
C.defaults=function(){return optional(4)+optional(4,5)+optional(4,5,3);};
C.textDefaults=function(){return optionalText()+optionalText(false)+optionalText(true,"yes");};
C.recursion=function(){return even(4)&&odd(3);};return C;})();''')
    result=prepare(source);paths=[]
    for rel,data in result['files'].items():
        if rel.endswith('.cs'):
            path=tmp_path/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);paths.append(path)
    harness=tmp_path/'Check.cs';harness.write_text('using '+result['report']['namespace']+''';
class Check {static int Main(){var r=new Rules();
 if(r.Run(3)!=7 || r.Read()!=7 || r.Run(5)!=11 || r.Read()!=11)return 1;
 if(Rules.Defaults()!=59 || Rules.TextDefaults()!="okoffyes" || !Rules.Recursion())return 2;
 return 0;}}
''');paths.append(harness)
    rsp=tmp_path/'check.rsp';target=tmp_path/'Check.dll'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*['-r:"'+p+'"'for p in refs],*['"'+str(p)+'"'for p in paths]]))
    compiled=run_compiler([tools['dotnet'],tools['compiler'],'@'+str(rsp)])
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr


def test_source_normal_completion_preserves_effects_returns_and_exceptions(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    tools, refs = toolchain()
    source = tmp_path/'input.js'
    source.write_text('''function effect(box,flag){box.value+=1;if(flag)return 7;box.value+=2;}
function finalizing(box,flag){try{box.value+=1;if(flag)return 7;}finally{box.value+=10;}}
function conditionalThrow(box,flag){box.value+=1;if(flag)throw "failure";box.value+=2;}
function always(flag){if(flag)return 1;else return 2;}
function nested(box){var f=function(){return 9;};box.value=f();}''')
    result = prepare(source)
    paths=[]
    for rel,data in result['files'].items():
        if rel.endswith('.cs'):
            path=tmp_path/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);paths.append(path)
    # Derive emitted names from the generated source, without hardcoded hashes.
    import re
    classes={}
    for path in paths:
        text=path.read_text();owner_match=re.search(r'public partial class (\w+)',text)
        if owner_match is None: continue  # Shared expression adapters are not source hosts.
        owner=owner_match[1]
        for name in ('Effect','Finalizing','ConditionalThrow','Always','Nested'):
            if ' '+name+'(' in text:classes[name]=owner+'.'+name
    assert len(classes)==5
    harness='''using System; using System.Dynamic; using SOURCE_NS;
class Check { static int Main(){dynamic box=new ExpandoObject(); box.value=0;
 if(!HELPER.IsUndefined((object)Effect(box,false)) || box.value!=3)return 1;
 box.value=0;if(Effect(box,true)!=7 || box.value!=1)return 2;
 box.value=0;if(!HELPER.IsUndefined((object)Finalizing(box,false)) || box.value!=11)return 3;
 box.value=0;if(Finalizing(box,true)!=7 || box.value!=11)return 4;
 box.value=0;bool threw=false;try{ConditionalThrow(box,true);}catch(Exception){threw=true;}
 if(!threw || box.value!=1)return 5;
 box.value=0;if(!HELPER.IsUndefined((object)ConditionalThrow(box,false)) || box.value!=3)return 6;
 if(Always(true)!=1 || Always(false)!=2)return 7;
 box.value=0;if(!HELPER.IsUndefined((object)Nested(box)) || box.value!=9)return 8;
 return 0; }}'''.replace('SOURCE_NS',result['report']['namespace']).replace(
        'HELPER', result['report']['expressionAdapters'][0]['path'].rsplit('/',1)[-1][:-3])
    for name,target in classes.items():harness=harness.replace(name+'(',target+'(')
    path=tmp_path/'Check.cs';path.write_text(harness);paths.append(path)
    rsp=tmp_path/'check.rsp';target=tmp_path/'Check.dll'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*['-r:"'+p+'"'for p in refs],*['"'+str(p)+'"'for p in paths]]))
    compiled=run_compiler([tools['dotnet'],tools['compiler'],'@'+str(rsp)])
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
    # Execute only this synthetic fixture, never the recovered game source.
    node=shutil.which('node');assert node
    js=source.read_text()+'''
const b={value:0};if(effect(b,false)!==undefined||b.value!==3)throw Error('effect');
b.value=0;if(effect(b,true)!==7||b.value!==1)throw Error('return');
b.value=0;if(finalizing(b,false)!==undefined||b.value!==11)throw Error('finally');
b.value=0;if(finalizing(b,true)!==7||b.value!==11)throw Error('finally return');
b.value=0;let threw=false;try{conditionalThrow(b,true);}catch(e){threw=true;}
if(!threw||b.value!==1)throw Error('exception');
b.value=0;if(conditionalThrow(b,false)!==undefined||b.value!==3)throw Error('normal');
if(always(true)!==1||always(false)!==2)throw Error('branches');
b.value=0;if(nested(b)!==undefined||b.value!==9)throw Error('nested');'''
    checked=subprocess.run([node,'-e',js],capture_output=True,text=True,timeout=30)
    assert checked.returncode==0,checked.stderr


def test_profile_reports_marker_collisions_and_unattached_trivia(tmp_path):
    tools,refs=toolchain()
    source=tmp_path/'Markers.cs'
    source.write_text('''using System;class Markers {void Run(){
/* source-function:function@1 */ /* source-function:function@2 */ ((Action)(()=>{}))();
/* source-function:function@3 */ }}''')
    response,_=_run_semantic(tmp_path,'syntax-audit-profile',[dict(name='Markers',sources=[str(source)],references=refs,defines=[])],tools)
    profile=response['diagnosticProfile']
    assert profile['unboundMarkerOccurrences']==2
    assert {r['reason'] for r in profile['unboundMarkers']}=={'multiple_markers_same_span','no_following_expression_or_method'}
    collision=next(r for r in profile['unboundMarkers'] if r['reason']=='multiple_markers_same_span')
    assert {collision['marker'],collision['existingMarker']}=={'function@1','function@2'}
