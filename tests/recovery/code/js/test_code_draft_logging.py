"""Logging calls resolve on the source global object; the host decides where output goes."""
import json
import re
import subprocess
from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_compile import toolchain


SOURCE = '''function logs(tick){var value=console.log(tick(1),tick(2),tick(3));cc.warn();cc.error("x");console.info("i");console.debug("d");return value;}
function nested(){return cc.log(console.log("inner"),"outer");}
function single(value){return console.log(value);}
function shadow(console){return console.log("kept");}
function make(){console.info("created");return new Object();}
function unknown(){return console.table("kept");}'''


def test_logging_calls_are_global_lookups_and_never_name_the_engine(tmp_path):
    source=tmp_path/'input.js';source.write_text(SOURCE)
    result=prepare(source)
    text='\n'.join(v.decode()for k,v in result['files'].items()if k.endswith('.cs') and '/Support/' not in k)
    assert 'UnityEngine' not in text
    assert '(console).log("kept")' in text
    assert '.Global.console).table("kept")' in text and '.Global.cc).warn()' in text
    host=result['report']['hostSurface']
    assert [row['name'] for row in host['hostGlobals']] == ['cc']
    assert {m['path'] for m in host['hostGlobals'][0]['topMembers']} == {'cc.warn', 'cc.error', 'cc.log'}


def test_log_arguments_evaluate_once_in_order_and_reach_the_host_sink(tmp_path):
    tools,refs=toolchain()
    source=tmp_path/'input.js';source.write_text(SOURCE)
    result=prepare(source);paths=[];classes={}
    for rel,data in result['files'].items():
        if not rel.endswith('.cs'):continue
        path=tmp_path/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);paths.append(path)
        text=data.decode();owner_match=re.search(r'public partial class (\w+)',text)
        if owner_match is None:continue  # Shared adapters are not recovered source hosts.
        owner=owner_match[1]
        for name in ('Logs','Nested','Single','Shadow','Make','Unknown'):
            if ' '+name+'(' in text:classes[name]=owner+'.'+name
    harness='''using System; using System.Collections.Generic; using SOURCE_NS;
public class LocalConsole {public dynamic log(dynamic value){return value;}}
class Check {static int Main(){
 var events=new List<(string,string)>();
 HELPER.LogSink=(level,text)=>events.Add((level,text));
 // The engine namespace is the host's: bind its log calls to the same sink, as a host profile would.
 var cc=new HELPERObject();
 foreach(var level in new[]{"log","warn","error"}){var sink=level;cc.Add(level,HELPER.HostFunction(0,(r,a)=>{HELPER.Report(sink,a);return HELPER.Undefined;}));}
 HELPER.DefineGlobal("cc",cc);
 var trace=new List<int>();Func<dynamic,dynamic> tick=x=>{if(events.Count!=0)throw new Exception("early log");trace.Add((int)x);return x;};
 if(!HELPER.IsUndefined((object)Logs(tick)) || string.Join(",",trace)!="1,2,3")return 1;
 if(events.Count!=5||events[0]!=("log","1 2 3")||events[1]!=("warn","")||events[2]!=("error","x")||events[3]!=("info","i")||events[4]!=("debug","d"))return 2;
 events.Clear();if(!HELPER.IsUndefined((object)Nested())||events.Count!=2||events[0]!=("log","inner")||events[1]!=("log","undefined outer"))return 3;
 events.Clear();if(!HELPER.IsUndefined((object)Single("token"))||events.Count!=1||events[0]!=("log","token"))return 4;
 if(Shadow(new LocalConsole())!="kept"||events.Count!=1)return 5;
 object made=Make();if(!HELPER.InstanceOf(made,(object)HELPER.ObjectConstructor)||events.Count!=2||events[1]!=("info","created"))return 6;
 if(!HELPER.IsUndefined((object)Unknown()))return 7;
 return 0;}}
'''.replace('SOURCE_NS',result['report']['namespace']).replace(
        'HELPER', result['report']['expressionAdapters'][0]['path'].rsplit('/',1)[-1][:-3])
    for name,target in classes.items():harness=harness.replace(name+'(',target+'(')
    path=tmp_path/'Check.cs';path.write_text(harness);paths.append(path)
    rsp=tmp_path/'check.rsp';target=tmp_path/'Check.dll'
    rsp.write_text('\n'.join(['-nologo','-target:exe','-out:"'+str(target)+'"',*['-r:"'+p+'"'for p in refs],*['"'+str(p)+'"'for p in paths]]))
    compiled=subprocess.run([tools['dotnet'],tools['compiler'],'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Check.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm='net8.0',framework=dict(name='Microsoft.NETCore.App',version='8.0.0')))))
    ran=subprocess.run([tools['dotnet'],str(target)],capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
