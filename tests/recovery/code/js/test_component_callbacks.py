import json

from grea.recovery.code.js import component_callbacks, typed_decisions
from grea.recovery.code.js.code_drafts import prepare
from recovery.code.js.test_code_draft_environment import compile_check


def test_script_frame_and_callbacks_reach_compiled_bodies_without_changing_function_identity(tmp_path):
    source = tmp_path / 'callbacks.js'
    source.write_text("""define("callbacks.js",function(require,module,exports){
        cc._RF.push({exports:{}},"widget-uuid","Widget");
        var Widget=cc.Class({name:"Widget",extends:cc.Component,
           onEnable:function(ignored){ if(this.ready) this.refresh(3); this.enabledFlag=true; },
           clear:function(){this.ready=false;},
           complex:function(v){return v[this.key]();}});
        cc._RF.pop();
    });require("callbacks.js");""")
    draft = prepare(source, host_profile='cocos-2.4-registration')
    report = draft['report']
    host = report['hostProfile']
    prefix = report['draftRoot'] + '/'
    files = {
        typed_decisions.MODULES + k[len(prefix) :]: v
        for k, v in draft['files'].items()
        if k.startswith(prefix) and k.endswith('.cs')
    }
    asm = typed_decisions.MODULES.removesuffix('Generated/') + 'GreaRecovery.SourcePackage.asmdef'
    files[asm] = b'{}'
    component_callbacks.lower(files, source.read_bytes(), host, report, {'callSites': []})
    facts = json.loads(files[component_callbacks.REPORT])
    assert facts['classified'] == facts['sourceFunctions']
    assert [r['operation'] for r in facts['registration']['calls']] == ['begin', 'end']
    body = next(r for r in facts['functions'] if r['name'] == 'onEnable')
    assert body['status'] == 'typed_body_emitted' and body['module'] == 'Widget'
    complex_body = next(r for r in facts['functions'] if r['name'] == 'complex')
    assert complex_body['status'] == 'requires_contract' and complex_body['contract']
    adapter = host['valueAdapter']
    ns = host['namespace']
    cs = f"""using V={ns}.{adapter}; using Fn={ns}.{adapter}Function; using Host={ns}.{host['targetClass']};
using {ns};
public static class CallbackTest {{
    public static object Run() {{
        var host=Host.InstallForSource(enableComponentInstances:true);
        V.DefineModule("callbacks.js",{host['rootFactories'][0]['targetClass']}.Create());
        V.RequireModule("callbacks.js",null);
        var script=host.ComponentScript("widget-uuid");
        object instance=V.Construct(script.Class,new object[0]);
        object fn=V.Index(instance,"onEnable"); var callback=(Fn)fn;
        var trace=new System.Collections.Generic.List<int>();
        V.WriteProperty(instance,"refresh",V.HostFunction(1,(self,args)=>{{trace.Add((int)args[0]);return V.Undefined;}}));
        V.WriteProperty(instance,"ready",true);
        object constructed=callback.Construct(System.Array.Empty<object>());
        object bound=V.InvokeMember(fn,"bind",new object[]{{instance,17}});
        var binding=new Fn.CallbackBinding(fn);
        object result=binding.Invoke(instance);
        V.InvokeMember(instance,"clear",System.Array.Empty<object>());
        new Fn.CallbackBinding(bound).Invoke(null);
        object rf=V.Index((object)V.GlobalValue("cc"),"_RF");
        var before=Host.ResolveFramePop(rf);
        V.WriteProperty(rf,"pop",V.HostFunction(0,(self,args)=>ReferenceEquals(self,rf)?42:-1));
        object patched=Host.ResolveFramePop(rf).End();
        var nested=new {adapter}Object();
        nested.Add("exports",new {adapter}Object());
        Host.ResolveFramePush(rf).Begin(nested,"nested","Nested");
        before.End();
        return new object[]{{host.NativeFrameBegins,host.NativeFrameEnds,script.ScriptName,
            callback.IsNativeCallback,ReferenceEquals(binding.Identity,fn),V.IsUndefined(result),
            trace.Count,trace[0],(object)V.Index(instance,"enabledFlag"),patched,callback.length,
            callback.HasInstance(constructed),(object)V.Index(constructed,"enabledFlag"),((Fn)bound).length}};
    }}
}}"""
    files['CallbackTest.cs'] = cs.encode()
    assert compile_check(tmp_path, files, ns, 'CallbackTest.Run()') == [
        2,
        2,
        'Widget',
        True,
        True,
        True,
        1,
        3,
        True,
        42,
        1,
        True,
        True,
        0,
    ]


