"""The source local storage on the framework's key-value store, with the earlier single-file store moved in once."""
import json
from pathlib import Path

from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check

ROOT = Path(__file__).resolve().parents[2]
FRAMEWORK = ROOT / 'tools/unity/framework/packages'
SOURCES = [FRAMEWORK / 'com.grea.framework/Runtime/Foundation/Contracts/DiagnosticBuffer.cs',
           FRAMEWORK / 'com.grea.framework/Runtime/Foundation/FileSaveStore.cs',
           FRAMEWORK / 'com.grea.framework/Runtime/Game/Contracts/KeyValueStore.cs']
DEBUG = 'namespace UnityEngine { public static class Debug { public static void Log(object m) {} public static void LogWarning(object m) {} } }'


def test_local_storage_moves_the_earlier_store_in_once_and_keeps_values_and_types(tmp_path):
    source = tmp_path / 'storage.js'
    source.write_text('''define("pkg/storage.js",function(require,module,exports){
        var lone="a"+String.fromCharCode(0xd800)+"b";
        exports.write=function(){localStorage.setItem("flag",false); localStorage.setItem("nested",{score:7});
            localStorage.setItem("lone",lone); localStorage.setItem("count",3);};
        exports.read=function(){var s=localStorage; return [s.length,s.key(0),s.key(3),s.getItem("flag"),
            s.getItem("nested").score,s.getItem("lone")===lone,s.getItem("count"),s.getItem("missing")];};
        exports.more=function(){localStorage.setItem("count",4); localStorage.removeItem("flag");};
    });''')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    report = draft['report']
    host = report['hostProfile']
    factory = host['rootFactories'][0]['targetClass']
    runtime = host['targetClass'].removesuffix('Cocos24Registration')
    directory = tmp_path / 'save'
    path = json.dumps(str(directory))
    adapter = (ROOT / 'src/grea/recovery/targets/CreatorLocalStorage.cs').read_text()
    adapter = adapter.replace('@@NAMESPACE@@', report['namespace']).replace('@@PROFILE@@', host['targetClass'])
    acceptance = f'''using {report['namespace']};
    public class Moved {{public static object Run() {{
        var p={host['targetClass']}.InstallForSource();
        {runtime}.DefineModule("pkg/storage.js",{factory}.Create());
        object m={runtime}.RequireModule("pkg/storage.js",null);
        // A player's save from the earlier single-file store.
        p.OpenMiniGameStorage({path}, "");
        {runtime}.InvokeMember(m,"write",new object[0]);
        object before={runtime}.InvokeMember(m,"read",new object[0]);
        // The exported project now opens the framework store: the earlier rows move in.
        var store=Grea.CreatorLocalStorage.Open({path});
        p.OpenMiniGameStorage(store, "");
        object moved={runtime}.InvokeMember(m,"read",new object[0]);
        {runtime}.InvokeMember(m,"more",new object[0]);
        // Another process's store on the same save sees the change; reopening does not import again.
        var other=Grea.CreatorLocalStorage.Open({path});
        object seen=new object[]{{other.GetItem("count"), other.GetItem("flag")==null, other.Keys.Count}};
        p.OpenMiniGameStorage(Grea.CreatorLocalStorage.Open({path}), "");
        object reopened={runtime}.InvokeMember(m,"read",new object[0]);
        return new object[]{{before,moved,seen,reopened}};
    }} }}'''
    files = {**draft['files'], 'Moved.cs': acceptance.encode(), 'CreatorLocalStorage.cs': adapter.encode(),
             'Debug.cs': DEBUG.encode(), **{p.name: p.read_bytes() for p in SOURCES}}
    before, moved, seen, reopened = compile_check(tmp_path, files, report['namespace'], 'Moved.Run()')
    assert before == [4, 'flag', 'count', False, 7, True, 3, '']
    assert moved == before, 'every entry, its order and its type move over'
    assert seen == ['4', True, 3]
    # key(3) is past the end now: undefined, which the harness serializes as an empty object.
    assert reopened == [3, 'nested', {}, '', 7, True, 4, '']
    # The earlier file is renamed, never deleted; the new save is the framework's checksummed envelope.
    assert not (directory / 'mini-game-storage.bin').exists() and (directory / 'mini-game-storage.bin.migrated').exists()
    saved = (directory / 'local-storage/save.v1').read_text(encoding='utf-8')
    assert saved.startswith('grea-save:1\n') and '\\ud800' in saved


def test_an_earlier_store_beside_a_non_empty_save_is_left_alone(tmp_path):
    source = tmp_path / 'storage.js'
    source.write_text('define("pkg/s.js",function(require,module,exports){exports.x=1;});')
    draft = prepare(source, host_profile='cocos-2.4-registration')
    report = draft['report']
    host = report['hostProfile']
    path = json.dumps(str(tmp_path / 'save'))
    adapter = (ROOT / 'src/grea/recovery/targets/CreatorLocalStorage.cs').read_text()
    adapter = adapter.replace('@@NAMESPACE@@', report['namespace']).replace('@@PROFILE@@', host['targetClass'])
    acceptance = f'''using {report['namespace']};
    public class Kept {{public static object Run() {{
        var current=Grea.CreatorLocalStorage.Open({path});
        current.SetItem("k","\\"new\\"");
        // An earlier build wrote its own store again after the move.
        var p={host['targetClass']}.InstallForSource();
        p.OpenMiniGameStorage({path}, "");
        p.OpenMiniGameStorage(Grea.CreatorLocalStorage.Open({path}), "");
        var earlier={host['targetClass']}.ReadMiniGameStorage({path});
        return new object[]{{Grea.CreatorLocalStorage.Open({path}).GetItem("k"), earlier!=null}};
    }} }}'''
    files = {**draft['files'], 'Kept.cs': acceptance.encode(), 'CreatorLocalStorage.cs': adapter.encode(),
             'Debug.cs': DEBUG.encode(), **{p.name: p.read_bytes() for p in SOURCES}}
    # Opening the earlier store creates no rows, so there is no file to move; the current save is untouched.
    assert compile_check(tmp_path, files, report['namespace'], 'Kept.Run()') == ['"new"', False]
