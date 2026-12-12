import hashlib
import json

from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.pipeline import creator_package_surface as surface, package_engine_api as api
from recovery.code.js.test_code_draft_environment import compile_check


def script(name, text):
    raw=text.encode()
    return {'sourceMembers':[name],'report':{'sourcePath':name,'source':{'sha256':hashlib.sha256(raw).hexdigest()}},'files':{name:raw}}


def test_members_use_scopes_aliases_actual_byte_offsets_and_unbounded_depth():
    src='''/* 中文 */ const Root=globalThis["cc"], ns=Root.gfx, key="width", {formats:formats}=ns;
    const make=ns.Factory, instance=new make(); instance[key].read.value++;
    formats.one.two.three.four(7); cc.color().fromHEX("#f00"); ns[choose()].deep(); typeof cc[foo].field;
    (function(api){api.inline.foo();})(Root); function known(){return Root.gfx;} known().formats.deep();
    function hidden(cc,ns){ cc.invented.bad(); ns.shadowed(); }
    let which=Root.left;if(flag)which=Root.right;which.go(); delete cc.optional?.value; (cc.optional?.method)();'''
    r=surface.analyze('cocos-member-scan.cjs',src.encode());m=r['members']
    for path,op,fragment in [
        ('cc.gfx.Factory','new','make'),('cc.gfx.Factory.prototype.width.read.value','update','instance[key].read.value'),
        ('cc.gfx.formats.one.two.three.four','call','formats.one.two.three.four'),
        ('cc.inline.foo','call','api.inline.foo'),('cc.gfx.formats.deep','call','known().formats.deep'),
        ('cc.color().fromHEX','call','cc.color().fromHEX'),('cc.gfx[*].deep','call','ns[choose()].deep'),
        ('cc[*].field','typeof','cc[foo].field')]:
        assert any(kind==op and src.encode()[lo:hi].decode()==fragment for lo,hi,kind,_ in m[path])
    assert set(r['uncertainMembers']).issuperset({'cc.left.go','cc.right.go'})
    assert [row[2] for row in m['cc.optional.value']]==['delete']
    assert [row[2] for row in m['cc.optional.method']]==['call']
    assert all('invented' not in p and 'shadowed' not in p for p in m)
    many=surface.analyze('cocos-member-scan.cjs',';'.join(f'cc.ns.x{i}.method()' for i in range(2100)).encode())
    assert len(many['members'])==2100


LOADER='''(function(table,cache,entries){function load(k){if(cache[k])return cache[k].exports;
var tuple=table[k];if(!tuple)return;var m=cache[k]={exports:{}};
tuple[0](function(x){return load(tuple[1][x]||x);},m,m.exports);return m.exports;}
for(var i=0;i<entries.length;i++)load(entries[i]);})'''


def test_all_original_tables_link_together_retaining_cache_cycles_and_nested_sites(tmp_path):
    engine=script('vendor/app.js',LOADER+'''({
      1:[function(r,m){cc.ENGINE_VERSION="fixture";},{}],
      2:[function(r,m){var lib=r("left");cc.fx={make:lib.make,same:lib.ref===r("right")};m.exports=cc.fx;},{left:3,right:4}],
      3:[function(r,m,e){e.make=function(x){if(x>1)var a=x,b=x;else a=b=0;while(a>5)var c=1,a=a-c;return {value:a+b};};e.ref=r("b");},{b:4}],
      4:[function(r,m,e){e.original=r("a");},{a:3}],
      5:[function(r,m){var v={};v.plus=function(n){return n+2;};cc.preview=v;cc.preview.details={deep:{label:"测试"}};platformStart();},{}]
    },{},[1]);''')
    extra=script('ext/bundle.js',LOADER+'''({7:[function(r,m){cc.more={scale:function(n){return n*3;}};m.exports=cc.more;},{}]}, {},[7]);''')
    file=tmp_path/'main.js'
    file.write_text('''define("main.js",function(r,m){var g=cc.fx;var more=cc.more;
        m.exports=[g.make(3).value,g.same,more.scale(4),cc.preview.plus(7),cc.preview.details.deep.label];});require("main.js");''')
    main=prepare(file,host_profile='cocos-2.4-registration');main['sourceMembers']=['main.js']
    files,init,summary=api.install(main,[main,engine,extra],main['report']['hostProfile'])
    r=summary['wholePackage'];assert r['engineTables']==2 and r['compiledFactories']==6 and r['sourceFiles']==3
    index=json.loads(files[r['path']]);graph=json.loads(files[index['moduleLibrary']])
    legacy=json.loads(files[api.REPORT_PATH])
    assert next(m for m in legacy['members'] if m['path']=='cc.preview.plus')['conversion']=='source_member_projection'
    assert all(t['status']=='compiled' for t in graph['tables'])
    assert {p['path']:p for p in index['members']}['cc.preview.details.deep.label']['conversion']=='source_member_projection'
    assert all(s['status']=='scanned' for s in index['sources'])
    h=main['report']['hostProfile'];ns=h['namespace']
    code=f'''using {ns};using V={ns}.{h["valueAdapter"]};public static class LibraryCheck{{public static object Run(){{
       {h["targetClass"]}.InstallForSource();{init}
       V.DefineModule("main.js",{h["rootFactories"][0]["targetClass"]}.Create());return V.RequireModule("main.js",null);}}}}'''
    assert compile_check(tmp_path,{**main['files'],**files,'LibraryCheck.cs':code.encode()},ns,'LibraryCheck.Run()')==[6,True,12,9,'测试']


