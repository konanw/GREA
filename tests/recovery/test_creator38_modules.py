import json
import re
import subprocess
from pathlib import Path

import pytest

from grea.recovery.io import sha
from grea.recovery.pipeline import creator38_modules, creator38_package, creator_package_surface
from grea.recovery.pipeline.package import convert_package
from recovery.code.js.test_code_draft_environment import compile_check
from .test_cocos38 import fixture38


def test_creator38_frame_rate_members_are_bound_by_the_native_host():
    assert {'cc.game.frameRate','cc.game.frameTime','cc.game.setFrameRate','cc.game.getFrameRate'} <= creator38_package.HOST_PATHS
    assert 'cc.Size.prototype.clone' in creator38_package.HOST_PATHS
    assert {'cc.isDisplayStats','cc.setDisplayStats'} <= creator38_package.HOST_PATHS


def assert_runtime_assembly_stands_alone(project):
    """The source runtime is an assembly of its own: the component layer refers to it, never the other way round."""
    scripts = project/'Assets/Game/Scripts'
    code = {path: re.sub(r'//[^\n]*|"(?:\\.|[^"\\\n])*"', '', path.read_text()) for path in scripts.rglob('*.cs')}
    runtime = {path for path in code if (scripts/'SourcePackage') in path.parents}
    types = lambda paths: {name for path in paths for name in re.findall(r'(?m)^ {0,4}\S[^\n]*\b(?:class|struct|interface|enum) (\w+)', code[path])}
    outside = {name for name in types(set(code) - runtime) - types(runtime) if re.match('Creator|Source|Native|Recovered', name)}
    assert 'CreatorCamera24' in outside and runtime
    used = {(path.name, name) for path in runtime for name in set(re.findall(r'\b[A-Z]\w+\b', code[path])) & outside}
    assert not used


def test_creator38_package_uses_its_engine_and_genuine_declared_entry(tmp_path,monkeypatch):
    source = tmp_path/'source'
    config = fixture38(source)
    engine = source/'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){ return {execute:function(){'
        'e("Vec3",class Vec3 { static dot(a,b){return a.x*b.x+a.y*b.y+a.z*b.z;} static fromArray(out,a){out.x=a[0];out.y=a[1];out.z=a[2];return out;} });}};});')
    (source/'entry.js').write_text('System.register(["cc"],function(e){var Vec; return {setters:[function(c){Vec=c.Vec3;}],'
        'execute:function(){e("dot",Vec.dot(Vec.fromArray(new Vec(),[1,2,3]),new Vec(7,11,13)));}};});')
    (source/'boot.js').write_text('System.import("./entry.js");')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out')
    project=tmp_path/'out/UnityProject'
    startup=report['sourceStartup']
    assert startup['entries']==['entry.js'] and startup['status']=='installed'
    assert (project/startup['bootstrapScene']).exists()
    assert json.loads((project/'Packages/manifest.json').read_bytes())['dependencies']['com.unity.modules.imageconversion']=='1.0.0'
    loading = startup['assetLoading']
    entries = json.loads((project/loading['index']).read_bytes())['entries']
    prefab = next(e for e in entries if e['kind'] == 'cc.Prefab')
    graph = json.loads((project/prefab['graph']).read_bytes())
    assert graph['nodes'][0]['position'] == [17, 23, 4]
    texture = next(e for e in entries if e['kind'] == 'cc.Texture2D')
    image = next(e for e in entries if e['kind'] == 'cc.ImageAsset')
    assert texture['path'] == image['path'] and texture['uuid'] != image['uuid']
    bundle_cache = json.loads((project/startup['bundleCache']['path']).read_bytes())
    assert bundle_cache['configs']['main']['sha256'] == sha(config.read_bytes())
    assert bundle_cache['scriptsPending'] == ['main'] and bundle_cache['preloaded'] == []
    hierarchy=project/'Assets/Game/Scripts/SourcePackage/Unity'
    assert all((hierarchy/f).is_file() for f in ('SourceEngineNodes.cs','CreatorNodeHierarchy.cs','Creator38NodeHierarchy.cs',
                                                'CreatorHttpRequests.cs'))
    assert_runtime_assembly_stands_alone(project)
    startup_source=(hierarchy/'Creator38Startup.cs').read_text()
    assert startup_source.index('CreatorHttpRequests.Open(') < startup_source.index('Run("entry.js")')
    assert 'CreatorHttpRequests.Advance();' in startup_source
    assert not (hierarchy/'Creator24NodeHierarchy.cs').exists()
    records=json.loads((project/startup['evidence']).read_bytes())
    assert records['providers'][0]['provider']=='source-package'
    method=records['methods']['cc.Vec3.fromArray']
    span=method['valueEvidence']
    assert sha(engine.read_bytes()[span['start']:span['end']])==span['sha256']
    assert records['modules'][0]['resolved']==['cc']
    members=json.loads((project/creator_package_surface.INDEX).read_bytes())['members']
    assert any(m['path']=='cc.Vec3.fromArray' and m['conversion']=='source_definition' for m in members)
    dot = next(m for m in members if m['path']=='cc.Vec3.dot')
    assert dot['conversion'] == 'unity_binding' and dot['bindingAssessment']['csharpCallable'] == 'not_run'
    assert 'Creator38Entry.unity' in (project/'ProjectSettings/EditorBuildSettings.asset').read_text()