def test_callback_inventory_keeps_byte_offsets_and_unproven_argument_or_receiver_contracts():
    source = """// 样例
        const hooks = {
          start: function(unused) { if (this.ready && !this.busy) this.show("完成"); },
          onLoad: function(input = readState()) { this.show(input); },
          forward: function(query) { return this.search(query); },
          later: () => { this.show(); }
        };
        stream.once("ok", function() { this.enabled = true; });""".encode()
    rows = component_callbacks.facts(source)['rows']
    assert len(set(r['start'] for r in rows)) == len(rows) == 5
    by_name = {r['name']: r for r in rows if r['name']}
    start = by_name['start']
    assert source[start['start'] : start['end']].decode().startswith('function(unused)')
    assert start['role'] == 'lifecycle' and start['pattern'] == 'receiver_actions'
    assert by_name['onLoad']['contract'] == 'default_rest_or_destructured_arguments'
    assert by_name['forward']['contract'] == 'forwarded_call_result_and_receiver'
    assert by_name['later']['body'] is None
    event = next(r for r in rows if r['role'] == 'callback_once')
    assert event['body'] == [{'op': 'write', 'key': 'enabled', 'value': True}]


def test_business_operations_execute_through_original_members_in_their_unity_module(tmp_path):
    import subprocess

    from grea.recovery.pipeline.business_scripts import Layout, ROOT, finish_templates

    source = tmp_path / 'feature.js'
    source.write_text("""define("feature.js",function(require,module,exports){
        "use strict";
        cc._RF.push({exports:{}},"shelf-id","ShelfView");
        var provider;
        var Shelf=cc.Class({name:"ShelfView",extends:cc.Component,
            forward:function(arg){return this.lookup(arg.next());},
            updateCount:function(n){this.count=n;this.refresh();},
            dispatch:function(arg){if(!arg.ready)return;this.send(arg.value);},
            defer:function(channel,n){var value=n,self=this;
                channel.save(function(next){return self.lookup(value+next);});value=n+1;return value;},
            opaque:function(channel){channel.save(function(n){while(n>0)n--;return n;});},
            useProvider:function(){return provider.read(this);},
            replaceProvider:function(p){provider=p;},
            mutate:function(arg){arg.mark=true;this.refresh();},
            spawn:function(C,arg){return this.accept(new C(arg.value));},
            packet:function(items,index,amount){var n;void 0===amount&&(amount=2);n=amount+1;
                if(index<0)return;return {item:items[index],scaled:n*2,list:[n,typeof amount]};},
            invokePacket:function(data){return this.lookup(data.amount+1);},
            unknown:function(arg){return arg[this.key]();}});
        var earlier={sameName:function(arg){return this.lookup(arg+1);}};
        var published={sameName:function(arg){return this.lookup(arg.next());}};
        cc._RF.pop();
    });require("feature.js");""")
    raw = source.read_bytes()
    draft = prepare(source, host_profile='cocos-2.4-registration')
    report = draft['report']
    host = report['hostProfile']
    prefix = report['draftRoot'] + '/'
    files = {
        typed_decisions.MODULES + k[len(prefix) :]: v
        for k, v in draft['files'].items()
        if k.startswith(prefix) and k.endswith('.cs')
    }
    files[ROOT + 'SourcePackage/GreaRecovery.SourcePackage.asmdef'] = b'{"name":"GreaRecovery.SourcePackage"}'
    regions = [
        dict(
            name='ShelfView',
            sourceFile=source.name,
            sourceEvidence='SourceRecovery/Code/Modules/UI/Shelves/ShelfView.js',
        )
    ]
    layout = Layout(regions, source.name)
    component_callbacks.lower(files, raw, host, report, {'callSites': []}, placement=layout.operation_namespace,
                              emit_operations=True)
    files = layout.project(files)
    for path, data in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    finish_templates(tmp_path)
    functions = json.loads(files[component_callbacks.REPORT])['functions']
    newer, published = sorted((r for r in functions if r['name'] == 'sameName'), key=lambda r: r['start'])
    assert published['operationMethod'] == 'SameNameOperation'
    assert newer['operationMethod'].startswith('SameNameOperationAt')
    rows = {r['name']: r for r in functions}
    for method in (
        'forward',
        'updateCount',
        'dispatch',
        'mutate',
        'useProvider',
        'packet',
        'invokePacket',
        'spawn',
        'defer',
    ):
        r = rows[method]
        assert r['status'] == 'delegate_skeleton_emitted' and r['operationEmission'] == 'source_package'
        assert r['operationPath'] == ROOT + 'SourcePackage/Operations/Shelves/ShelfViewOperations.cs'
        assert r['operationNamespace'] == 'Grea.SourcePackage.Operations.Shelves'
        assert (r['operationNamespace'] + '.ShelfViewOperations.' + r['operationMethod']).encode() in files[
            r['operationCallers'][0]
        ]
    assert rows['unknown']['status'] == rows['opaque']['status'] == 'requires_contract'
    literal = rows['defer']['nativeClosures'][0]
    assert literal['capturedLocals'] == ['self', 'value']
    assert literal['delivery'] == dict(kind='original_callee_argument', callee='save', argument=0)
    assert all(raw[offset:].startswith(name.encode()) for name, offset in literal['localDeclarations'].items())
    assert all(not p.startswith(ROOT + 'Gameplay/Operations/') for p in files)
    # Skeletons are analysis output: nothing of them lands in the Unity business layers.
    assert not [p for p in files if 'Operations' in p and not p.startswith(ROOT + 'SourcePackage/')]
    ns = host['namespace']
    v = host['valueAdapter']
    files['Probe.cs'] = f"""using V={ns}.{v}; using R={ns}.{v}Object; using Host={ns}.{host['targetClass']};
using {ns};
public static class Probe {{
    public static object Run() {{
        var host=Host.InstallForSource(enableComponentInstances:true);
        V.DefineModule("feature.js",{host['rootFactories'][0]['targetClass']}.Create());
        V.RequireModule("feature.js",null);
        object x=V.Construct(host.ComponentScript("shelf-id").Class,new object[0]);
        var events=new System.Collections.Generic.List<string>();
        var arg=new R();
        arg.Add("next",V.HostFunction(0,(s,a)=>{{events.Add("next");return 7;}}));
        var descriptor=new R();
        descriptor.Add("get",V.HostFunction(0,(s,a)=>{{
            events.Add("get");return V.HostFunction(1,(self,args)=>{{events.Add("call="+args[0]);return ReferenceEquals(x,self);}});
        }}));
        V.InvokeMember(V.ObjectConstructor,"defineProperty",new object[]{{x,"lookup",descriptor}});
        events.Add("receiver="+((bool)V.InvokeMember(x,"forward",new object[]{{arg}})?"yes":"no"));
        V.WriteProperty(x,"refresh",V.HostFunction(0,(s,a)=>{{events.Add("refresh="+V.Index(s,"count"));return V.Undefined;}}));
        V.InvokeMember(x,"updateCount",new object[]{{13}});
        V.WriteProperty(x,"send",V.HostFunction(1,(s,a)=>{{events.Add("send="+a[0]);return V.Undefined;}}));
        V.InvokeMember(x,"dispatch",new object[]{{arg}});
        arg.Add("ready",true);arg.Add("value",23);
        V.InvokeMember(x,"dispatch",new object[]{{arg}});
        try {{V.InvokeMember(x,"mutate",new object[]{{false}});}}
        catch(System.Exception) {{events.Add("primitive write stopped");}}
        foreach(string label in new[]{{"first","second"}}) {{
            var provider=new R();
            provider.Add("read",V.HostFunction(1,(s,a)=>ReferenceEquals(s,provider)&&ReferenceEquals(a[0],x)?label:"wrong receiver"));
            V.InvokeMember(x,"replaceProvider",new object[]{{provider}});
            events.Add((string)V.InvokeMember(x,"useProvider",System.Array.Empty<object>()));
        }}
        var constructor=new {v}Function(1,(dynamic self,object[] args,{v}Function fn)=>{{
            V.WriteProperty((object)self,"value",args[0]);return V.Undefined;
        }},true);
        V.WriteProperty(x,"accept",V.HostFunction(1,(self,items)=>items[0]));
        var built=V.InvokeMember(x,"spawn",new object[]{{constructor,arg}});
        events.Add("constructed="+V.Index((object)built,"value"));
        var channel=new R();var saved=new System.Collections.Generic.List<object>();
        channel.Add("save",V.HostFunction(1,(self,items)=>{{saved.Add(items[0]);return V.Undefined;}}));
        foreach(int initial in new[]{{3,8}})events.Add("created="+V.InvokeMember(x,"defer",new object[]{{channel,initial}}));
        events.Add(ReferenceEquals(saved[0],saved[1])?"shared":"distinct");
        foreach(object f in saved) events.Add("delivered="+((bool)V.CallFunction(f,channel,2)?"yes":"no"));
        channel.WriteKey("save",V.HostFunction(1,(self,items)=>{{saved.Add(items[0]);throw new System.Exception("save");}}));
        try{{V.InvokeMember(x,"defer",new object[]{{channel,11}});}}catch(System.Exception){{events.Add("save failed");}}
        V.CallFunction(saved[2],channel,2);
        var arrayLike=new R();arrayLike.Add("length","1.9");arrayLike.Add("0",9);
        var count=V.HostFunction(0,(self,items)=>items.Length==0?"zero":items.Length+"/"+items[0]);
        events.Add((string)V.InvokeMember(count,"apply",new object[]{{null,new R()}}));
        events.Add((string)V.InvokeMember(count,"apply",new object[]{{null,arrayLike}}));
        var input=new {v}Array{{"zero","one"}};
        foreach(object amount in new object[]{{V.Undefined,"3"}}) {{
            object packet=V.InvokeMember(x,"packet",new object[]{{input,1,amount}});
            object list=V.Index(packet,"list");
            events.Add(string.Join("/", new object[]{{V.Index(packet,"item"),V.Index(packet,"scaled"),V.Index(list,0),V.Index(list,1)}}));
        }}
        events.Add(V.IsUndefined(V.InvokeMember(x,"packet",new object[]{{input,-1}}))?"early exit":"bad");
        return events;
    }}
}}""".encode()
    node = (
        """let shelf; const cc={_RF:{push(){},pop(){}},Class:s=>shelf=s};
        function define(id,load){load(null,{},{});}
        """
        + source.read_text().replace('require("feature.js");', '')
        + """
        let trace=[],arg={next(){trace.push("next");return 7;}}, x=Object.create(shelf);
        Object.defineProperty(x,"lookup",{get(){trace.push("get");return function(n){trace.push("call="+n);return this===x;};}});
        trace.push("receiver="+(x.forward(arg)?"yes":"no"));
        x.refresh=function(){trace.push("refresh="+this.count);};x.updateCount(13);
        x.send=n=>trace.push("send="+n);x.dispatch(arg);arg.ready=true;arg.value=23;x.dispatch(arg);
        try{x.mutate(false);}catch(e){if(e instanceof TypeError)trace.push("primitive write stopped");}
        for(const label of ["first","second"]){const p={read(self){return this===p&&self===x?label:"wrong receiver";}};x.replaceProvider(p);trace.push(x.useProvider());}
        x.accept=v=>v;const built=x.spawn(function(v){this.value=v;},arg);trace.push("constructed="+built.value);
        const saved=[],channel={save(fn){saved.push(fn);}};
        for(const initial of [3,8])trace.push("created="+x.defer(channel,initial));
        trace.push(saved[0]===saved[1]?"shared":"distinct");
        for(const f of saved)trace.push("delivered="+(f.call(channel,2)?"yes":"no"));
        channel.save=f=>{saved.push(f);throw Error("save");};
        try{x.defer(channel,11);}catch{trace.push("save failed");}saved[2].call(channel,2);
        const count=(...items)=>items.length?items.length+"/"+items[0]:"zero";
        trace.push(count.apply(null,{}),count.apply(null,{0:9,length:"1.9"}));
        for(const amount of [undefined,"3"]){const p=x.packet(["zero","one"],1,amount);trace.push([p.item,p.scaled,...p.list].join("/"));}
        trace.push(x.packet([], -1)===undefined?"early exit":"bad");
        console.log(JSON.stringify(trace));"""
    )
    expected = json.loads(subprocess.check_output(['node', '-e', node], text=True))
    assert (
        compile_check(tmp_path, files, ns, 'Probe.Run()')
        == expected
        == [
            'get',
            'next',
            'call=7',
            'receiver=yes',
            'refresh=13',
            'send=23',
            'primitive write stopped',
            'first',
            'second',
            'constructed=23',
            'created=4',
            'created=9',
            'distinct',
            'get',
            'call=6',
            'delivered=yes',
            'get',
            'call=11',
            'delivered=yes',
            'save failed',
            'get',
            'call=13',
            'zero',
            '1/9',
            'one/6/3/number',
            'one/62/31/string',
            'early exit',
        ]
    )


