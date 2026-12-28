import hashlib
import json

from grea.recovery.code.js.code_drafts import prepare
from grea.recovery.normalize import component_ir
from grea.recovery.pipeline import creator_component_types, package_engine_api
from recovery.code.js.test_code_draft_environment import compile_check


def source_file(code):
    raw = code.encode()
    return dict(report=dict(sourcePath='input.js', source=dict(sha256=hashlib.sha256(raw).hexdigest())),
                files={'input.js': raw})


def test_engine_factories_compile_in_the_game_runtime_and_keep_alias_identity(tmp_path):
    engine = source_file('''/* 来源 ENGINE_VERSION */
    ({1:[function(r,m){cc.macro={RAD:Math.PI/180,device:platform()};cc.macro.Align=cc.Enum({LEFT:0,RIGHT:2});m.exports=cc.macro;},{}],
      2:[function(r,m){var lib=r("./CCMacro"),value=lib.Align,mode=cc.Enum({LOW:3,HIGH:7}),ui=cc.Class({
          name:"cc.Panel",statics:{Alignment:value,Mode:mode}});cc.Panel=m.exports=ui;},{"./CCMacro":1}],
      3:[function(r,m){var math={};math.degreesToRadians=function(n){return n*cc.macro.RAD;};cc.misc=m.exports=math;},{}],
      4:[function(r,m){var e={linear:function(n){return n;},quadIn:function(n){return n*n;},quadOut:function(n){return n*(2-n);}};
          cc.easing=m.exports=e;},{}]});''')
    p = tmp_path/'game.js'
    p.write_text('''define("game.js",function(r,m){m.exports=[cc.Panel.Alignment===cc.macro.Align,cc.Panel.Mode.HIGH,
        cc.misc.degreesToRadians(90),cc.easing.quadIn(.5),cc.macro.Align[2]];});require("game.js");''')
    main = prepare(p, host_profile='cocos-2.4-registration')
    host = main['report']['hostProfile']
    files, init, summary = package_engine_api.install(main,[engine,main],host)
    inventory = json.loads(files[summary['path']])
    assert 'cc.macro.device' not in inventory['sourceDefinitions']
    assert inventory['sourceDefinitions']['cc.Panel.Alignment']['dependencies'] == ['cc.macro.Align']
    for definition in inventory['sourceDefinitions'].values():
        span = definition['evidence']
        assert hashlib.sha256(engine['files']['input.js'][span['start']:span['end']]).hexdigest() == span['sha256']
    assert sum(summary['observedByConversion'].values()) == summary['sourcePaths']
    run = f'''using {host['namespace']}; using V={host['namespace']}.{host['valueAdapter']};
        public static class EngineCheck {{public static object Run(){{
            {host['targetClass']}.InstallForSource();{init}
            V.DefineModule("game.js",{host['rootFactories'][0]['targetClass']}.Create());return V.RequireModule("game.js",null);
        }} }}'''
    result = compile_check(tmp_path,{**main['files'],**files,'CheckEngine.cs':run.encode()},host['namespace'],'EngineCheck.Run()')
    assert result == [True,7,3.141592653589793/2,.25,'RIGHT']


def test_conflicting_or_side_effecting_factories_do_not_become_engine_bindings():
    def macro(n):
        return source_file('/* ENGINE_VERSION */ ({1:[function(r,m){cc.macro={RAD:'+str(n)+'};m.exports=cc.macro;},{}]});')
    rows, unresolved = package_engine_api.definitions([macro(1),macro(2)])
    assert not rows and unresolved == ['cc.macro.RAD']
    extra = source_file('''/* ENGINE_VERSION */ ({0:[function(r,m){startNetwork(); var e={
        linear:function(x){return x;},quadIn:function(x){return x*x;},quadOut:function(x){return x;}};
        cc.easing=m.exports=e;},{}],1:[function(r,m){var a=r("./CCMacro"),v=a.X,cl=cc.Class({name:"cc.Panel",
        statics:{Bad:v}});cc.Panel=m.exports=cl;},{"./CCMacro":0}]});''')
    assert package_engine_api.definitions([extra]) == ([],[])