def test_creator38_import_aliases_and_relative_virtual_dependencies():
    usage=creator_package_surface.analyze('cocos-member-scan.cjs',b'import { director as d, view } from "cc";d.getScene();view.setDesignResolutionSize(1,2,0);function local(d){d.ignore();}')
    assert {'cc.director.getScene','cc.view.setDesignResolutionSize'}<=usage['members'].keys()
    assert 'cc.director.ignore' not in usage['members']
    assert creator38_modules.resolve('../a.js','chunks:///_virtual/lib/b.js',{})=='chunks:///_virtual/a.js'
    assert creator38_modules.resolve_commonjs('../../helper','a/index.js')=='helper.js'
    assert creator38_modules.resolve_commonjs('pkg/helper','a/index.js')=='pkg/helper.js'


def test_creator38_wrapped_registration_preserves_byte_spans_and_closure():
    raw = '''/* 中文 */
define("scripts/boot.js",function(require,module,exports){
  var h=require("../helper"), a, b;
  System.register([],function(out){return {execute:function(){
    System.register("chunks:///_virtual/a",[],function(out){return {execute:function(){out("value",h.value);}}}),
    System.register("chunks:///_virtual/b",[],function(out){return {execute:function(){out("value",h.value);}}});
  }}});
  a="virtual:///prerequisite-imports/example",b="chunks:///_virtual/a",
  System.register(a,[b],function(out){return {setters:[function(m){out("value",m.value)}],execute:function(){}}});
  System.import("deferred");
});
'''.encode()
    report = creator_package_surface.analyze('creator38-system-modules.cjs', raw)
    modules = {m['id']:m for m in report['modules']}
    assert modules[None]['registrationOnly']
    for name in ('chunks:///_virtual/a','chunks:///_virtual/b'):
        module = modules[name]
        assert module['container'] == 'scripts/boot.js'
        assert [(c['name'],c['request']) for c in module['captures']] == [('h','../helper')]
        for span in (module['factory'], module['registration'],module['captures'][0]['evidence']):
            assert sha(raw[span['start']:span['end']]) == span['sha256']
    alias = modules['virtual:///prerequisite-imports/example']
    assert alias['dependencies'] == ['chunks:///_virtual/a'] and alias['aliasEvidence']
    assert {b['name']:b['value'] for b in alias['aliasBindings']} == {
        'a':'virtual:///prerequisite-imports/example','b':'chunks:///_virtual/a'}
    for binding in alias['aliasBindings']:
        span=binding['evidence']
        assert sha(raw[span['start']:span['end']]) == span['sha256']
    assert report['imports'][0]['kind'] == 'container-import'


def test_creator38_does_not_assume_mutable_or_shadowed_wrapper_state():
    raw=b'''define("a.js",function(require,module,exports){var helper=require("helper");helper=other;
System.register("a",[],function(out){return {execute:function(){out("x",helper);}}});});
define("b.js",function(require,module,exports){var System=other;
System.register("b",[],function(out){return {execute:function(){}};});});'''
    doc=creator_package_surface.analyze('creator38-system-modules.cjs',raw)
    module,=doc['modules']
    assert module['id']=='a' and module['unsupportedCaptures']==['helper']


