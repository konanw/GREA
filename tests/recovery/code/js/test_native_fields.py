import re
import json
from pathlib import Path
from grea.recovery.code.js import class_shapes, native_fields, native_methods
from grea.recovery.prefab.static import prefab_static_carriers as carriers

SOURCE = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"sound-uuid","ClickSound");
var a=cc._decorator,r=a.ccclass,s=a.property,S=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.volume=.5,t.clip="tap",t.loop=!1,t.plays=0,t}return t(i,e),i.prototype.play=function(){this.plays+=1},n([s(cc.Float)],i.prototype,"volume",void 0),n([s(cc.String)],i.prototype,"clip",void 0),n([s],i.prototype,"loop",void 0),n([r],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"label-uuid","Caption");
var c=cc._decorator,d=c.ccclass,f=c.property,L=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.target=null,t}return t(i,e),n([f(cc.Label)],i.prototype,"target",void 0),n([d],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"cache-uuid","Cache");
var g=cc._decorator,h=g.ccclass,M=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.rows=new Map(),t}return t(i,e),n([h],i)}(cc.Component);
cc._RF.pop();
"""


def snapshot(sid, script, fields):
    return dict(sourceId=sid, sourceType=script, node=sid.split('/')[0], fields=fields, gaps=[])


def analysis(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(SOURCE)
    snapshots = [snapshot('p#1/components/0', 'sound-uuid', [dict(kind='float', name='volume', value=0.8),
                                                            dict(kind='string', name='clip', value='ding'),
                                                            dict(kind='bool', name='loop', value=True)]),
                 snapshot('p#2/components/0', 'label-uuid', [dict(kind='component_ref', name='target', value='p#3')]),
                 snapshot('p#5/components/0', 'cache-uuid', [])]
    frames, rows = class_shapes.scan(path)
    return path, snapshots, class_shapes.Analysis(frames, rows, snapshots)


def test_only_classes_with_ownable_fields_get_a_component(tmp_path):
    path, snapshots, result = analysis(tmp_path)
    plan = class_shapes.native_plan(result)
    # A Map cannot live on a component; an engine component reference can.
    assert [entry['script'] for entry in plan] == ['Caption', 'ClickSound']
    assert plan[0]['fields'][0]['storage'] == 'UnityEngine.UI.Graphic'
    fields = {f['name']: f for f in plan[1]['fields']}
    assert fields['volume'] == dict(name='volume', csName='volume', storage='double', kind='number', serialized=True,
                                    initial=0.5, declaredBy=plan[1]['classId'])
    assert fields['loop']['initial'] is False and fields['clip']['initial'] == 'tap'
    assert fields['plays']['serialized'] is False  # constructor-only, never serialized
    assert class_shapes.export_plan({'digest': path}, snapshots)[1]['sourceSha256'] == 'digest'


def test_carrier_stage_writes_a_readable_component_and_falls_back_per_instance(tmp_path):
    _, snapshots, result = analysis(tmp_path)
    plan = class_shapes.native_plan(result)
    odd = snapshot('p#4/components/0', 'sound-uuid', [dict(kind='string', name='volume', value='loud')])
    prepared = carriers.prepare(snapshots + [odd], 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out', native=plan)
    spec = prepared['bindings']['p#1/components/0']
    assert spec['nativeOwner'] and spec['typeName'] == 'Grea.Presentation.Components.ClickSound'
    assert spec['scriptPath'] == carriers.NATIVE_PREFIX + 'ClickSound.cs'
    assert [(f['sourceFieldName'], f['fieldName'], f['storageType']) for f in spec['fields']] == [
        ('volume', 'volume', 'double'), ('clip', 'clip', 'string'), ('loop', 'loop', 'bool')]
    assert not prepared['bindings']['p#4/components/0']['nativeOwner']  # a string cannot live in a double
    assert any(d['code'] == 'NATIVE_COMPONENT_FIELD_MISMATCH' for d in prepared['diagnostics'])
    # The reference keeps its source ID; the import resolves it into the typed field.
    caption = prepared['bindings']['p#2/components/0']
    assert caption['nativeOwner'] and [(f['fieldName'], f['storageType'], f['refValue']) for f in caption['fields']] == [
        ('target', 'UnityEngine.Object', 'p#3')]
    assert 'public UnityEngine.UI.Graphic target;' in (tmp_path / 'out/static-field-scripts/Caption.cs').read_text()
    script = (tmp_path / 'out/static-field-scripts/ClickSound.cs').read_text()
    assert 'public sealed class ClickSound : MonoBehaviour' in script and '__grea' not in script
    assert 'public double volume = 0.5d;' in script and 'public string clip = "tap";' in script
    assert 'public bool loop = false;' in script and 'public double plays = 0.0d;' in script
    targets = {s['target'] for s in prepared['scripts']}
    assert carriers.NATIVE_PREFIX + carriers.NATIVE_ASSEMBLY + '.asmdef' in targets
    owners = {o['className']: o for o in prepared['nativeOwners']}
    assert owners['ClickSound']['instances'] == 1 and owners['ClickSound']['state'] == 'native'
    asmdef = next(s for s in prepared['scripts'] if s['target'].endswith('.asmdef'))
    assert '"UnityEngine.UI"' in (tmp_path / 'out' / asmdef['source']).read_text()

    out = tmp_path / 'project'
    emitted = carriers.emit(dict(staticFieldScripts=prepared['scripts'], nativeClassOwners=prepared['nativeOwners']),
                            tmp_path / 'out', 'unity', out)
    assert carriers.NATIVE_OWNERS in emitted
    assert (out / carriers.NATIVE_PREFIX / 'ClickSound.cs').read_text() == script


def test_glue_installs_one_accessor_per_owned_field(tmp_path):
    _, snapshots, result = analysis(tmp_path)
    prepared = carriers.prepare(snapshots, 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out',
                                native=class_shapes.native_plan(result))
    carriers.emit(dict(staticFieldScripts=prepared['scripts'], nativeClassOwners=prepared['nativeOwners']),
                  tmp_path / 'out', 'unity', tmp_path)
    writes = {}
    host = dict(namespace='Ns', valueAdapter='Values', targetClass='Host')
    owners = native_fields.emit(writes, tmp_path, host)
    assert list(writes) == [native_fields.GLUE]  # compiled with the lifecycle template it extends
    glue = writes[native_fields.GLUE].decode()
    assert [c['className'] for c in owners['classes']] == ['Caption', 'ClickSound']
    assert 'Reference<Components.Caption, UnityEngine.UI.Graphic>(k, "target", c => c.target, (c, v) => c.target = v);' in glue
    assert 'Class<Components.ClickSound>(host, "sound-uuid", "ClickSound", k =>' in glue
    assert 'Number<Components.ClickSound>(k, "volume", c => c.volume, (c, v) => c.volume = v);' in glue
    assert 'Flag<Components.ClickSound>(k, "loop"' in glue and 'Text<Components.ClickSound>(k, "clip"' in glue
    assert '@@' not in glue and 'using V = Ns.Values;' in glue
    assert native_fields.emit({}, tmp_path / 'none', host) is None


def test_the_host_takes_only_the_owners_of_the_script_it_runs(tmp_path):
    receipt = tmp_path / carriers.NATIVE_OWNERS
    receipt.parent.mkdir(parents=True)
    # Two scripts with a function at the same byte: only the running script's method may take the draft's body.
    owners = [dict(className=name, uuid=name.lower(), script=name, kind='script', exit=False, fields=[], sourceSha256=source,
                   methods=[dict(name='go', kind='method', className=name, start=40, marker=40, returns='void', params=[])])
              for name, source in (('Start', 'first'), ('Other', 'second'))]
    receipt.write_text(json.dumps(dict(classes=owners)))
    path = 'Assets/Game/Scripts/SourcePackage/Generated/Modules/M.cs'
    writes = {path: ('x = /* source-function:method@40 */ ((dynamic)new HostFunction(0, (dynamic r1, object[] a2, HostFunction f3) => {\n'
                     'work();\n}, true));\n').encode()}
    kept = native_fields.emit(writes, tmp_path, dict(namespace='Ns', valueAdapter='Values', targetClass='Host'), 'first')
    assert [entry['className'] for entry in kept['classes']] == ['Start']
    assert native_methods.lower(writes, kept['classes']) == 1
    assert 'NativeMethodForwards.Start_go(r1, a2)' in writes[path].decode()
    assert 'Components.Other' not in writes[native_fields.GLUE].decode()

    # A start-up script packed into one file with the engine: classes outside the script's own bytes are not in the host.
    receipt.write_text(json.dumps(dict(classes=[owners[0], dict(owners[0], className='Engine', methods=[
        dict(owners[0]['methods'][0], className='Engine', start=900, marker=900)])])))
    packed = native_fields.source_owners(tmp_path, 'first', [30, 200])
    assert [entry['className'] for entry in packed['classes']] == ['Start']


RUNTIME = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"list-uuid","RowList");
var a=cc._decorator,r=a.ccclass,s=a.property,R=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.size=3,t.rows=new Map(),t}return t(i,e),i.prototype.reset=function(){this.rows=null,this.pending=this.size},n([s(cc.Integer)],i.prototype,"size",void 0),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_runtime_fields_of_any_value_are_held_as_source_values(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(RUNTIME)
    snapshots = [snapshot('p#1/components/0', 'list-uuid', [dict(kind='float', name='size', value=4)])]
    frames, rows = class_shapes.scan(path)
    plan = class_shapes.native_plan(class_shapes.Analysis(frames, rows, snapshots))
    assert [entry['script'] for entry in plan] == ['RowList']
    fields = {f['name']: f for f in plan[0]['fields']}
    # The serialized field keeps its type; fields only the runtime sets hold any source value.
    assert fields['size']['storage'] == 'double' and fields['size']['serialized']
    assert fields['rows']['storage'] == 'object' and fields['pending']['storage'] == 'object'
    prepared = carriers.prepare(snapshots, 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out', native=plan)
    script = (tmp_path / 'out/static-field-scripts/RowList.cs').read_text()
    assert '[System.NonSerialized] public object rows;' in script and 'public double size = 3.0d;' in script
    carriers.emit(dict(staticFieldScripts=prepared['scripts'], nativeClassOwners=prepared['nativeOwners']), tmp_path / 'out', 'unity', tmp_path)
    writes = {}
    native_fields.emit(writes, tmp_path, dict(namespace='Ns', valueAdapter='Values', targetClass='Host'))
    glue = writes[native_fields.GLUE].decode()
    assert 'Value<Components.RowList>(k, "rows", c => c.rows, (c, v) => c.rows = v);' in glue
    # Before its constructor runs the source object holds undefined, so the component starts there too.
    assert 'Reset = c => write((T)c, V.Undefined)' in glue and 'slot.Reset?.Invoke(native);' in glue


def test_field_storage_rule():
    own = class_shapes.ownable
    assert own(dict(status='typed', type='number', serialized=True)) == 'double'
    # Any other component, a source script's included, is the Unity component the import binds to it.
    assert own(dict(status='typed', type='component:ItemList@123', serialized=True)) == 'UnityEngine.Component'
    assert own(dict(status='typed', type='component:cc.Label', serialized=True)) == 'UnityEngine.UI.Graphic'
    # A runtime field holds any source value; serialized data needs a type the component has.
    assert own(dict(status='untyped', type=None, serialized=False)) == 'object'
    assert own(dict(status='typed', type='array:Node', serialized=True)) is None
    assert own(dict(status='typed_open_writes', type='number', serialized=True)) is None


def test_planned_class_constructor_becomes_the_component_construct(tmp_path):
    from grea.recovery.code.js import native_methods
    path = tmp_path / 'game.js'
    path.write_text(RUNTIME)
    snapshots = [snapshot('p#1/components/0', 'list-uuid', [dict(kind='float', name='size', value=4)])]
    frames, rows = class_shapes.scan(path)
    analysis = class_shapes.Analysis(frames, rows, snapshots)
    plan = class_shapes.native_plan(analysis)
    native_methods.convert(path, plan, rows, analysis.chain)
    construct = next(m for m in plan[0]['nativeMethods'] if m['kind'] == 'constructor')
    assert construct['name'] == '__construct' and 'this.rows = SourceServices.Current.New(' in construct['body']
    script = carriers.native_component_script(plan[0])
    assert 'public void __construct()' in script and 'public void reset()' in script


HIERARCHY = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"cell-uuid","Cell");
var a=cc._decorator,r=a.ccclass,s=a.property,C=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.count=0,t}return t(i,e),i.prototype.run=function(){this.tick(),this.step(),this.count=4},i.prototype.tick=function(){this.count=1},i.prototype.step=function(){this.count=3},i.prototype.far=function(e){return delete this.mark,e},n([s(cc.Integer)],i.prototype,"count",void 0),n([r],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"up-uuid","Up");
var b=cc._decorator,u=b.ccclass,U=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.tick=function(){e.prototype.tick.call(this),this.count=2},n([u],i)}(C);
cc._RF.pop();
cc._RF.push({exports:{}},"down-uuid","Down");
var d=cc._decorator,w=d.ccclass,D=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.rest=function(){this.count=0;return e.prototype.far.call(this,"x")},n([w],i)}(C);
cc._RF.pop();
"""