def test_bootstrap_and_class_constants_keep_the_source_value_and_scope():
    engine = source_file("""/* ENGINE_VERSION */ ({
      0:[function(){env.CocosEngine=cc.ENGINE_VERSION="2.0.0 alpha";cc.Director.EVENT_START="begin";},{}],
      1:[function(r,m){function E(){} E.AT_TARGET=2; E.PLATFORM=external();cc.Event=m.exports=E;},{}],
      2:[function(r,m){var T=cc.Class({name:"cc.Limits",statics:{MAX:42}});cc.Limits=m.exports=T;},{}],
      3:[function(cc){cc.IGNORED=9;},{}]});""")
    rows, missing = package_engine_api.definitions([engine])
    assert not missing
    values = {row['path']: row['code'] for row in rows}
    assert values == {'cc.Director.EVENT_START':'"begin"','cc.ENGINE_VERSION':'"2.0.0 alpha"',
                      'cc.Event.AT_TARGET':'2','cc.Limits.MAX':'42'}


def value_class_bundle():
    # Renamed locals and nonsequential module IDs exercise linking by export and dependency identity.
    return '''/* ENGINE_VERSION */ define("engine",function(require,module,exports){
    var kind=require("../@babel/runtime/helpers/typeof");
    return ({
      91:[function(load,module){var js={};js.value=function(obj,key,value){Object.defineProperty(obj,key,{value:value});};
          cc.js=js;module.exports=js;},{}],
      52:[function(load,module){var sep=":";function attrs(ctor){return ctor.attrs||(ctor.attrs={});}
          module.exports={getClassAttrs:attrs,DELIMETER:sep};},{}],
      38:[function(load,module){var js=load("js"),attrs=load("attrs"),sep=attrs.DELIMETER;
          function T(){} T._fastDefine=function(name,ctor,defaults){js.setClassName(name,ctor);
              Object.keys(defaults).forEach(function(k){attrs.getClassAttrs(ctor)[k+sep+"default"]=defaults[k];});};
          T.getInheritanceChain=function(){return [];};cc.Class=T;module.exports={fastDefine:T._fastDefine};},{js:91,attrs:52}],
      17:[function(load,module,ex){var js=load("owner"),Base=ex.default=(function(){function Base(){}
          var proto=Base.prototype;proto.clone=function(){return this;};return Base;})();
          js.setClassName("cc.ValueType",Base);cc.ValueType=Base;module.exports=ex.default;},{owner:91}],
      43:[function(load,module,ex){var Base=load("./value-type"),classes=load("classes"),Size=ex.default=(function(Super){
          function S(w,h){this.width=kind(w)==="number"?w:0;this.height=h;}
          S.prototype=Object.create(Super.prototype);S.prototype.constructor=S;var p=S.prototype;
          p.clone=function(){return new S(this.width,this.height);};return S;})(Base);
          classes.fastDefine("cc.Size",Size,{width:0,height:0});cc.Size=Size;cc.size=function(w,h){return new Size(w,h);};
          module.exports=ex.default;},{"./value-type":17,classes:38}]
    });});'''


def test_value_factory_links_source_registration_and_factory_in_game_runtime(tmp_path):
    engine = source_file(value_class_bundle())
    p = tmp_path/'game.js'
    p.write_text('''define("game.js",function(r,m){var a=cc.size(3,8),b=a.clone(),attrs=cc.Class.Attr.getClassAttrs(cc.Size);
        m.exports=[a instanceof cc.ValueType,b instanceof cc.Size,a!==b,b.width,b.height,
            cc.js.getClassByName("cc.Size")===cc.Size,attrs["height:default"]];});require("game.js");''')
    main = prepare(p, host_profile='cocos-2.4-registration')
    host = main['report']['hostProfile']
    files, init, summary = package_engine_api.install(main, [engine,main], host)
    defs = json.loads(files[summary['path']])['sourceDefinitions']
    assert set(defs['cc.Size']['dependencies']) == {'cc.ValueType','cc.Class._fastDefine'}
    assert 'cc.Size.prototype.clone' in defs['cc.Size']['paths'] and len(defs['cc.Size']['linkedSources']) == 3
    run = f'''using {host['namespace']}; using V={host['namespace']}.{host['valueAdapter']};
        public static class ValueCheck {{public static object Run(){{
            {host['targetClass']}.InstallForSource();{init}
            V.DefineModule("game.js",{host['rootFactories'][0]['targetClass']}.Create());
            return V.RequireModule("game.js",null);}}}}'''
    assert compile_check(tmp_path,{**main['files'],**files,'Probe.cs':run.encode()},host['namespace'],
                         'ValueCheck.Run()') == [True,True,True,3,8,True,0]