def test_creator38_wrapped_modules_compile_original_commonjs_capture(tmp_path,monkeypatch):
    source=tmp_path/'source'
    fixture38(source)
    engine=source/'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'wrapped.js').write_text('''
define("helper.js",function(require,module,exports){module.exports={value:7};});
define("scripts/boot.js",function(require,module,exports){
  var h=require("../helper");
  System.register("mutate",[],function(out){return {execute:function(){h={value:9};}}});
  System.register("entry",["mutate"],function(out){return {setters:[function(){}],execute:function(){out("value",h.value);}}});
});
System.import("entry");
''')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out')
    startup=report['sourceStartup']
    assert startup['entries']==['entry']
    assert startup['compiledModules']==2 and startup['compiledContainers']==2
    project=tmp_path/'out/UnityProject'
    records=json.loads((project/startup['evidence']).read_bytes())
    assert all(module['captures'][0]['request']=='../helper' for module in records['modules'])
    assert records['containers'][0]['id']=='helper.js'
    assert {row['id']:row['compilation'] for row in records['containers']} == {'helper.js':'compiled','scripts/boot.js':'compiled'}
    assert not [p for p in records['pending'] if p.get('module')=='entry' or p.get('container')=='helper.js']


def test_creator38_settings_scripts_are_compiled_without_assuming_execution(tmp_path,monkeypatch):
    source=tmp_path/'source'
    fixture38(source)
    settings=source/'settings.test.json'
    settings.write_text(json.dumps(dict(CocosEngine='3.8.7',jsList=['first.js','second.js','missing.js'])))
    engine=source/'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'scripts.js').write_text('''