def test_default_export_withholds_delegate_skeletons_and_reports_native_counts(tmp_path):
    from grea.recovery.code.js import native_metrics
    from grea.recovery.pipeline.business_scripts import Layout, ROOT, finish_templates

    source = tmp_path / 'feature.js'
    source.write_text("""define("feature.js",function(require,module,exports){
        cc._RF.push({exports:{}},"shelf-id","ShelfView");
        var Shelf=cc.Class({name:"ShelfView",extends:cc.Component,
            forward:function(arg){return this.lookup(arg.next());},
            updateCount:function(n){this.count=n;this.refresh();},
            unknown:function(arg){return arg[this.key]();}});
        cc._RF.pop();
    });require("feature.js");""")
    raw = source.read_bytes()
    draft = prepare(source, host_profile='cocos-2.4-registration')
    report = draft['report']
    host = report['hostProfile']
    prefix = report['draftRoot'] + '/'
    files = {
        typed_decisions.MODULES + k[len(prefix) :]: v
        for k, v in draft['files'].items()
        if k.startswith(prefix) and k.endswith('.cs')
    }
    files[ROOT + 'SourcePackage/GreaRecovery.SourcePackage.asmdef'] = b'{"name":"GreaRecovery.SourcePackage"}'
    layout = Layout([dict(name='ShelfView', sourceFile=source.name,
                          sourceEvidence='SourceRecovery/Code/Modules/UI/Shelves/ShelfView.js')], source.name)
    component_callbacks.lower(files, raw, host, report, {'callSites': []}, placement=layout.operation_namespace)
    # The host keeps its original bodies; no skeleton, binding file or rewritten call site exists.
    assert not [p for p in files if 'Operations' in p or 'OperationBindings' in p]
    assert not [p for p, data in files.items() if b'Operations.' in data or b'OperationBindings.' in data]
    files = layout.project(files)
    for path, data in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    finish_templates(tmp_path)
    rows = {r['name']: r for r in json.loads(files[component_callbacks.REPORT])['functions']}
    forward, update = rows['forward'], rows['updateCount']
    assert forward['status'] == update['status'] == 'delegate_skeleton_withheld'
    assert forward['operationPreview']['emission'] == 'withheld' and 'operationMethod' not in forward
    assert dict(kind='call', member='lookup', receiver='this') in forward['operationLeaves']
    assert dict(kind='call', member='next', receiver='other') in forward['operationLeaves']
    assert {(leaf['kind'], leaf['member']) for leaf in update['operationLeaves'] if leaf['receiver'] == 'this'} == {
        ('write', 'count'), ('call', 'refresh')}
    assert forward['operationSignature']['delegateParameters'] > 0
    assert rows['unknown']['status'] == 'requires_contract'

    metrics = json.loads((tmp_path / native_metrics.REPORT).read_bytes())
    methods = metrics['methods']
    assert methods['nativeStateful'] == methods['nativeStateless'] == 0 and methods['conversionRate'] == 0
    assert methods['delegateSkeletonsWithheld'] == 2 and methods['delegateSkeletonsEmitted'] == 0
    assert methods['unaccounted'] == 0
    assert metrics['classes']['registeredScripts'] == 1 and metrics['classes']['exitedHost'] == 0
    assert metrics['classes']['stateNative'] == 0
    assert metrics['sourcePackage']['dynamicOccurrences'] > 0
    assert metrics['delegateOrGenericMethodsInLayers'].get('Grea.SourcePackage.Operations', 0) == 0
    own = {(m['script'], m['member']) for m in metrics['leafInventory']['topOwnMembers']}
    assert {('ShelfView', 'lookup'), ('ShelfView', 'count'), ('ShelfView', 'refresh')} <= own