def separate_exports_bundle():
    """The same classes as another build of the engine writes them: the default export is assigned after the class,
    and the accessor helper is inlined, so the constructor and its accessor lists reach it through locals."""
    text = value_class_bundle()
    for before, after in [
        ('Base=ex.default=(function(){function Base(){}', 'Base=(function(){function Base(){}'),
        ('js.setClassName("cc.ValueType",Base);', 'ex.default=Base;js.setClassName("cc.ValueType",Base);'),
        ('Size=ex.default=(function(Super){', 'Size=(function(Super){'),
        ('p.clone=function(){return new S(this.width,this.height);};return S;})(Base);',
         'var o,a,s;p.clone=function(){return new S(this.width,this.height);};o=S,s=[{key:"ZERO",get:function(){return new S(0,0);}}],'
         '(a=[{key:"area",get:function(){return this.width*this.height;}}])&&define(o.prototype,a),s&&define(o,s);return S;})(Base);'
         'ex.default=Size;function define(t,list){for(var i=0;i<list.length;i++)Object.defineProperty(t,list[i].key,list[i]);}'),
        ('module.exports={getClassAttrs:attrs,DELIMETER:sep};',
         'module.exports={getClassAttrs:attrs,setClassAttr:function(c,p,k,v){attrs(c)[p+sep+k]=v;},DELIMETER:sep};'),
        ('cc.js=js;module.exports=js;', 'var both=/(%d)|(%s)/;js.formatStr=function(){var m=arguments[0];'
         'for(var i=1;i<arguments.length;i++)m=both.test(m)?m.replace(both,""+arguments[i]):m+" "+arguments[i];return m;};'
         'cc.js=js;module.exports=js;'),
    ]:
        assert text.count(before) == 1, before
        text = text.replace(before, after)
    return text


def test_value_factory_with_separate_exports_and_inlined_accessors(tmp_path):
    engine = source_file(separate_exports_bundle())
    p = tmp_path/'game.js'
    p.write_text('''define("game.js",function(r,m){var a=cc.size(3,8);cc.Class.Attr.setClassAttr(cc.Size,"width","visible",false);
        m.exports=[a instanceof cc.ValueType,a.area,cc.Size.ZERO.width,cc.Class.Attr.getClassAttrs(cc.Size)["width:visible"],
            cc.js.formatStr("%s of %d","2",9,"left")];});require("game.js");''')
    main = prepare(p, host_profile='cocos-2.4-registration')
    host = main['report']['hostProfile']
    files, init, summary = package_engine_api.install(main, [engine,main], host)
    defs = json.loads(files[summary['path']])['sourceDefinitions']
    assert {'cc.Size.prototype.area', 'cc.Size.ZERO'} <= set(defs['cc.Size']['paths'])
    assert defs['cc.Size']['instanceValues'] == ['cc.Size.ZERO']
    run = f'''using {host['namespace']}; using V={host['namespace']}.{host['valueAdapter']};
        public static class ValueCheck {{public static object Run(){{
            {host['targetClass']}.InstallForSource();{init}
            V.DefineModule("game.js",{host['rootFactories'][0]['targetClass']}.Create());
            return V.RequireModule("game.js",null);}}}}'''
    assert compile_check(tmp_path,{**main['files'],**files,'Probe.cs':run.encode()},host['namespace'],
                         'ValueCheck.Run()') == [True,24,0,False,'2 of 9 left']


def test_value_factory_rejects_wrong_exports_unknown_captures_and_dynamic_imports():
    original = value_class_bundle()
    for before, after in [
        ('"../@babel/runtime/helpers/typeof"', '"./custom-typeof"'),
        ('classes:38','classes:52'),
        ('return new S(this.width,this.height);','return other(this);'),
        ('load("classes")','load(which)'),
        ('cc.Size=Size;', 'cc.Size=Size;cc.someService.run();'),
    ]:
        rows, _ = package_engine_api.definitions([source_file(original.replace(before,after))])
        assert 'cc.Size' not in {r['path'] for r in rows}


