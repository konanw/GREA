import hashlib
import json

import pytest

from grea.recovery.code.js import class_shapes

# Creator 2.4 TypeScript output after minification: decorator helpers are local aliases and the
# class decoration result is often discarded instead of assigned back to the constructor.
SOURCE = """var n=function(e,t,i,o){return t},t=function(a,b){};
var Q=function(){function e(){this.count=0}return e.prototype.add=function(v){this.count+=v},e}();
cc._RF.push({exports:{}},"base-uuid","BaseView");
var a=cc._decorator,r=a.ccclass,s=a.property,Base=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.title=null,t.speed=1,t}return t(i,e),i.prototype.show=function(){this.visible=!0},n([s(cc.Label)],i.prototype,"title",void 0),n([r],i)}(cc.Component);
cc._RF.pop();
cc._RF.push({exports:{}},"shelf-uuid","ShelfView");
var c=cc._decorator,d=c.ccclass,f=c.property,B=Base,Shelf=function(e){function i(){var t=null!==e&&e.apply(this,arguments)||this;return t.slots=[],t.anchor=null,t.pos=new cc.Vec3,t.data=null,t.mode=0,t.items=null,t.label="商品",t}return t(i,e),i.prototype.refresh=function(v){this.data=v;this.mode="x";this.items=new Map},Object.defineProperty(i.prototype,"count",{get:function(){return this.slots.length},enumerable:!1,configurable:!0}),n([f([cc.Node])],i.prototype,"slots",void 0),n([f(cc.Node)],i.prototype,"anchor",void 0),n([f(cc.Vec3)],i.prototype,"pos",void 0),n([d],i)}(B);
cc._RF.pop();
"""
SOURCE_MANIFEST = 'a' * 64


def write(root, path, data):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    return target


def export_root(tmp_path):
    root = tmp_path / 'export'
    raw = SOURCE.encode()
    digest = hashlib.sha256(raw).hexdigest()
    frames = []
    cursor = 0
    while (begin := raw.find(b'cc._RF.push', cursor)) >= 0:
        end = raw.find(b'cc._RF.pop()', begin)
        script = 'BaseView' if not frames else 'ShelfView'
        frames += [dict(operation='begin', sourceOffset=begin, script=script, uuid=script.lower()[:4] + '-uuid'),
                   dict(operation='end', sourceOffset=end)]
        cursor = end + 1
    frames[0]['uuid'], frames[2]['uuid'] = 'base-uuid', 'shelf-uuid'
    files = {
        'SourceRecovery/Code/Source/x/Source.js': raw,
        'Analysis/Code/component-callbacks.json': json.dumps(
            dict(sourceSha256=digest, functions=[], registration=dict(calls=frames))).encode(),
        'Analysis/Code/Drafts/x/csharp-drafts.json': json.dumps(
            dict(sourcePath='SourceRecovery/Code/Source/x/Source.js')).encode(),
        'Analysis/Code/package-csharp-drafts.json': json.dumps(dict(sources=[dict(
            source=dict(sha256=digest), reportPath='Analysis/Code/Drafts/x/csharp-drafts.json')])).encode(),
    }
    for path, data in files.items():
        write(root / 'UnityProject', path, data)
    manifest = dict(sourceManifestSha256=SOURCE_MANIFEST,
                    files=[dict(path=p, sha256=hashlib.sha256(d).hexdigest()) for p, d in files.items()])
    manifest_raw = json.dumps(manifest).encode()
    write(root / 'UnityProject', 'manifest.json', manifest_raw)
    snapshot = lambda sid, script, fields: dict(staticFieldSnapshot=dict(sourceId=sid, sourceType=script, fields=fields))
    write(root, 'Structured/normalize/manifest.json', {})
    write(root, 'Structured/normalize/ir.json', dict(sourceManifestSha256=SOURCE_MANIFEST, components=[
        snapshot('p#1/components/0', 'shelf-uuid', [
            dict(kind='array', name='slots', value=[]), dict(kind='node_ref', name='anchor', value='p#3'),
            dict(kind='object', name='pos', value={}), dict(kind='component_ref', name='title', value='p#4'),
            dict(kind='float', name='speed', value=2), dict(kind='string', name='ghost', value='x')]),
        snapshot('p#2/components/0', 'missing-uuid', [dict(kind='float', name='speed', value=1)]),
        {'sourceId': 'p#5/components/0'},
    ]))
    return root, hashlib.sha256(manifest_raw).hexdigest()