def test_subclass_components_derive_from_their_base_component(tmp_path):
    import shutil, subprocess, tempfile
    from pathlib import Path
    from grea.recovery.code.js import native_methods
    path = tmp_path / 'game.js'
    path.write_text(HIERARCHY)
    snapshots = [snapshot('p#1/components/0', 'up-uuid', [dict(kind='float', name='count', value=5)]),
                 snapshot('p#2/components/0', 'down-uuid', [dict(kind='float', name='count', value=6)])]
    frames, rows = class_shapes.scan(path)
    analysis = class_shapes.Analysis(frames, rows, snapshots)
    plan = class_shapes.native_plan(analysis)
    by = {e['className']: e for e in plan}
    # The base has no instance of its own and still gets the component the subclasses derive from.
    assert set(by) == {'Cell', 'Up', 'Down'} and by['Up']['base'] == 'Cell' and by['Up']['inherited'] == ['count']
    native_methods.convert(path, plan, rows, analysis.chain)
    run = next(m for m in by['Cell']['nativeMethods'] if m['name'] == 'run')
    # A subclass overrides tick, so the base calls it through the source object; step stays a direct call.
    assert 'SourceServices.Current.Call(SourceNodes.Current.Self(this), "tick", new object[] {  });' in run['body']
    assert 'this.step();' in run['body']
    prepared = carriers.prepare(snapshots, 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out', native=plan)
    out = tmp_path / 'out/static-field-scripts'
    cell, up = (out / 'Cell.cs').read_text(), (out / 'Up.cs').read_text()
    assert 'public class Cell : MonoBehaviour' in cell and 'public double count' in cell
    assert 'public sealed class Up : Cell' in up and 'count;' not in up.split('class Up')[1].split('public new void tick')[0]
    assert 'public new void tick()' in up
    # A super call to a converted base member is C#'s base; to a member the base keeps in the host, its prototype's.
    assert 'base.tick();' in up
    down = (out / 'Down.cs').read_text()
    assert ('SourceServices.Current.Invoke(SourceServices.Current.Method(SourceServices.Current.Member('
            'SourceNodes.Current.BasePrototype("down-uuid"), "far"), "call"), new object[] { SourceNodes.Current.Self(this), "x" })') in down
    assert {o['className'] for o in prepared['nativeOwners']} == {'Cell', 'Up', 'Down'}
    dotnet = shutil.which('dotnet')
    if dotnet:
        build = Path(tempfile.mkdtemp(dir=tmp_path))
        for name in ('Cell.cs', 'Up.cs', 'Down.cs'):
            (build / name).write_text((out / name).read_text())
        (build / 'Nodes.cs').write_text(native_methods.nodes_script('Grea.Presentation.Components'))
        (build / 'Services.cs').write_text(native_methods.services_script('Grea.Presentation.Components', prepared['nativeOwners']))
        (build / 'Stubs.cs').write_text(
            'namespace UnityEngine { public class Object {} public class Component : Object { public GameObject gameObject; } '
            'public class Behaviour : Component {} public class MonoBehaviour : Behaviour {} public class GameObject : Object {} }'
            'namespace UnityEngine.UI { public class Graphic : UnityEngine.MonoBehaviour {} }')
        (build / 'Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Library</OutputType>'
                                            '<TargetFramework>net8.0</TargetFramework><Nullable>disable</Nullable></PropertyGroup></Project>')
        (build / 'NuGet.Config').write_text('<configuration><packageSources><clear /></packageSources></configuration>')
        result = subprocess.run([dotnet, 'build', str(build / 'Probe.csproj'), '--property:RestoreConfigFile=' + str(build / 'NuGet.Config')],
                                capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stdout[-3000:]


def test_work_packages_list_converted_remaining_and_why_classes_stay(tmp_path):
    from grea.recovery.code.js import native_work
    path = tmp_path / 'game.js'
    path.write_text(SOURCE)
    snapshots = [snapshot('p#1/components/0', 'sound-uuid', [dict(kind='float', name='volume', value=0.8)]),
                 snapshot('p#5/components/0', 'cache-uuid', [])]
    frames, rows = class_shapes.scan(path)
    analysis = class_shapes.Analysis(frames, rows, snapshots)
    plan = class_shapes.native_plan(analysis)
    gaps = class_shapes.native_gaps(analysis, plan)
    owners = dict(classes=[dict(script='ClickSound', className='ClickSound', uuid='sound-uuid', type='Components.ClickSound',
                                path='C/ClickSound.cs', instances=1, fields=[dict(name='volume', storage='double', serialized=True)],
                                methods=[dict(name='play', kind='method')],
                                hostMethods=[dict(name='stop', kind='method', unresolved='closure')])],
                  excluded=[dict(script='Odd', uuid='odd-uuid', instances=2, reasons=[dict(kind='field_without_storage', field='rows')])])
    tasks = [dict(taskId='M1', sourceId='p:game.js#ClickSound@10'), dict(taskId='M2', sourceId='p:game.js#Odd@90')]
    out = native_work.packages(owners, tasks)
    sound = next(r for r in out if r['script'] == 'ClickSound')
    assert sound['status'] == 'partial' and sound['remaining'] == [dict(name='stop', kind='method', reason='closure')]
    assert sound['taskIds'] == ['M1'] and next(r for r in out if r['script'] == 'Odd')['taskIds'] == ['M2']
    (tmp_path / native_work.OWNERS).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / native_work.OWNERS).write_text(json.dumps(owners))
    assert native_work.write(tmp_path) == native_work.REPORT
    summary = json.loads((tmp_path / native_work.REPORT).read_text())['summary']
    assert summary['partial'] == 1 and summary['host'] == 1 and summary['hostReasons'] == {'field_without_storage': 1}
    # A class that left the host, and one fully converted that something outside still reaches.
    owners['classes'] += [dict(script='Quiet', className='Quiet', uuid='q', type='C.Quiet', path='C/Quiet.cs', instances=1,
                               fields=[], methods=[dict(name='onLoad', kind='method')], hostMethods=[], exit=True),
                          dict(script='Loud', className='Loud', uuid='l', type='C.Loud', path='C/Loud.cs', instances=1, fields=[],
                               methods=[dict(name='ring', kind='method')], hostMethods=[], exit=False,
                               exitBlocked='referenced outside the class: ring', sourceSha256='ab' * 32,
                               exitReferences=[dict(name='ring', at=90)])]
    out = {r['script']: r for r in native_work.packages(owners, tasks)}
    assert out['Quiet']['status'] == 'exited' and out['Loud']['status'] == 'complete'
    assert out['Loud']['exitBlocked'] == 'referenced outside the class: ring'
    # Where the reference is: a byte offset in the recovered source.
    assert out['Loud']['exitReferences'] == [dict(name='ring', at=90)]
    assert out['Loud']['source'] == 'SourceRecovery/Code/Source/' + 'ab' * 6 + '/Source.js'
    (tmp_path / native_work.OWNERS).write_text(json.dumps(owners))
    native_work.write(tmp_path)
    summary = json.loads((tmp_path / native_work.REPORT).read_text())['summary']
    assert summary['exited'] == 1 and summary['exitBlocked'] == {'referenced outside the class': 1}
    # The plan gaps of a real analysis carry the same shape.
    assert all({'script', 'uuid', 'instances', 'reasons'} <= set(g) for g in gaps)


def test_a_base_some_class_outside_the_plan_extends_keeps_its_fields_in_the_host():
    class Stub:
        rows = [dict(id='base'), dict(id='owned'), dict(id='other'), dict(id='leaf')]
        parents = dict(owned=['base'], other=['base'], leaf=[])

        def chain(self, row):
            return [row['id'], *self.parents.get(row['id'], [])]
    # `other` has no component: instances of it would reach the base's converted constructor without one.
    assert class_shapes.extended_by_unowned(Stub(), {'base', 'owned', 'leaf'}) == {'base'}
    assert class_shapes.extended_by_unowned(Stub(), {'base', 'owned', 'other', 'leaf'}) == set()


HYBRID = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"bag-uuid","Bag");
var a=cc._decorator,r=a.ccclass,s=a.property,B=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.items=[],t.label=null,t.onClick=null,t.spare=null,t}return t(i,e),i.prototype.count=function(){return this.items.length},i.prototype.onClick=function(){},n([s([cc.Node])],i.prototype,"items",void 0),n([s(cc.Label)],i.prototype,"label",void 0),n([s(cc.Component.EventHandler)],i.prototype,"onClick",void 0),n([s],i.prototype,"spare",void 0),n([r],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"mix-uuid","Mix");
var c=cc._decorator,d=c.ccclass,f=c.property,M=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.data=null,t}return t(i,e),n([f],i.prototype,"data",void 0),n([d],i)}(cc.Component);
cc._RF.pop();
"""


def test_fields_a_component_cannot_type_stay_on_the_source_object(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(HYBRID)
    handler = dict(kind='object', name='onClick', value={'handler': {'kind': 'string', 'value': 'tap'}})
    snapshots = [snapshot('p#1/components/0', 'bag-uuid', [dict(kind='array', name='items', value=[dict(kind='node_ref', value='p#7')]),
                                                          dict(kind='component_ref', name='label', value='p#8'), handler]),
                 snapshot('p#2/components/0', 'bag-uuid', [dict(kind='array', name='items', value=[dict(kind='node_ref', value='p#9')]),
                                                          dict(kind='null', name='label', value=None), handler]),
                 # Two instances storing `data` differently: no single member holds both.
                 snapshot('p#3/components/0', 'mix-uuid', [dict(kind='float', name='data', value=1)]),
                 snapshot('p#4/components/0', 'mix-uuid', [dict(kind='object', name='data', value={})])]
    frames, rows = class_shapes.scan(path)
    analysis = class_shapes.Analysis(frames, rows, snapshots)
    plan = class_shapes.native_plan(analysis)
    assert [entry['script'] for entry in plan] == ['Bag']
    fields = {f['name']: f for f in plan[0]['fields']}
    # Stored as the carrier would store each one; a field no instance serializes needs no member at all.
    assert fields['items']['storage'] == 'source' and fields['items']['carrier'] == ['UnityEngine.Object[]', '']
    assert fields['items']['csName'] == '__source_items'
    assert fields['onClick']['storage'] == 'source' and fields['onClick']['carrier'] == ['string', 'snapshot-json']
    assert fields['spare']['storage'] == 'source' and fields['spare']['carrier'] is None
    assert fields['label']['storage'] == 'UnityEngine.UI.Graphic'
    gaps = class_shapes.native_gaps(analysis, plan)
    assert [(g['script'], g['reasons'][0]['kind'], g['reasons'][0]['field']) for g in gaps] == [('Mix', 'field_without_storage', 'data')]
    prepared = carriers.prepare(snapshots, 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out', native=plan)
    spec = prepared['bindings']['p#1/components/0']
    assert spec['nativeOwner'] and [(f['sourceFieldName'], f['fieldName'], f['storageType']) for f in spec['fields']] == [
        ('items', '__source_items', 'UnityEngine.Object[]'), ('label', 'label', 'UnityEngine.Object'),
        ('onClick', '__source_onClick', 'string')]
    script = (tmp_path / 'out/static-field-scripts/Bag.cs').read_text()
    assert 'public UnityEngine.Object[] __source_items;' in script and 'public string __source_onClick;' in script
    assert not any(line.strip().startswith('public') and line.rstrip(';').endswith((' spare', ' items', ' onClick'))
                   for line in script.splitlines())
    carriers.emit(dict(staticFieldScripts=prepared['scripts'], nativeClassOwners=prepared['nativeOwners']), tmp_path / 'out', 'unity', tmp_path)
    writes = {}
    native_fields.emit(writes, tmp_path, dict(namespace='Ns', valueAdapter='Values', targetClass='Host'))
    glue = writes[native_fields.GLUE].decode()
    # Only the label has a slot; the scene restores the rest onto the source object, which keeps them.
    assert '(k, "label",' in glue and '(k, "items",' not in glue and '(k, "onClick",' not in glue
    entry = class_shapes.export_plan({'d': path}, snapshots)[0]
    count = next(m for m in entry['nativeMethods'] if m['name'] == 'count')
    assert 'SourceServices.Current.Member(SourceNodes.Current.Self(this), "items")' in count['body']


def test_a_class_only_code_adds_still_gets_its_component(tmp_path):
    path, snapshots, _ = analysis(tmp_path)
    # No scene or Prefab serializes a Caption; the game adds it with addComponent.
    snapshots = [s for s in snapshots if s['sourceType'] != 'label-uuid']
    frames, rows = class_shapes.scan(path)
    plan = class_shapes.native_plan(class_shapes.Analysis(frames, rows, snapshots))
    caption = next(e for e in plan if e['script'] == 'Caption')
    assert caption['instances'] == 0
    prepared = carriers.prepare(snapshots, 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out', native=plan)
    assert (tmp_path / 'out/static-field-scripts/Caption.cs').is_file()
    owners = {o['className']: o for o in prepared['nativeOwners']}
    assert owners['Caption']['instances'] == 0 and owners['Caption']['state'] == 'native'


PLAIN = """var n=function(e,t,i,o){return t},t=function(a,b){};
var P=function(){function e(){this.total=0}return e.prototype.add=function(e){this.total=this.total+e;this.twice(e);return this.twice(e)},e.prototype.twice=function(e){return e*2},e.prototype.wait=function(){var t=this;return new Promise(function(e){t.done=e})},e}();
cc._RF.push({exports:{}},"sound-uuid","ClickSound");
var a=cc._decorator,r=a.ccclass,S=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_plain_class_methods_become_static_methods_on_the_source_object(tmp_path):
    from grea.recovery.code.js import native_methods
    path = tmp_path / 'game.js'
    path.write_text(PLAIN)
    entries = class_shapes.export_plan({'d': path}, [])
    record = next(e for e in entries if e.get('record'))
    assert record['className'].startswith('Plain_P_') and record['uuid'] is None
    methods = {m['name']: m for m in record['nativeMethods']}
    # Fields stay on the source object; the class's own converted methods are static calls with it.
    assert 'SourceServices.Current.Member(__source, "total")' in methods['add']['body']
    assert methods['add']['body'].count('twice(__source, ') == 2
    assert not any(re.search(r'\bthis\b', m['body']) for m in record['nativeMethods'])
    script = native_methods.record_script('Ns', record)
    assert f'public static class {record["className"]}' in script and 'public static double add(object __source, object e)' in script
    prepared = carriers.prepare([], 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out', native=entries)
    owner = next(o for o in prepared['nativeOwners'] if o.get('kind') == 'record')
    assert owner['path'] == carriers.NATIVE_PREFIX + 'Records/' + record['className'] + '.cs' and owner['state'] == 'record'
    glue = native_methods.glue([owner], 'Components')
    assert any(f'Components.{record["className"]}.twice(self, V.ToNumber(Arg(args, 0)))' in line for line in glue)
    # The constructor's field writes: a static method on the source object, which the host constructor forwards to.
    assert '// Source constructor ' in script and 'public static void __construct(object __source)' in script
    assert any(f'{record["className"]}___construct_init = (self, args) => {{ Components.{record["className"]}.__construct(self); ' in line
               for line in glue)
    assert not any('Lifecycle(' in line for line in glue)
    # Module code may call a plain class's methods while the package loads: its forwards are set before the
    # package runs, with the services, not when the first component attaches.
    carriers.emit(dict(staticFieldScripts=prepared['scripts'], nativeClassOwners=prepared['nativeOwners']), tmp_path / 'out', 'unity', tmp_path)
    writes = {}
    native_fields.emit(writes, tmp_path, dict(namespace='Ns', valueAdapter='Values', targetClass='Host'))
    text = writes[native_fields.GLUE].decode()
    prepare = text.split('internal static void Prepare()')[1].split('internal static void Install(')[0]
    assert f'Components.{record["className"]}.twice(self, ' in prepare and 'SourceNodes.Current = new HostNodes();' in prepare
    assert f'Components.{record["className"]}.twice(self, ' not in text.split('internal static void Install(')[1]
    assert 'static partial void PrepareNativeFields() => NativeFieldOwners.Prepare();' in text
    lifecycle = (Path(native_fields.__file__).parents[2] / 'targets/SourceSceneLifecycle.cs').read_text()
    install = lifecycle.split('internal static void Install(Profile runtime')[1].split('\n        }\n')[0]
    assert install.rstrip().endswith('PrepareNativeFields();')


INHERIT = """var n=function(e,t,i,o){return t},t=function(a,b){};
var A=function(){function e(){this.v=1}return e.prototype.run=function(){return this.step()+this.bonus()},e.prototype.step=function(){return this.v},e.prototype.bonus=function(){return this.v*2},e}();
var B=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.step=function(){return e.prototype.step.call(this)+10},i}(A);
cc._RF.push({exports:{}},"sound-uuid","ClickSound");
var a=cc._decorator,r=a.ccclass,S=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_plain_classes_in_a_chain_keep_overridden_calls_on_the_source_object(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(INHERIT)
    records = {e['className'].split('_')[1]: e for e in class_shapes.export_plan({'d': path}, []) if e.get('record')}
    run = next(m for m in records['A']['nativeMethods'] if m['name'] == 'run')
    # B redefines step: A's run asks the source object; bonus is A's own and stays a static call.
    assert 'SourceServices.Current.Call(__source, "step"' in run['body'] and 'bonus(__source)' in run['body']
    # The base's step converted: B's base call is A's static method with the same source object.
    # B's constructor only calls its base with `arguments`: it stays in the host.
    assert [(h['name'], h['kind']) for h in records['B']['hostMethods']] == [('__construct', 'init')]
    # A's constructor writes its field on the source object.
    init = next(m for m in records['A']['nativeMethods'] if m['kind'] == 'init')
    assert 'SourceServices.Current.Set(__source, "v", (object)1.0, ' in init['body']
    step = next(m for m in records['B']['nativeMethods'] if m['name'] == 'step')
    assert f'{records["A"]["className"]}.step(__source)' in step['body']


def test_a_second_copy_of_the_same_plain_classes_stays_with_the_source_runtime(tmp_path):
    # A mini game's open data context ships its own copy of the engine and helpers.
    game, copy, gaps = tmp_path / 'game.js', tmp_path / 'context.js', []
    game.write_text(INHERIT)
    copy.write_text(INHERIT.replace('sound-uuid', 'other-uuid').replace('this.v=1', 'this.v=2'))
    entries = class_shapes.export_plan({'a': copy, 'b': game}, [], gaps)
    records = [e for e in entries if e.get('record')]
    assert len({e['className'] for e in records}) == len(records) == 2 and len({e['sourceSha256'] for e in records}) == 1
    reason, = [r for g in gaps for r in g['reasons'] if r['kind'] == 'source_not_converted']
    assert 'declares the same plain classes' in reason['message']
    prepared = carriers.prepare([], 'unity', 'Grea.StaticFields.Nx', tmp_path / 'out', native=entries)
    carriers.emit(dict(staticFieldScripts=prepared['scripts'], nativeClassOwners=prepared['nativeOwners']),
                  tmp_path / 'out', 'unity', tmp_path / 'project')


def test_methods_that_instances_replace_are_called_through_the_source_object(tmp_path):
    path = tmp_path / 'game.js'
    # A task class calls its own done hook; a caller replaces that hook on one instance. JavaScript runs the
    # instance's function, so the converted run must not call A's own done directly. step is never replaced.
    path.write_text(INHERIT.replace('return e.prototype.run=function(){return this.step()+this.bonus()}',
                                    'return e.prototype.run=function(){return this.step()+this.done(1)},e.prototype.done=function(x){return x}')
                    + 'var k=new A();k.done=function(x){return x*3};')
    records = {e['className'].split('_')[1]: e for e in class_shapes.export_plan({'d': path}, []) if e.get('record')}
    run = next(m for m in records['A']['nativeMethods'] if m['name'] == 'run')
    assert 'SourceServices.Current.Call(__source, "done"' in run['body'], run['body']
    assert 'done(__source' not in run['body']


def test_a_plain_base_call_to_a_host_method_still_needs_the_class_identity(tmp_path):
    path = tmp_path / 'game.js'
    # A's step stays in the host (it deletes a member of its own), so B has no static method to call.
    path.write_text(INHERIT.replace('e.prototype.step=function(){return this.v}', 'e.prototype.step=function(){return delete this.v}'))
    records = {e['className'].split('_')[1]: e for e in class_shapes.export_plan({'d': path}, []) if e.get('record')}
    assert [h['name'] for h in records['A']['hostMethods']] == ['step']
    assert [(h['name'], h['unresolved']) for h in records['B']['hostMethods'] if h['kind'] == 'method'] == [('step', 'super call without the class identity')]


def test_a_super_call_named_like_a_member_of_every_object(tmp_path):
    path = tmp_path / 'game.js'
    # No base declares toString; the name must not find the one JavaScript gives every object.
    path.write_text(INHERIT.replace('i.prototype.step=function(){return e.prototype.step.call(this)+10}',
                                    'i.prototype.toString=function(){return e.prototype.toString.call(this)+"!"}'))
    records = {e['className'].split('_')[1]: e for e in class_shapes.export_plan({'d': path}, []) if e.get('record')}
    assert set(records) == {'A', 'B'}


def test_a_plain_class_takes_the_one_name_the_program_stores_it_under(tmp_path):
    path = tmp_path / 'game.js'
    # One property name: the class's name. A second class stored under two names keeps its temporary name.
    path.write_text(PLAIN + 'var Q=function(){function e(){}return e.prototype.ping=function(e){return e+1},e}();'
                    'ns.Totals=P;ns.Pinger=Q;ns.Other=Q;')
    records = sorted(e['className'] for e in class_shapes.export_plan({'d': path}, []) if e.get('record'))
    assert 'Totals' in records and any(name.startswith('Plain_Q_') for name in records)


DECORATED = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"tap-uuid","Tapper");
var a=cc._decorator,r=a.ccclass,g=function(){return function(){}},T=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.count=0,t}return t(i,e),i.prototype.tap=function(){this.count=this.count+1},n([g()],i.prototype,"tap",null),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_a_decorated_method_is_a_method_not_a_field(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(DECORATED)
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'Tapper')
    # The decorator wraps the prototype's function, which then forwards to the component.
    assert [f['name'] for f in entry['fields']] == ['count']
    assert [m['name'] for m in entry['nativeMethods'] if m['kind'] == 'method'] == ['tap'] and not entry['hostMethods']


GAP = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"a-uuid","Top");
var a=cc._decorator,r=a.ccclass,A=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.size=1,t}return t(i,e),i.prototype.grow=function(){this.size=this.size+1},n([r],i)}(cc.Component);
cc._RF.pop();
var M=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.kind=new Map(),t}return t(i,e),i}(A);
cc._RF.push({exports:{}},"c-uuid","Leaf");
var C=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.tap=function(){},n([r],i)}(M);
cc._RF.pop();
"""


def test_a_base_whose_planned_subclass_does_not_derive_from_it_keeps_its_members_in_the_host(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(GAP)
    entries = {e['className']: e for e in class_shapes.export_plan({'d': path}, [])}
    # Leaf's chain runs through an unregistered class, so Leaf's component cannot derive from Top's: Top's converted
    # constructor would cast a Leaf component to Top.
    if 'Leaf' in entries and 'Top' in entries and entries['Leaf'].get('base') != 'Top':
        assert not entries['Top']['nativeMethods']
        assert {h['unresolved'] for h in entries['Top']['hostMethods']} == {'class is a base of another class'}


ABOVE = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"top-uuid","Top");
var a=cc._decorator,r=a.ccclass,A=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.size=1,t}return t(i,e),i.prototype.grow=function(){this.size=this.size+1},n([r],i)}(cc.Component);
cc._RF.pop();
var X=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.odd=function(){},i}(A);
cc._RF.push({exports:{}},"mid-uuid","Mid");
var M=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.mid=function(){this.size=2},n([r],i)}(A);
cc._RF.pop();
cc._RF.push({exports:{}},"leaf-uuid","Leaf");
var L=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.tap=function(){e.prototype.mid.call(this)},n([r],i)}(M);
cc._RF.pop();
"""


def test_a_subclass_derives_from_its_planned_parent_above_an_unplanned_class(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(ABOVE)
    entries = {e['className']: e for e in class_shapes.export_plan({'d': path}, []) if not e.get('record')}
    # Top stays out (a class without a component extends it); Mid's component holds Top's fields, and Leaf's
    # component derives from Mid's, so Mid's members convert and Leaf's base call is C#'s base.
    assert 'Top' not in entries and entries['Leaf']['base'] == 'Mid' and entries['Leaf']['inherited'] == ['size']
    assert [m['name'] for m in entries['Mid']['nativeMethods'] if m['kind'] == 'method'] == ['mid'] and not entries['Mid']['hostMethods']
    tap = next(m for m in entries['Leaf']['nativeMethods'] if m['name'] == 'tap')
    assert 'base.mid();' in tap['body']


def test_engine_component_members_a_class_writes_stay_the_engines(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(DECORATED.replace('i.prototype.tap=function(){this.count=this.count+1}',
                                      'i.prototype.tap=function(){this.count=this.count+1;this.enabled=!0}'))
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'Tapper')
    # `this.enabled = true` runs cc.Component's setter on the source object, as in the source.
    assert [f['name'] for f in entry['fields']] == ['count']
    tap = next(m for m in entry['nativeMethods'] if m['name'] == 'tap')
    assert 'SourceServices.Current.Set(SourceNodes.Current.Self(this), "enabled", ' in tap['body']


NODELESS = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"sort-uuid","SortManager");
var a=cc._decorator,r=a.ccclass,S=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.ready=!0,t}var o;return t(i,e),o=i,i.prototype.sort=function(){this.ready=!1},i.getInstance=function(){return o.instance||(o.instance=new o()),o.instance},i.instance=null,o=n([r],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"timer-uuid","Ticker");
var T=function(){function e(){this.value=0}return e.prototype.tick=function(){this.value=this.value+1},e=n([r],e)}();
cc._RF.pop();
cc._RF.push({exports:{}},"bell-uuid","Bell");
var B=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.loud=!1,t}return t(i,e),i.prototype.ring=function(){this.loud=!0},n([r],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"user-uuid","User");
var U=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.count=0,t}return t(i,e),i.prototype.make=function(){return new m.Bell()},n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_classes_constructed_without_a_node_get_no_component(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(NODELESS)
    snapshots = [snapshot('p#1/components/0', 'sort-uuid', [dict(kind='boolean', name='ready', value=True)]),
                 snapshot('p#2/components/0', 'user-uuid', [dict(kind='float', name='count', value=1)])]
    gaps = []
    entries = {e['className']: e for e in class_shapes.export_plan({'d': path}, snapshots, gaps)}
    # `new o()` through an alias of the class, and `new m.Bell()` through another module's export: no node, no
    # component. A registered class that derives from no engine class is a plain class, named by its script.
    assert 'SortManager' not in entries and 'Bell' not in entries and 'User' in entries
    assert entries['Ticker'].get('record') and [m['name'] for m in entries['Ticker']['nativeMethods'] if m['kind'] == 'method'] == ['tick']
    sort = next(g for g in gaps if g['script'] == 'SortManager')
    assert sort['reasons'][0]['kind'] == 'constructed_without_a_node'
    assert sort['reasons'][0]['at'] == len(NODELESS[:NODELESS.index('new o()')].encode())


HELD_FIELDS = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"panel-uuid","Panel");
var a=cc._decorator,r=a.ccclass,s=a.property,P=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.title=null,t.template=void 0,t.mid=null,t}return t(i,e),i.prototype.show=function(){this.title.active=!0},n([s(cc.Node)],i.prototype,"title",void 0),n([s(cc.Node)],i.prototype,"template",void 0),n([s(cc.Widget)],i.prototype,"mid",void 0),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_fields_a_component_member_cannot_hold_stay_on_the_source_object(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(HELD_FIELDS)
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'Panel')
    fields = {f['name']: f['storage'] for f in entry['fields']}
    # A node set to null is the node member; one set to undefined, and a Widget the import binds no Unity component
    # to, stay where the source keeps them.
    assert fields == {'title': 'UnityEngine.GameObject', 'template': 'source', 'mid': 'source'}


def test_a_class_with_an_instance_its_component_cannot_hold_keeps_its_fields_in_the_host(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(HELD_FIELDS)
    fit = snapshot('p#1/components/0', 'panel-uuid', [dict(kind='node_ref', name='title', value='p#2')])
    # This instance also serializes a field the class does not declare: a carrier would hold it, not the component.
    odd = snapshot('p#3/components/0', 'panel-uuid', [dict(kind='node_ref', name='title', value='p#2'),
                                                       dict(kind='float', name='extra', value=1)])
    assert any(e['className'] == 'Panel' for e in class_shapes.export_plan({'d': path}, [fit]))
    gaps = []
    assert not any(e['className'] == 'Panel' for e in class_shapes.export_plan({'d': path}, [fit, odd], gaps))
    assert any(r['kind'] == 'instance_fields_do_not_fit' for g in gaps if g['script'] == 'Panel' for r in g['reasons'])


UNOWNED_REFERENCE = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"badge-uuid","Badge");
var a=cc._decorator,r=a.ccclass,s=a.property,B=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.count=0,t}return t(i,e),i.prototype.setValue=function(v){this.count=v},n([r],i)}(cc.Label);
cc._RF.pop();
cc._RF.push({exports:{}},"bar-uuid","Bar");
var b=cc._decorator,q=b.ccclass,p=b.property,T=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.coins=null,t.title=null,t}return t(i,e),i.prototype.show=function(){this.coins.setValue(1)},n([p(B)],i.prototype,"coins",void 0),n([p(cc.Label)],i.prototype,"title",void 0),n([q],i)}(cc.Component);
cc._RF.pop();
"""