def test_conflicting_packages_do_not_publish_an_ambiguous_root(tmp_path):
    def variant(label,value):
        return script(label,LOADER+'({1:[function(r,m){cc.shared={constant:'+str(value)+'};m.exports=cc.shared;},{}]}, {}, [1]);')
    p=tmp_path/'entry.js';p.write_text('define("entry.js",function(r,m){m.exports=cc.shared.constant;});require("entry.js");')
    main=prepare(p,host_profile='cocos-2.4-registration')
    files,_,summary=api.install(main,[variant('one.js',1),variant('two.js',2)],main['report']['hostProfile'])
    data=json.loads(files[summary['wholePackage']['path']]);member=next(v for v in data['members'] if v['path']=='cc.shared.constant')
    assert member['conversion']=='ambiguous_provider'
    graphs=json.loads(files[data['moduleLibrary']])['tables']
    assert all(g['compiledFactories']==1 and g['publications']['cc.shared']['reason']=='multiple_source_tables' for g in graphs)


def test_lexical_mutations_and_shadowed_builtins_do_not_become_global_projections():
    module='''({1:[function(r,m){function Math(){return 7;}cc.fx={read:function(){return Math();},v:factor};},{}]},{},[1]);'''
    src=('var factor=2; factor=9;'+LOADER+module).encode()
    graph,=surface.graph_for(src,hashlib.sha256(src).hexdigest())
    factory,=graph['modules']
    assert factory['unavailableCaptures']==['factor']
    assert 'cc.fx.read' not in [s['path'] for s in factory['sites']]


def test_package_without_a_verified_startup_still_accounts_for_all_script_members(tmp_path):
    module = script('vendor/module.mjs', 'export const make=()=>globalThis.cc.Factory.create();')
    duplicate = dict(module, sourceMembers=['other/module.mjs'])
    opaque = script('source/tool.ts', 'export let value: cc.Node;')
    opaque['report']['status'] = 'parse_failed_source_retained'
    r = surface.install_inventory(tmp_path, [module, duplicate, opaque])
    assert (r['sourceFiles'],r['uniqueSources'],r['scannedSources']) == (3,2,1)
    d = json.loads((tmp_path/r['path']).read_bytes())
    assert d['members'][0]['path'] == 'cc.Factory.create'
    failed, = (s for s in d['sources'] if s['status']=='parse_failed')
    assert failed['sha256'] == opaque['report']['source']['sha256']


def test_creator24_published_class_and_singleton_share_source_member_evidence():
    engine=script('vendor/engine.js',LOADER+'''({
      1:[function(r,m){cc.ENGINE_VERSION="fixture";},{}],
      2:[function(r,m){function Controls(){} Controls.prototype.read=function(){return this.value;};
          cc.js.mixin(Controls.prototype,{set:function(value){this.value=value;}});
          cc.Controls=Controls;cc.controls=new Controls();},{}],
      3:[function(r,m){var Widget=cc.Class({name:"Widget",cut:function(x){return x+1;},statics:{limit:9}});
          cc.Widget=Widget;},{}]
    },{},[1]);''')
    raw=engine['files'][engine['report']['sourcePath']]
    graph,=surface.graph_for(raw,hashlib.sha256(raw).hexdigest())
    paths={s['path'] for m in graph['modules'] for s in m['sites']}
    assert {'cc.Controls.prototype.read','cc.controls.read','cc.Controls.prototype.set','cc.controls.set',
            'cc.Widget.prototype.cut','cc.Widget.limit'} <= paths



def test_creator24_receiver_calls_trace_source_bytes_and_exclude_rebound_this():
    import hashlib
    from grea.recovery.pipeline.creator_module_library import member_plan
    engine = script('source/engine.js', LOADER+'''({
      1:[function(){cc.ENGINE_VERSION="fixture";},{}],
      2:[function(r,m){var animator=r("animator");var Animation=cc.Class({
        play:function(){return this.playAdditive();},
        playAdditive:function(){this["_init"]();(()=>this.finish())();return function(){this.elsewhere();};},
        _init:function(){this.animator=new animator();},
        finish:function(){}});
        cc.Animation=Animation;},{"animator":3}],
      3:[function(r,m){m.exports=function(){};},{}]
    },{},[1]);''')
    raw=engine['files'][engine['report']['sourcePath']]
    graph,=surface.graph_for(raw,hashlib.sha256(raw).hexdigest())
    members,_=member_plan(graph,set(),{})
    calls=members['cc.Animation.prototype.playAdditive']['receiverCalls']
    assert [c['member'] for c in calls] == ['_init','finish']
    samples=[raw[c['evidence']['start']:c['evidence']['end']] for c in calls]
    assert samples == [b'this["_init"]', b'this.finish']
    assert 'cc.Animation.prototype._init' not in members