def test_class_shapes_type_fields_from_declarations_instances_and_writes(tmp_path):
    root, expected = export_root(tmp_path)
    result = class_shapes.audit(root, expected, tmp_path / 'shapes', 'fixture purpose')
    out = tmp_path / 'shapes'
    classes = {row['id'].split('@')[0]: row for row in map(json.loads, (out / 'classes.jsonl').open())}
    assert set(classes) == {'module.Q', 'BaseView', 'ShelfView'}
    shelf, base = classes['ShelfView'], classes['BaseView']
    assert shelf['registered'] and base['registered'] and not classes['module.Q']['registered']
    assert shelf['chain'] == [base['id']] and base['base'] == dict(expression='cc.Component', kind='engine')
    assert shelf['serializedInstances'] == 1 and classes['module.Q']['scope'] == 'outside_registration_frames'

    fields = {(row['classId'].split('@')[0], row['field']): row for row in map(json.loads, (out / 'fields.jsonl').open())}
    expect = {
        ('ShelfView', 'slots'): ('typed', 'array:Node'),
        ('ShelfView', 'anchor'): ('typed', 'Node'),
        ('ShelfView', 'pos'): ('typed', 'value:cc.Vec3'),  # a struct serializes as an object
        ('ShelfView', 'label'): ('typed', 'string'),
        ('ShelfView', 'data'): ('untyped', None),  # only a parameter is ever written
        ('ShelfView', 'mode'): ('conflict', None),  # number initializer, string write
        ('ShelfView', 'items'): ('partial', 'builtin:Map'),  # key and value types stay open
        ('BaseView', 'title'): ('typed', 'component:cc.Label'),  # instance of the subclass, declared on the base
        ('BaseView', 'speed'): ('typed', 'number'),
        ('BaseView', 'visible'): ('typed', 'bool'),
        ('module.Q', 'count'): ('typed_open_writes', 'number'),
    }
    assert {key: (fields[key]['status'], fields[key]['type']) for key in expect} == expect
    assert ('ShelfView', 'count') not in fields  # an accessor, not a field
    assert fields['BaseView', 'visible']['origin'] == 'method_assigned'
    sources = {e['source'] for e in fields['BaseView', 'title']['evidence']}
    assert sources == {'property_declaration', 'constructor_initializer', 'serialized_instances'}

    gaps = [json.loads(line) for line in (out / 'gaps.jsonl').open()]
    assert {g['status'] for g in gaps} == {'serialized_field_not_declared', 'instance_without_recovered_class'}
    assert next(g for g in gaps if g['status'] == 'serialized_field_not_declared')['field'] == 'ghost'

    summary = json.loads((out / 'shapes.json').read_bytes())
    assert summary == {k: v for k, v in result.items() if k != 'report'}
    registered = summary['fields']['registered']
    assert registered['total'] == 10 and registered['typed'] == 7 and registered['typedShare'] == 0.7
    assert summary['fields']['all']['total'] == 11
    assert summary['serializedScriptInstances'] == 2 and summary['generation'] == 'none'
    # ShelfView has instances but conflicting, open and untyped fields; BaseView has no instance of its own.
    assert summary['nativeCandidates']['strict'] == dict(classes=0, instances=0, methods=0, scripts=[])
    for name, row in summary['files'].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == row['sha256']


def test_class_shapes_refuse_a_changed_source_or_a_reused_output(tmp_path):
    root, expected = export_root(tmp_path)
    with pytest.raises(ValueError):
        class_shapes.audit(root, expected, root / 'inside', 'purpose')
    with pytest.raises(ValueError):
        class_shapes.audit(root, expected, tmp_path / 'shapes', ' ')
    source = root / 'UnityProject/SourceRecovery/Code/Source/x/Source.js'
    source.write_bytes(source.read_bytes() + b'\n')
    with pytest.raises(ValueError):
        class_shapes.audit(root, expected, tmp_path / 'shapes', 'purpose')