def test_a_reference_to_a_component_left_in_the_host_stays_on_the_source_object(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(UNOWNED_REFERENCE)
    bar = snapshot('p#1/components/0', 'bar-uuid', [dict(kind='component_ref', name='coins', value='p#2/components/0'),
                                                     dict(kind='component_ref', name='title', value='p#2/components/0')])
    entries = {e['className']: e for e in class_shapes.export_plan({'d': path}, [bar])}
    # Badge extends cc.Label and keeps its fields in the host, so no Unity component of its own exists to bind: the
    # reference stays where the source keeps it. An engine Label is the Unity graphic the import binds.
    assert 'Badge' not in entries or not entries['Badge'].get('fields')
    fields = {f['name']: f['storage'] for f in entries['Bar']['fields']}
    assert fields == {'coins': 'source', 'title': 'UnityEngine.UI.Graphic'}


ASYNC_WRITE = """var n=function(e,t,i,o){return t},t=function(a,b){},o=function(s,a,p,g){return g.call(s)},r=function(s,f){return f.call(s,{})};
cc._RF.push({exports:{}},"house-uuid","House");
var a=cc._decorator,c=a.ccclass,H=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.roomId="",t}return t(i,e),i.prototype.getRoomId=function(){return this.roomId},i.prototype.enter=function(e){return o(this,void 0,void 0,function(){return r(this,function(t){return this.roomId=e,[2]})})},n([c],i)}(cc.Component);
cc._RF.pop();
"""


def test_writes_inside_an_async_body_count_as_the_instances(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(ASYNC_WRITE)
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'House')
    # `__awaiter(this, ..., function () { __generator(this, function (t) { this.roomId = e }) })`: the parameter
    # may be anything (undefined included), so the string initializer does not type the field.
    assert {f['name']: f['storage'] for f in entry['fields']} == {'roomId': 'object'}


SUBSCRIBED = """var n=function(e,t,i,o){return t},t=function(a,b){};
var Z=function(k){return function(p,m,d){var o=p.onLoad;p.onLoad=function(){bus.on(k,this[m],this);o&&o.call(this)};return d}};
cc._RF.push({exports:{}},"hud-uuid","Hud");
var a=cc._decorator,c=a.ccclass,H=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.shown=0,t}return t(i,e),i.prototype.onLoad=function(){this.refresh()},i.prototype.refresh=function(){this.shown=this.shown+1},i.prototype.hide=function(){this.shown=0},n([Z("end")],i.prototype,"refresh",null),n([c],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"bar-uuid","Bar");
var b=cc._decorator,u=b.ccclass,B=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.onLoad=function(){e.prototype.onLoad.call(this),this.hide()},n([u],i)}(H);
cc._RF.pop();
"""


def test_members_a_method_decorator_may_replace_are_called_through_the_prototype(tmp_path):
    from grea.recovery.code.js import native_methods
    path = tmp_path / 'game.js'
    path.write_text(SUBSCRIBED)
    by = {e['className']: e for e in class_shapes.export_plan({'d': path}, [])}
    hud, bar = by['Hud'], by['Bar']
    # The decorator put a subscribing wrapper on the prototype's onLoad: the decorated name and the lifecycle
    # methods are what the prototype may hold instead of the source functions.
    assert hud['replaced'] == ['onLoad', 'refresh'] and 'replaced' not in bar
    body = {m['name']: m['body'] for m in hud['nativeMethods']}
    assert 'SourceServices.Current.Call(SourceNodes.Current.Self(this), "refresh", new object[] {  });' in body['onLoad']
    # The super call reaches the wrapper on the base prototype, not the base component's method.
    sub = next(m['body'] for m in bar['nativeMethods'] if m['name'] == 'onLoad')
    assert 'base.onLoad()' not in sub and 'SourceNodes.Current.BasePrototype("bar-uuid"), "onLoad")' in sub
    owners = [dict(e, methods=e['nativeMethods']) for e in (hud, bar)]
    lines = native_methods.glue(owners, 'Components')
    # The lifecycle calls the wrapper; it subscribes, then runs the forward. An undecorated class keeps the shortcut.
    assert not any('Lifecycle(host, "hud-uuid"' in l for l in lines)
    assert any('Lifecycle(host, "bar-uuid", "onLoad"' in l for l in lines)


def test_a_class_with_a_method_decorator_leaves_the_host_keeping_the_decorated_method(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(DECORATED)
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'Tapper')
    # The decorated method stays on the prototype as a forward, where the decorator wraps it; no call skips it.
    assert entry['exit'] is True and entry['replaced'] == ['tap'] and 'tap' not in entry.get('dispatched', [])


STATICS = """var n=function(e,t,i,o){return t},t=function(a,b){};
!function(){var M=function(){function e(){}return e.add=function(t){this.total=(this.total||0)+t;return this.twice(t)},e.twice=function(t){return t*2},e.total=0,e}();
var D=function(){function e(){}return e.prototype.size=function(){return this.n+1},e.size=function(t){return t+1},e.make=function(){return this.size(2)},e}();
var C=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.size=function(t){return 0},i}(D);}();
cc._RF.push({exports:{}},"sound-uuid","ClickSound");
var a=cc._decorator,r=a.ccclass,S=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_static_methods_of_plain_classes_become_static_methods_taking_the_class(tmp_path):
    from grea.recovery.code.js import native_methods
    path = tmp_path / 'game.js'
    path.write_text(STATICS)
    records = {e['className'].split('_')[1]: e for e in class_shapes.export_plan({'d': path}, []) if e.get('record')}
    # A class of statics only is a plain class too.
    assert 'M' in records
    statics = {m['name']: m for m in records['M']['nativeMethods'] if m['kind'] == 'static'}
    assert set(statics) == {'add', 'twice'} and records['M']['hostMethods'] == []
    add = statics['add']['body']
    # `this` is the class it is called on; a call to another static of the class is a C# call.
    assert 'twice(__source, ' in add and 'SourceServices.Current.Member(__source, "total")' in add
    script = native_methods.record_script('Ns', records['M'])
    assert 'public static class Statics' in script and 'public static double twice(object __source, double t)' in script
    # A static and an instance method of one name: each its own C# method and forward.
    d = records['D']
    kinds = sorted((m['name'], m['kind']) for m in d['nativeMethods'])
    assert kinds == [('__construct', 'init'), ('make', 'static'), ('size', 'method'), ('size', 'static')]
    # C redefines the static size: D's make, possibly run with C, asks the class it is called on.
    make = next(m for m in d['nativeMethods'] if m['name'] == 'make')['body']
    assert 'SourceServices.Current.Call(__source, "size"' in make
    static = next(m for m in d['nativeMethods'] if m['name'] == 'size' and m['kind'] == 'static')
    line = native_methods.forward_line(dict(d, kind='record'), dict(static, className=d['className']), 'Components.' + d['className'])
    assert f'NativeMethodForwards.{d["className"]}_size_static = ' in line and f'Components.{d["className"]}.Statics.size(self, ' in line


INLINE_BASE = """var n=function(e,t,i,o){return t},t=function(a,b){};
var Y=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.go=function(){return this.v+1},i}(function(){function e(){this.v=1}return e.prototype.base=function(){return this.v*2},e}());
cc._RF.push({exports:{}},"sound-uuid","ClickSound");
var a=cc._decorator,r=a.ccclass,S=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_a_base_class_written_in_place_is_resolved_and_both_classes_are_plain(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(INLINE_BASE)
    frames, rows = class_shapes.scan(path)
    sub = next(r for r in rows if r.get('binding') == 'Y')
    inner = next(r for r in rows if r['start'] == sub['base'].get('classStart'))
    assert sub['base']['kind'] == 'class' and [m['name'] for m in inner['methods']] == ['base']
    records = {e['className']: e for e in class_shapes.export_plan({'d': path}, []) if e.get('record')}
    methods = {m['name'] for e in records.values() for m in e['nativeMethods'] if m['kind'] == 'method'}
    assert {'go', 'base'} <= methods


COMPONENT_STATICS = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"mgr-uuid","AudioHub");
var a=cc._decorator,r=a.ccclass,s=a.property,H=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.volume=1,t}return t(i,e),i.prototype.onLoad=function(){i.count=i.count+1},i.bump=function(t){this.count=this.count+t;return this.twice(t)},i.twice=function(t){return t*2},i.poke=function(){return this.node},i.count=0,n([s(cc.Float)],i.prototype,"volume",void 0),n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_static_methods_of_component_classes_become_static_methods_taking_the_class(tmp_path):
    from grea.recovery.code.js import native_methods
    path = tmp_path / 'game.js'
    path.write_text(COMPONENT_STATICS)
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'AudioHub')
    statics = {m['name']: m for m in entry['nativeMethods'] if m['kind'] == 'static'}
    # `this` is the class it is called on; a call to another static of the class is a C# call.
    assert set(statics) == {'bump', 'twice', 'poke'} and entry['hostMethods'] == []
    assert 'twice(__source, ' in statics['bump']['body'] and 'SourceServices.Current.Member(__source, "count")' in statics['bump']['body']
    # `this.node` in a static method is a member of the class, not the component's node.
    assert 'SourceServices.Current.Member(__source, "node")' in statics['poke']['body'] and 'gameObject' not in statics['poke']['body']
    declared = '\n'.join(native_methods.members(entry))
    assert '        public static class Statics' in declared and 'public static double twice(object __source, double t)' in declared
    owner = dict(entry, uuid='mgr-uuid', methods=entry['nativeMethods'])
    records = []
    lines = native_methods.glue([owner], 'Components', records)
    # The forward needs no registered class: it is set before the package runs, as a plain class's.
    assert any('NativeMethodForwards.AudioHub_bump_static = (self, args) => ' in l and 'Components.AudioHub.Statics.bump(self, ' in l for l in records)
    assert not any('_static' in l for l in lines)