def test_engine_dependencies_reject_ambiguous_providers_transitively():
    engine = value_class_bundle().replace('17:[function','18:[function(r,m,e){var base=e.default=(function(){function X(){}return X;})();cc.ValueType=base;m.exports=e.default;},{}],17:[function')
    rows, unresolved = package_engine_api.definitions([source_file(engine)])
    assert {'cc.ValueType','cc.Size'}.issubset(unresolved)
    assert 'cc.Size' not in {r['path'] for r in rows}


SORT_QUEUE_ENGINE = '''/* ENGINE_VERSION */ ({
    17:[function(r,m){var renderer=cc.Class({name:'cc.RenderComponent',extends:cc.Component});
        cc.RenderComponent=m.exports=renderer;},{}],
    39:[function(r,m){var type=cc.Class({name:'cc.SortOrder',extends:cc.Component,properties:{
        _sortOrder:0,sortOrder:{get:function(){return this._sortOrder;},set:function(n){
            this._sortOrder=n;if(this.enabledInHierarchy)this.node._sortOrderVal=n;}}},
        onEnable:function(){this.node._sortOrderVal=this._sortOrder;},onDisable:function(){this.node._sortOrderVal=0;}});
        cc.SortOrder=m.exports=type;},{}],
    48:[function(r,m){var renderer=r('renderer'),type=cc.Class({name:'cc.SortRoot',extends:renderer,
        onEnable:function(){this.node._hasSortRoot=true;this.node._sortRootComp=this;},
        onDisable:function(){this.node._hasSortRoot=false;this.node._sortRootComp=null;}});m.exports=cc.SortRoot=type;},
        {renderer:17}],
    59:[function(r,m){function Queue(){} Queue.children=function(node,queue){if(node._hasSortRoot)
        queue.push({isMaskBlock:false,sortOrder:node._sortOrderVal});
        queue.sort(function(a,b){return a.sortOrder-b.sortOrder;});return queue[0].isMaskBlock;};
        m.exports=cc.RenderFlow=Queue;},{}]});'''


def test_sort_queue_requires_both_exported_24_classes_and_the_render_flow(tmp_path):
    p = tmp_path/'game.js'
    p.write_text('''define("game.js",function(r,m){var node=new cc.Node(); m.exports=[
        node.addComponent(cc.SortOrder),node.addComponent(cc.SortRoot)];});require("game.js");''')
    main = prepare(p, host_profile='cocos-2.4-registration')
    host = main['report']['hostProfile']
    files, _, summary = package_engine_api.install(main, [source_file(SORT_QUEUE_ENGINE), main], host,
                                                   bind_unity_components=True)
    report = json.loads(files[summary['path']])
    assert summary['unitySortQueue24']
    assert [r['conversion'] for r in report['members'] if r['path'] in ('cc.SortOrder', 'cc.SortRoot')] == ['unity_binding'] * 2
    assert set(report['sourceNativeAdapters']) == {'cc.SortOrder', 'cc.SortRoot'}
    assert len(report['sourceNativeAdapters']['cc.SortRoot']['linkedSources']) == 2
    for source in (SORT_QUEUE_ENGINE.replace('renderer:17', 'renderer:39'),
                   SORT_QUEUE_ENGINE.replace('queue[0].isMaskBlock', '0'),
                   SORT_QUEUE_ENGINE.replace('cc.SortOrder=m.exports=type', 'cc.Unrelated=m.exports=type')):
        _, _, missing = package_engine_api.install(main, [source_file(source), main], host, bind_unity_components=True)
        assert not missing.get('unitySortQueue24')
    assert all('SortOrder' not in creator_component_types.registrations(v) for v in ('24', '38'))
    assert 'Register("cc.SortRoot", "cc.RenderComponent", true);' in creator_component_types.registrations('24', sort_queue=True)
    assert 'SortRoot' not in creator_component_types.registrations('38', sort_queue=True)
    stored, gaps = component_ir('bundle:prefab', 3, {'__type__':'cc.SortOrder','_sortOrder':-1.125,'_enabled':False})
    assert not gaps and stored['enabled'] is False
    assert json.loads(stored['nativeSourceFields']) == {'has_sortOrder':True,'v_sortOrder':-1.125}