@pytest.mark.parametrize('evidence,expected', [
    ([dict(source='property_declaration', type='component:cc.Label'), dict(source='serialized_instances', type='component')],
     ('typed', 'component:cc.Label')),
    ([dict(source='constructor_initializer', type='number'), dict(source='method_write', type=None)],
     ('typed_open_writes', 'number')),
    ([dict(source='property_declaration', type='component:cc.Label'), dict(source='serialized_instances', type='asset')],
     ('conflict', None)),
    ([dict(source='property_declaration', type='component:cc.Label'),
      dict(source='property_declaration', type='component:cc.Sprite')], ('conflict', None)),
    ([dict(source='serialized_instances', type='array')], ('partial', 'array')),
    ([dict(source='constructor_initializer', type=None)], ('untyped', None)),
])
def test_field_evidence_merges_to_one_type_or_names_why_not(evidence, expected):
    assert class_shapes.resolve(evidence) == expected


MODULES = """window.__require=function t(e,n,r){}({
BaseView:[function(t,e,o){"use strict";cc._RF.push(e,"base-uuid","BaseView");o.default=void 0;
var i=cc._decorator,s=i.ccclass,c=function(t){function e(){return null!==t&&t.apply(this,arguments)||this}return r(e,t),e.prototype.show=function(){this.visible=!0},a([s],e)}(cc.Component);o.default=c,cc._RF.pop();},{}],
HomeView:[function(t,e,o){"use strict";cc._RF.push(e,"home-uuid","HomeView");
var i=t("../base/BaseView"),s=cc._decorator.ccclass,l=function(t){function e(){var e=null!==t&&t.apply(this,arguments)||this;return e.count=0,e}return r(e,t),e.prototype.open=function(){this.show()},a([s],e)}(i.default);o.HomeView=l,cc._RF.pop();},{"../base/BaseView":"BaseView"}],
LostView:[function(t,e,o){"use strict";cc._RF.push(e,"lost-uuid","LostView");
var i=t("../other/Missing"),s=cc._decorator.ccclass,l=function(t){function e(){return null!==t&&t.apply(this,arguments)||this}return r(e,t),e.prototype.hide=function(){this.visible=!1},a([s],e)}(i.default);o.default=l,cc._RF.pop();},{"../other/Missing":"Missing"}]
},{},["HomeView"]);"""


def test_a_base_class_exported_by_another_module_is_found(tmp_path):
    path = tmp_path / 'game.js'
    path.write_text(MODULES)
    frames, rows = class_shapes.scan(path)
    base, home, lost = rows
    assert home['base'] == dict(expression='i.default', kind='class', classStart=base['start'])
    assert lost['base']['kind'] == 'unresolved'
    # LostView may extend BaseView as far as this package tells. No content uses BaseView by itself, so it stays with the
    # source runtime; without LostView both classes convert, HomeView with the methods it inherits.
    plan = lambda text: {e['className'] for e in (path.write_text(text), class_shapes.export_plan({'d': path}, []))[1] if not e.get('record')}
    assert plan(MODULES) == set()
    known = MODULES[:MODULES.index('LostView:[')] + '},{},["HomeView"]);'
    assert plan(known) == {'BaseView', 'HomeView'}


def test_a_base_class_assigned_after_a_comma_is_found(tmp_path):
    # `c = (i.property, function (t) {...}(cc.Component))`: the unused decorator stays in front of the class.
    path = tmp_path / 'game.js'
    path.write_text(MODULES.replace('c=function(t){', 'c=(i.property,function(t){').replace('}(cc.Component);', '}(cc.Component));'))
    base, home, _ = class_shapes.scan(path)[1]
    assert home['base'] == dict(expression='i.default', kind='class', classStart=base['start'])