define("first.js",function(require,module,exports){globalThis.order="1";});
define("helper.js",function(require,module,exports){module.exports="2";});
define("second.js",function(require,module,exports){globalThis.order+=require("./helper");});
System.register("entry",[],function(out){return {execute:function(){}};});
System.import("entry");
''')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out')
    startup=report['sourceStartup']
    assert startup['startupScripts']=={'total':3,'compiled':2}
    records=json.loads((tmp_path/'out/UnityProject'/startup['evidence']).read_bytes())
    assert [(s.get('id'),s['status']) for s in records['startupScripts']]==[
        ('first.js','compiled'),('second.js','compiled'),(None,'pending')]
    assert any(p.get('script')=='missing.js' for p in records['pending'])


def test_creator38_commonjs_only_compiles_without_scheduling_an_entry(tmp_path,monkeypatch):
    source=tmp_path/'source';fixture38(source)
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'commonjs.js').write_text('define("feature.js",function(require,module,exports){module.exports=7;});')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out')
    startup=report['sourceStartup'];project=tmp_path/'out/UnityProject'
    assert startup['modules']==0 and startup['compiledContainers']==1 and startup['entries']==[]
    assert startup['status']=='modules_installed_entry_pending' and startup['assembly']=='GreaRecovery.SourcePackage'
    record,=json.loads((project/startup['evidence']).read_bytes())['containers']
    assert record['id']=='feature.js' and record['compilation']=='compiled' and record['dependencyValidation']=='not_run'


@pytest.fixture
def commonjs_source(tmp_path, monkeypatch):
    source = tmp_path/'source'
    fixture38(source)
    engine = source/'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE', str(tmp_path/'missing'))
    return source


def test_creator38_commonjs_entry_runs_the_generated_factory(tmp_path, commonjs_source):
    raw = b"""define("value.js",function(require,module,exports){module.exports="value";});
define("unused.js",function(require,module,exports){throw new Error("unexpected factory");});
define("boot.js",function(require,module,exports){
    module.exports={trace:"before:"+require("./value")};
    Promise.resolve().then(function(){module.exports.trace+=":after";});
});
require("boot.js");
"""
    (commonjs_source/'published.js').write_bytes(raw)
    target = tmp_path/'out'
    startup = convert_package(commonjs_source, 'unity6', target)['sourceStartup']
    project = target/'UnityProject'
    records = json.loads((project/startup['evidence']).read_bytes())
    entry, = records['sourceEntries']
    span = entry['location']
    assert startup['startupScope']=='explicit_commonjs_entry'
    assert startup['entries']==records['scheduledEntries']==['boot.js']
    assert entry['kind']=='commonjs-entry' and entry['sourceSha256']==sha(raw)
    assert raw[span['start']:span['end']]==b'require("boot.js")'
    assert span['sha256']==sha(b'require("boot.js")')
    verification = {item['id']:item['dependencyValidation'] for item in records['containers']}
    assert verification=={'boot.js':'verified_static','value.js':'verified_static','unused.js':'not_run'}

    package = project/'Assets/Game/Scripts/SourcePackage'
    host = (package/'Unity/Creator38Startup.cs').read_text().splitlines()
    alias = next(line for line in host if line.startswith('using V = '))
    namespace = alias.removeprefix('using V = ').rstrip(';').rsplit('.', 1)[0]
    setup = next(line.replace('host = ', '_ = ', 1) for line in host if '.InstallForSource(' in line)
    registered = [line for line in host if line.strip().startswith(
        ('V.DefineModule("boot.js"', 'V.DefineModule("unused.js"', 'V.DefineModule("value.js"'))]
    launch = '                V.RequireModule("boot.js", null);'
    drain = '                V.RunJobs();'
    assert max(host.index(line) for line in registered) < host.index(launch) < host.index(drain)
    standalone = [*(package/'Creator38').rglob('*.cs'), *(package/'Engine/Creator38/CommonJS').rglob('*.cs')]
    sources = {str(path.relative_to(package)):path.read_bytes() for path in standalone}
    sources['EntryCheck.cs'] = '\n'.join([f'using {namespace};', alias,
        'static class EntryCheck { public static object Run() {',
        setup, *registered, launch, drain,
        'return V.Index((object)V.RequireModule("boot.js", null), "trace"); }}']).encode()
    clr = tmp_path/'clr'
    clr.mkdir()
    assert compile_check(clr, sources, namespace, 'EntryCheck.Run()')=='before:value:after'


@pytest.mark.parametrize('prefix,factory,reason', [
    ('globalThis.prepare();', 'module.exports=1;', 'CommonJS entry depends on unconverted top-level setup'),
    ('"use strict";', 'module.exports=1;', 'CommonJS entry depends on unconverted top-level setup'),
    ('', 'module.exports=require(globalThis.nextModule);', 'dynamic CommonJS requirement cannot be resolved statically'),
])
def test_creator38_reports_unverified_commonjs_startup_without_scheduling(tmp_path, commonjs_source, prefix, factory, reason):
    (commonjs_source/'published.js').write_text(prefix+'define("boot.js",function(require,module,exports){'+factory+'});require("boot.js");')
    target = tmp_path/'out'
    startup = convert_package(commonjs_source, 'unity6', target)['sourceStartup']
    records = json.loads((target/'UnityProject'/startup['evidence']).read_bytes())
    assert startup['status']=='modules_installed_entry_pending' and startup['startupScope']=='explicit_commonjs_entry'
    assert startup['entries']==records['scheduledEntries']==[]
    assert [(e['kind'],e['id']) for e in records['sourceEntries']]==[('commonjs-entry','boot.js')]
    assert any(row['reason']==reason for row in records['pending'])


def test_creator38_retains_ambiguous_commonjs_entries(tmp_path, commonjs_source):
    for name in ('first.js','second.js'):
        (commonjs_source/name).write_text(f'define("{name}",function(r,m){{m.exports=1;}});require("{name}");')
    target = tmp_path/'out'
    startup = convert_package(commonjs_source, 'unity6', target)['sourceStartup']
    records = json.loads((target/'UnityProject'/startup['evidence']).read_bytes())
    assert startup['entries']==records['scheduledEntries']==[]
    assert [(e['id'],e['blockedReason']) for e in records['sourceEntries']]==[
        (name,'CommonJS entry is ambiguous with other startup entries') for name in ('first.js','second.js')]

def test_creator38_settings_match_extensionless_commonjs_identity(tmp_path,monkeypatch):
    source=tmp_path/'source';config=fixture38(source)
    bundle=json.loads(config.read_bytes());bundle['engineVersion']='3.4.1';config.write_text(json.dumps(bundle))
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'settings.test.json').write_text(json.dumps(dict(CocosEngine='3.4.1',jsList=['feature'])))
    (source/'commonjs.js').write_text('define("feature",function(require,module,exports){module.exports=7;});')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out');startup=report['sourceStartup']
    assert startup['compiledContainers']==1 and startup['startupScripts']=={'total':1,'compiled':1}
    records=json.loads((tmp_path/'out/UnityProject'/startup['evidence']).read_bytes())
    assert records['containers'][0]['dependencyValidation']=='verified_static'
    assert records['startupScripts'][0]['id']=='feature'


def test_creator38_cycle_does_not_claim_verified_dependencies_when_root_is_missing(tmp_path,monkeypatch):
    source=tmp_path/'source';fixture38(source)
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'settings.test.json').write_text(json.dumps(dict(CocosEngine='3.8.7',jsList=['a.js'])))
    (source/'commonjs.js').write_text('''