def test_touch_conversion_uses_the_exported_view_manager_and_verified_dependencies(tmp_path):
    engine = value_class_bundle().replace('});});', ''',
      12:[function(r,m,x){var V=r("base"),Vec=x.default=(function(Base){function P(x,y){this.x=x;this.y=y;}
          return P;})(V);cc.Vec2=Vec;cc.v2=function(x,y){return new Vec(x,y);};m.exports=x.default;},{base:17}],
      13:[function(r,m,x){var Rect=x.default=(function(){function R(x,y,w,h){this.x=x;this.y=y;this.width=w;this.height=h;}
          return R;})();cc.Rect=Rect;cc.rect=function(x,y,w,h){return new Rect(x,y,w,h);};m.exports=x.default;},{}],
      14:[function(r,m){var sys=cc.sys?cc.sys:(function(){cc.sys={};var platform=cc.sys;
          if(platform.BROWSER_TYPE_FIREFOX="firefox",platform.BROWSER_TYPE_UNKNOWN="unknown",false){}return platform;})();
          m.exports=sys;},{}],
      20:[function(r,m){var View=function(){var self=this;self._scaleX=1;self._scaleY=1;self._devicePixelRatio=1;
          self._isRotated=false;self._viewportRect=cc.rect(0,0,0,0);self._designResolutionSize=cc.size(0,0);};
          cc.js.mixin(View.prototype,{convertToLocationInView:function(x,y,r){return cc.v2(x-r.left,r.height-y);},
              _convertPointWithScale:function(p){p.x/=this._scaleX;},_convertTouchesWithScale:function(a){return a.length;}});
          cc.view=new View();m.exports=cc.view;},{}],
      21:[function(){cc.Touch=function(x,y,id){this.pos=cc.v2(x,y);this.id=id;};cc.Touch.prototype={constructor:cc.Touch,
          getLocation:function(){return this.pos;},getDelta:function(){return this.pos;},getID:function(){return this.id;},
          setTouchInfo:function(id){this.id=id;},_setPrevPoint:function(x,y){this.prev=cc.v2(x,y);}};},{}],
      22:[function(r,m){var sys=r("system"),point=cc.v2(),manager={_preTouchPoint:cc.v2(0,0),_preTouchPool:[],
          _preTouchPoolPointer:0,getTouchByXY:function(x,y,rect){return this._glView.convertToLocationInView(x,y,rect);},
          getPreTouch:function(t){return this._preTouchPool[0]||t;},setPreTouch:function(t){this._preTouchPool[0]=t;},
          getTouchesByEvent:function(event,rect){var p=this.getTouchByXY(event.x,event.y,rect);
              return [new cc.Touch(p.x,p.y,event.id)];}};m.exports=cc.internal.inputManager=manager;},{system:14}]
    });});''')
    # The fixture closes its dependency table once. All unexported platform services stay outside it.
    p = tmp_path/'game.js'
    p.write_text('''define("game.js",function(r,m){var input=cc.internal.inputManager,fn=input.getTouchesByEvent;
        input.getTouchesByEvent=function(e,r){r.height=43;return fn.call(this,e,r);};
        var touch=input.getTouchesByEvent({x:17,y:11,id:0},{left:2})[0];
        m.exports=[touch instanceof cc.Touch,touch.getLocation().x,touch.getLocation().y,touch.getID()];});require("game.js");''')
    main = prepare(p,host_profile='cocos-2.4-registration')
    host = main['report']['hostProfile']
    files,init,summary = package_engine_api.install(main,[source_file(engine)],host,bind_unity_viewport=True)
    assert summary['unityInputViewport']
    defs = json.loads(files[summary['path']])['sourceDefinitions']
    assert 'cc.Touch' in defs['cc.internal.inputManager.getTouchesByEvent']['dependencies']
    assert 'cc.Vec2' in defs['cc.Touch']['dependencies']
    run = f'''using {host['namespace']};using V={host['namespace']}.{host['valueAdapter']};
      public static class InputCheck {{public static object Run(){{
        {host['targetClass']}.InstallForSource();{init}
        V.DefineModule("game.js",{host['rootFactories'][0]['targetClass']}.Create());
        return V.RequireModule("game.js",null);}}}}'''
    assert compile_check(tmp_path,{**main['files'],**files,'CheckInput.cs':run.encode()},host['namespace'],
                         'InputCheck.Run()')==[True,15,32,0]
    for source in (engine.replace('system:14','system:20'),
                   engine.replace('var p=this.getTouchByXY', 'var p=foreign.getTouchByXY'),
                   engine.replace('self._scaleX=1','self._scaleX=getDeviceScale()')):
        rows,_ = package_engine_api.definitions([source_file(source)])
        assert 'cc.internal.inputManager.getTouchesByEvent' not in {r['path'] for r in rows}