DOLLAR = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"pay-uuid","Pay");
var a=cc._decorator,r=a.ccclass,P=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.count=0,t}return t(i,e),i.prototype.$e=function(){this.count=this.count+1},i.prototype.run=function(){this.$e()},i.prototype._Sx=function(){},i.prototype.$x=function(){},n([r],i)}(cc.Component);
cc._RF.pop();
"""


def test_a_dollar_in_a_method_name_is_written_as_S(tmp_path):
    from grea.recovery.code.js import native_methods
    path = tmp_path / 'game.js'
    path.write_text(DOLLAR)
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'Pay')
    converted = {m['name']: m for m in entry['nativeMethods']}
    # `$e` is the C# member _Se, which the class's own call names too.
    assert '$e' in converted and 'this._Se();' in converted['run']['body']
    assert '        public void _Se()' in native_methods.members(entry)
    assert native_methods.forward_name(dict(converted['$e'], className='Pay')) == 'Pay__Se'
    # `$x` would be _Sx, which the class already has: it stays in the host.
    assert [(m['name'], m['unresolved']) for m in entry['hostMethods']] == [('$x', 'member name is not a free C# identifier')]


OPEN_WRITES = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"gift-uuid","GiftBase");
var a=cc._decorator,r=a.ccclass,G=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.goodsId=0,t.passed=0,t.ticks=0,t}return t(i,e),i.prototype.check=function(e){this.passed+=e;this.ticks+=1},n([r],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"week-uuid","WeekGift");
var b=cc._decorator,u=b.ccclass,W=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}return t(i,e),i.prototype.refresh=function(o){this.goodsId=o.goodsIds},n([u],i)}(G);
cc._RF.pop();
"""