define("a.js",function(require,module,exports){require("./b");require("./missing");});
define("b.js",function(require,module,exports){require("./a");});''')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out');startup=report['sourceStartup']
    assert startup['startupScripts']=={'total':1,'compiled':0} and startup['compiledContainers']==2
    records=json.loads((tmp_path/'out/UnityProject'/startup['evidence']).read_bytes())
    assert all(row['compilation']=='compiled' and row['dependencyValidation']=='not_run' for row in records['containers'])


def test_creator38_commonjs_rejects_normalized_and_runtime_identity_collisions(tmp_path,monkeypatch):
    source=tmp_path/'source';fixture38(source)
    engine=source/'cocos-js/engine.js';engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'commonjs.js').write_text('''
define("feature",function(require,module,exports){module.exports=1;});
define("feature.js",function(require,module,exports){module.exports=2;});
define("grea/creator38/modules",function(require,module,exports){module.exports=3;});
System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");''')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out');startup=report['sourceStartup']
    assert startup['compiledContainers']==0
    records=json.loads((tmp_path/'out/UnityProject'/startup['evidence']).read_bytes())
    assert {row['compilation'] for row in records['containers']}=={'blocked'}
    reasons={row['container']:row['reason'] for row in records['pending'] if 'container' in row}
    assert reasons=={'feature':'ambiguous normalized CommonJS identity','feature.js':'ambiguous normalized CommonJS identity',
                     'grea/creator38/modules':'reserved runtime module identity'}


def test_creator38_pending_entry_keeps_asset_runtime_compilable(tmp_path,monkeypatch):
    source=tmp_path/'source'
    fixture38(source)
    engine=source/'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'module.js').write_text('System.register("entry",[],function(out){return {execute:function(){}};});')
    monkeypatch.setenv('GREA_CREATOR38_ENGINE',str(tmp_path/'missing'))
    report=convert_package(source,'unity6',tmp_path/'out')
    startup=report['sourceStartup'];project=tmp_path/'out/UnityProject'
    assert startup['status']=='modules_installed_entry_pending' and startup['entries']==[]
    assert startup['assetLoading']['indexed']>0
    for name in ('CreatorContent.cs','CreatorAssetIndex.cs'):
        assert (project/'Assets/Game/Scripts/SourcePackage/Unity'/name).is_file()
    # Runtime content is addressed under Assets/Game/Content; nothing goes into a Resources folder.
    assert (project/'Assets/Game/Content/Config/ResourcePackages/AssetIndex.json').is_file()
    assert not [p for p in (project/'Assets/Game').rglob('*') if 'Resources' in p.relative_to(project/'Assets/Game').parts]


def test_creator38_display_stats_delegates_only_when_profiler_exists(tmp_path):
    exports=Path(creator38_modules.__file__).parents[1]/'targets/Creator38Exports.js'
    script="""const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let create;vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),{define:(key,fn)=>{let m={};fn(null,m);create=m.exports;},require:()=>{}});
const game={config:{showFPS:'unchanged'}},cc=create({_RF:{},game},()=>750,()=>1334),calls=[];
assert.equal(cc.isDisplayStats(),false);assert.equal(cc.setDisplayStats(true),undefined);assert.equal(game.config.showFPS,'unchanged');
let shown=false;cc.profiler={showStats(){shown=true;calls.push('show');},hideStats(){shown=false;calls.push('hide');},isShowingStats(){return shown;}};
assert.equal(cc.setDisplayStats(1),undefined);assert.equal(cc.isDisplayStats(),true);assert.equal(game.config.showFPS,true);
cc.setDisplayStats(0);assert.equal(cc.isDisplayStats(),false);assert.equal(game.config.showFPS,false);assert.deepEqual(calls,['show','hide']);
"""
    path=tmp_path/'verify.cjs';path.write_text(script)
    subprocess.run(['node',str(path),str(exports)],check=True)


