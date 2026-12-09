"""Logging adapter unit tests; the fake sink is not Unity acceptance."""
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


def test_global_logging_adapter_does_not_replace_shadowed_or_unknown_api(tmp_path):
    source=tmp_path/'input.js';source.write_text(SOURCE)
    result=prepare(source)
    text='\n'.join(v.decode()for k,v in result['files'].items()if k.endswith('.cs'))
    assert '(console).log("kept")' in text
    # An unshadowed, unmapped console member resolves on the source global object.
    assert '.Global.console).table("kept")' in text
    assert 'global::UnityEngine.Debug.LogWarning' in text
    assert 'global::UnityEngine.Debug.LogError' in text
    assert 'new object[] { tick(1), tick(2), tick(3) }' in text
    assert 'platform_log_arguments_approximation' in str(result['report']) or any(
        b'platform_log_arguments_approximation' in v for k,v in result['files'].items()if k.endswith('.json'))


def test_log_arguments_evaluate_once_in_order_and_keep_value_context(tmp_path):
    tools,refs=toolchain()
    source=tmp_path/'input.js';source.write_text(SOURCE[:SOURCE.index('function unknown')])
    result=prepare(source);paths=[];classes={}
    for rel,data in result['files'].items():
        if not rel.endswith('.cs'):continue
        path=tmp_path/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);paths.append(path)
        text=data.decode();owner_match=re.search(r'public partial class (\w+)',text)
        if owner_match is None:continue  # Shared adapters are not recovered source hosts.
        owner=owner_match[1]
        for name in ('Logs','Nested','Single','Shadow','Make'):
            if ' '+name+'(' in text:classes[name]=owner+'.'+name
    harness='''using System; using System.Collections.Generic; using SOURCE_NS;
namespace UnityEngine {public class Object {} public static class Debug {
 public static List<(string,object)> Events=new List<(string,object)>();
 public static void Log(object value){Events.Add(("log",value));}
 public static void LogWarning(object value){Events.Add(("warn",value));}
 public static void LogError(object value){Events.Add(("error",value));}
}}
public class LocalConsole {public dynamic log(dynamic value){return value;}}
class Check {static int Main(){
 var trace=new List<int>();Func<dynamic,dynamic> tick=x=>{if(UnityEngine.Debug.Events.Count!=0)throw new Exception("early log");trace.Add((int)x);return x;};
 if(!HELPER.IsUndefined((object)Logs(tick)) || string.Join(",",trace)!="1,2,3")return 1;
 var e=UnityEngine.Debug.Events;
 if(e.Count!=5||e[0].Item1!="log"||!Equals(e[0].Item2,"1 2 3")||e[1].Item1!="warn"||!Equals(e[1].Item2,""))return 2;
 if(e[2].Item1!="error"||!Equals(e[2].Item2,"x")||!Equals(e[3].Item2,"i")||!Equals(e[4].Item2,"d"))return 3;
 e.Clear();if(!HELPER.IsUndefined((object)Nested())||e.Count!=2||!Equals(e[0].Item2,"inner")||!Equals(e[1].Item2,"undefined outer"))return 4;
 e.Clear();var token=new object();if(!HELPER.IsUndefined((object)Single(token))||e.Count!=1||!object.ReferenceEquals(e[0].Item2,token))return 5;
 if(Shadow(new LocalConsole())!="kept"||e.Count!=1)return 6;
 object made=Make();if(!HELPER.InstanceOf(made,(object)HELPER.ObjectConstructor)||e.Count!=2||!Equals(e[1].Item2,"created"))return 7;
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