def test_fields_written_with_unknown_values_hold_source_values(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(OPEN_WRITES)
    plan = {e['className']: e for e in class_shapes.export_plan({'d': path}, [])}
    storage = {f['name']: f['storage'] for f in plan['GiftBase']['fields']}
    # A subclass's write counts for the base's field; `+=` with an unknown value may concatenate; `+= 1` adds.
    assert storage == {'goodsId': 'object', 'passed': 'object', 'ticks': 'double'}
    assert plan['GiftBase']['hostMethods'] == [] and plan['WeekGift']['hostMethods'] == []


BARE_WRAPPER = """var n=function(e,t,i,o){return t},t=function(a,b){};
cc._RF.push({exports:{}},"clo-uuid","Clover");
var a=cc._decorator,r=a.ccclass,C=function(e){function i(){return null!==e&&e.apply(this,arguments)||this}var s;t(i,e),s=i,i.prototype.play=function(){return s.APPEAR_ANIM},i.APPEAR_ANIM="appear",i=s=n([r],i);}(cc.Component);
cc._RF.pop();
"""


def test_a_wrapper_that_returns_nothing_still_names_its_class(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(BARE_WRAPPER)
    entry = next(e for e in class_shapes.export_plan({'d': path}, []) if e['className'] == 'Clover')
    play = next(m['body'] for m in entry['nativeMethods'] if m['name'] == 'play')
    # `i = s = n([r], i);` ends the wrapper: s is the class, read as the registered source class.
    assert 'SourceServices.Current.Member(SourceNodes.Current.Class("clo-uuid"), "APPEAR_ANIM")' in play


def test_a_class_a_planned_subclass_extends_keeps_its_prototype_in_the_host(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(HIERARCHY.replace('i.prototype.far=function(e){return delete this.mark,e},', ''))
    by = {e['className']: e for e in class_shapes.export_plan({'d': path}, [])}
    assert by['Cell']['hostMethods'] == []
    # Up and Down extend Cell, whose constructor and methods their instances run through Cell's prototype.
    assert by['Cell']['exit'] is False and by['Cell']['exitBlocked'] == 'another class extends it'