def test_creator38_size_clone_preserves_values_and_returns_an_independent_size(tmp_path):
    exports=Path(creator38_modules.__file__).parents[1]/'targets/Creator38Exports.js'
    script="""const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let create;vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),{define:(key,fn)=>{let m={};fn(null,m);create=m.exports;},require:()=>{}});
const cc=create({_RF:{}},()=>750,()=>1334),size=cc.size(-3,12.5),copy=size.clone();
assert.notEqual(copy,size);assert.equal(copy instanceof cc.Size,true);assert.equal(copy.width,-3);assert.equal(copy.height,12.5);
copy.width=99;assert.equal(size.width,-3);assert.equal(Object.getOwnPropertyDescriptor(cc.Size.prototype,'clone').enumerable,false);
size.width=NaN;assert.equal(size.clone().width,0);
"""
    path=tmp_path/'verify.cjs';path.write_text(script)
    subprocess.run(['node',str(path),str(exports)],check=True)


def test_creator38_live_bindings_cycles_async_dependencies(tmp_path):
    linker=Path(creator38_modules.__file__).parents[1]/'targets/Creator38Modules.js'
    script="""const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let create;vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),{define:(key,fn)=>{let m={};fn(null,m);create=m.exports;},require:()=>{}});
const l=create({}),order=[];
l.add('a',['b'],['b'], e=>{let b;return {setters:[ns=>b=ns],execute(){order.push('a');e('x',b.y+1);e('bump',()=>e('x',5));}};});
l.add('b',['a'],['a'], e=>({setters:[ns=>e('live',ns.x)],execute(){order.push('b');e('y',2);}}));
const a=l.run('a'),b=l.run('b');assert.equal(a.x,3);assert.equal(b.live,3);a.bump();assert.equal(b.live,5);
l.add('later',[],[],e=>({execute(){return Promise.resolve().then(()=>{order.push('later');e('value',8);});}}));
l.add('end',['later'],['later'],e=>{let dep;return {setters:[s=>dep=s],execute(){order.push('end');e('result',dep.value+1);}};});
(async()=>{assert.equal((await l.run('end')).result,9);assert.deepEqual(order,['b','a','later','end']);})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    path=tmp_path/'verify.cjs';path.write_text(script)
    subprocess.run(['node',str(path),str(linker)],check=True)


def test_creator38_director_loads_bundle_scene_and_preserves_callback_order(tmp_path):
    director=Path(creator38_modules.__file__).parents[1]/'targets/Creator38Director.js'
    script="""const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let install,completion;const events=[],errors=[],warnings=[],scene={name:'recovered'};
vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),{define:(key,fn)=>{let m={};fn(null,m);install=m.exports;},require:()=>{},
 console:{error:value=>errors.push(value),warn:value=>warnings.push(value)}});
const bundle={getSceneInfo:name=>name==='known',loadScene:(name,done)=>{completion=done;}};
const cc={director:{emit:(name)=>events.push(name)},assetManager:{bundles:{find:fn=>fn(bundle)?bundle:null}}};
install(cc,(actual,before)=>{assert.equal(actual,scene);if(before)before();events.push('activated');});
assert.equal(cc.director.loadScene('missing'),false);
assert.match(errors.shift(),/Scene not found.*missing/);
assert.equal(cc.director.loadScene('known',(err,s)=>{assert.equal(err,null);assert.equal(s,scene);events.push('launched');},()=>events.push('unloaded')),true);
assert.equal(cc.director.loadScene('known'),false);
assert.match(warnings.shift(),/while 'known' is loading/);
completion(null,{scene});
assert.deepEqual(events,['director_before_scene_loading','unloaded','activated','launched','director_after_scene_launch']);
let failure;assert.equal(cc.director.loadScene('known',err=>failure=err),true);
const error=new Error('missing');completion(error);assert.equal(failure,error);
assert.equal(errors.shift(),error);
assert.equal(cc.director.loadScene('known'),true);
const unobserved=new Error('missing without callback');completion(unobserved);assert.equal(errors.shift(),unobserved);
assert.equal(cc.director.loadScene('known'),true);
"""
    path=tmp_path/'verify-director.cjs';path.write_text(script)
    subprocess.run(['node',str(path),str(director)],check=True)