def test_bound_child_keeps_constructor_and_receiver_state_under_review_for_both_baselines():
    from grea.recovery.pipeline import creator_api_families, creator_module_library

    graph = {'modules': [{'id': '1', 'publications': {'cc.Widget': {}}}]}
    path = 'cc.Widget.prototype.updateAlignment'
    plan = creator_module_library.publication_plan(graph, {path})['cc.Widget']
    assert plan['reason'] == 'bound_descendants' and plan['protectedMembers'] == [path]
    for version in ('2.4', '3.8'):
        rows = [dict(path='cc.Widget', conversion='provider_requires_runtime', sources={'game': 3}, uses=3)]
        data, stats = creator_api_families.inventory(rows, {}, [{'entry': True, 'sha256': 'game'}], [],
                                                     {}, {path}, (), (), baseline=version)
        family = next(r for r in json.loads(data)['families'] if r['owner'] == 'cc.Widget')
        assert rows[0]['bindingAssessment']['constructor'] == 'unverified'
        assert rows[0]['bindingAssessment']['instanceState'] == 'unverified'
        assert family['runtimePaths']['unity_binding'] == [path]
        assert stats['entryReviewExpressions'] == 1 and family['entryReview'][0]['entryReferences'] == 3

        rows = [dict(path=name, conversion=decision, sources={'game': 1}, uses=1)
                for name, decision in [('cc.Widget', 'unity_binding'), (path, 'unity_binding'),
                                       ('cc.Widget.prototype.unknown', 'no_static_provider')]]
        data, stats = creator_api_families.inventory(rows, {}, [{'entry': True, 'sha256': 'game'}], [],
                                                     {}, creator_api_families.WIDGET_PATHS, (), (), baseline=version)
        family = next(r for r in json.loads(data)['families'] if r['owner'] == 'cc.Widget')
        assert family['classContract'] == {'constructor': 'CreatorWidget',
                                           'instanceState': 'NativeStaticLayoutCompletion.WidgetSlot'}
        assert [row['bindingAssessment']['member'] for row in rows] == [
            'unity_binding', 'unity_binding', 'no_static_provider']
        assert [entry['path'] for entry in family['entryReview']] == ['cc.Widget.prototype.unknown']


def test_nullable_node_lookups_resolve_members_without_promoting_unknown_receivers():
    from grea.recovery.pipeline import creator_package_surface

    item = source_file('cc.find("a").getParent().active; cc.find("a").getComponent(Foo).unknown; cc.find("a")().unexpected;')
    native = {'cc.find', 'cc.Node.prototype.active', 'cc.Node.prototype.getParent', 'cc.Node.prototype.getComponent'}
    files, _, _ = creator_package_surface.assemble([item], item, None, {}, {}, (), native, (), {})
    rows = {m['path']: m for m in json.loads(files[creator_package_surface.INDEX])['members']}
    member = rows['cc.find().getParent().active']
    assert member['resolvedMember'] == 'cc.Node.prototype.active' and member['requiresNonNullReceiver']
    assert member['conversion'] == 'unity_binding'
    assert rows['cc.find().getComponent().unknown']['conversion'] != 'unity_binding'
    assert rows['cc.find()().unexpected']['conversion'] != 'unity_binding'
