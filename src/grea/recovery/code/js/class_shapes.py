"""Recover the shape of every source class and type its fields from independent evidence.

This is the first stage of moving source classes to native C# types: it lists base chains, fields, methods
and statics, then types each field from its property declaration, every serialized Prefab and scene
instance, the constructor initializer and literal writes in the class's own methods. Conflicting evidence is
kept with both sources. Nothing is generated or executed; the typed share decides what can move next.
"""
from collections import Counter, defaultdict
from contextlib import ExitStack
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile

from grea.host.provider_tools import node_executable
from grea.recovery.io import inside, safe, sha, write_json
from grea.recovery.pipeline.handoff_package import script_identity
from .native_metrics import registration_frames
from .source_inventory import Candidate, checked

CALLBACKS = 'Analysis/Code/component-callbacks.json'
DRAFTS = 'Analysis/Code/package-csharp-drafts.json'
# The normalized IR pins each component's serialized field snapshot to the candidate's source manifest.
IR_STAGES = ('Structured/validated-ir', 'Structured/normalize')
SCANNER = Path(__file__).parents[2] / 'sources/class-shapes.cjs'

SCALARS = {'cc.Integer': 'number', 'cc.Float': 'number', 'cc.String': 'string', 'cc.Boolean': 'bool', 'cc.Node': 'Node'}
ASSETS = {'cc.SpriteFrame', 'cc.Prefab', 'cc.AudioClip', 'cc.Texture2D', 'cc.Font', 'cc.BitmapFont', 'cc.TTFFont',
          'cc.Material', 'cc.AnimationClip', 'sp.SkeletonData', 'cc.JsonAsset', 'cc.TextAsset', 'cc.SpriteAtlas',
          'cc.ParticleAsset', 'cc.Asset', 'cc.EffectAsset', 'cc.LabelAtlas', 'cc.TiledMapAsset', 'cc.VideoClip',
          'cc.RenderTexture', 'dragonBones.DragonBonesAsset', 'dragonBones.DragonBonesAtlasAsset'}
# Engine value types serialize as plain objects; they are structs, not components.
VALUE_TYPES = {'cc.Vec2', 'cc.Vec3', 'cc.Vec4', 'cc.Color', 'cc.Size', 'cc.Rect', 'cc.Quat', 'cc.Mat4',
               'cc.Component.EventHandler'}
VALUE_FACTORIES = {'cc.v2': 'cc.Vec2', 'cc.v3': 'cc.Vec3', 'cc.color': 'cc.Color', 'cc.size': 'cc.Size',
                   'cc.rect': 'cc.Rect', 'cc.Vec2': 'cc.Vec2', 'cc.Vec3': 'cc.Vec3', 'cc.Color': 'cc.Color',
                   'cc.Size': 'cc.Size', 'cc.Rect': 'cc.Rect'}
INSTANCE_KINDS = {'float': 'number', 'string': 'string', 'bool': 'bool', 'node_ref': 'Node',
                  'component_ref': 'component', 'asset_ref': 'asset', 'array': 'array', 'object': 'object'}
# Without a detail these name a container or reference whose element or target type is still open.
OPEN = {'array', 'object', 'component', 'asset', 'reference', 'function',
        'builtin:Map', 'builtin:Set', 'builtin:Array', 'builtin:WeakMap'}
STRUCTURED = ('value', 'class')


class Classes:
    """Binding names of recovered classes, used to read declared types that name another source class."""

    def __init__(self, rows):
        self.by_start = {row['start']: row for row in rows}
        bindings = defaultdict(list)
        for row in rows:
            if row.get('binding'):
                bindings[row['binding']].append(row)
        self.by_binding = {name: found[0] for name, found in bindings.items() if len(found) == 1}

    def named(self, expression):
        row = self.by_binding.get(expression or '')
        return row and row['id']


def declared_type(text, classes):
    if not text:
        return None
    if text.endswith('[]'):
        element = declared_type(text[:-2], classes)
        return 'array:' + element if element and element.split(':', 1)[0] not in OPEN else 'array'
    if text == 'array':
        return 'array'
    if text in SCALARS:
        return SCALARS[text]
    if text in ASSETS:
        return 'asset:' + text
    if text in VALUE_TYPES:
        return 'value:' + text
    if text.startswith(('cc.', 'sp.', 'dragonBones.')):
        return 'component:' + text
    target = classes.named(text)
    if target:
        row = classes.by_start[int(target.rsplit('@', 1)[1])]
        return ('component:' if row['registered'] else 'class:') + target
    return 'reference'


def literal_type(value, classes):
    kind, detail = value.get('kind'), value.get('detail')
    if kind in ('number', 'string', 'bool', 'function'):
        return kind
    if kind == 'array':
        return 'array:' + detail if detail in ('number', 'string', 'bool') else 'array'
    if kind == 'object':
        return 'object'
    if kind in ('new', 'call'):
        if detail in VALUE_FACTORIES:
            return 'value:' + VALUE_FACTORIES[detail]
        if kind == 'new' and detail in VALUE_TYPES:
            return 'value:' + detail
        target = classes.named(detail)
        if kind == 'new' and target:
            return 'class:' + target
        if kind == 'new' and detail in ('Map', 'Set', 'Array', 'Date', 'Error', 'WeakMap'):
            return 'builtin:' + detail
        return None
    return None


def resolve(evidence):
    """Merge normalized evidence into one type, an open container, a conflict, or no type.

    A field is typed only when every write the class makes to it has a known type; writes of unknown
    values (parameters, call results) leave it typed_open_writes until value flow is traced.
    """
    values = sorted({e['type'] for e in evidence if e['type']})
    if not values:
        return 'untyped', None
    if 'object' in values and any(v.startswith(STRUCTURED) for v in values):
        values.remove('object')  # a struct or class instance serializes as an object
    kinds = {v.split(':', 1)[0] for v in values}
    if len(kinds) > 1:
        return 'conflict', None
    specific = sorted({v for v in values if ':' in v})
    if len(specific) > 1:
        return 'conflict', None
    chosen = specific[0] if specific else values[0]
    if chosen in OPEN:
        return 'partial', chosen
    if any(e['source'] == 'method_write' and not e['type'] for e in evidence):
        return 'typed_open_writes', chosen
    return 'typed', chosen


def scan(source_path, frames=None):
    """Run the syntax scanner. Without frames it reads them from the cc._RF.push/pop calls itself."""
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    run = subprocess.run([node_executable(), str(SCANNER), str(source_path)],
                         input=json.dumps(dict(frames=frames) if frames is not None else {}),
                         capture_output=True, text=True, timeout=600, env=env)
    if run.returncode:
        raise ValueError('Class shape scan failed: ' + run.stderr[-1500:])
    rows = [json.loads(line) for line in run.stdout.splitlines() if line]
    if frames is None:
        frames = rows.pop(0)['frames']
    return frames, rows


RECEIVERS = Path(__file__).parents[2] / 'sources/component-calls.cjs'


def receiver_rows(rows):
    """What component-receivers.cjs reads of each class row."""
    return [dict(start=r['start'], end=r['end'], binding=r.get('binding'), frame=r.get('frame'), base=r.get('base'),
                 methods=[dict(name=m['name'], kind=m['kind'], start=m['start']) for m in r.get('methods', [])],
                 constructor=dict(start=r['constructor']['start']) if r.get('constructor') else None,
                 statics=[dict(start=s['start']) for s in r.get('statics', []) if 'start' in s],
                 decorated=[dict(name=d['name'], static=d.get('static'), type=d.get('type')) for d in r.get('decorated', [])],
                 members={k: dict(write=v['write']) for k, v in (r.get('members') or {}).items() if v.get('write')})
            for r in rows]


def component_calls(source_path):
    """Calls whose receiver the source proves an instance of a registered component class, keyed by the byte offset
    of the called member's name: ``{offset: {"uuid", "script", "name"}}``. Empty for a source registering no scripts."""
    if b'cc._RF.push' not in Path(source_path).read_bytes():
        return {}
    _, rows = scan(source_path)
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    run = subprocess.run([node_executable(), str(RECEIVERS), str(source_path)], input=json.dumps(dict(rows=receiver_rows(rows))),
                         capture_output=True, text=True, timeout=600, env=env)
    if run.returncode:
        raise ValueError('Component call scan failed: ' + run.stderr[-1500:])
    return {row['at']: dict(uuid=row['uuid'], script=row['script'], name=row['name']) for row in json.loads(run.stdout)}


class Analysis:
    """Typed class shapes for one package source and the serialized instances of its components."""

    def __init__(self, frames, rows, snapshots):
        self.frames, self.rows, self.snapshots = frames, rows, snapshots
        for row in rows:
            frame = row.get('frame')
            # Outside a frame the minified binding is the only name; the byte offset keeps it unique.
            row['id'] = f"{frame['script'] if frame else 'module.' + (row.get('binding') or 'anonymous')}@{row['start']}"
            row['scope'] = 'source_script' if frame else 'outside_registration_frames'
        self.classes = Classes(rows)
        self.gaps, self.fields, self.summaries = [], [], {}
        self.by_id = {row['id']: row for row in rows}
        self._registrations()
        self.behaviour = {row['id']: {m['name'] for m in row['methods']} for row in rows}
        # A decorator on a method (a click throttle, a guard) decorates the prototype's function, not a field.
        self.declared = {row['id']: ({f['name'] for f in row['fields']} |
                                     {d['name'] for d in row['decorated'] if not d['static'] and not d.get('method')})
                         for row in rows}
        self._instances()
        self._type_fields()

    def _registrations(self):
        # Registered component per frame: Creator binds a script UUID to the class decorated with ccclass.
        registered = defaultdict(list)
        in_frame = defaultdict(list)
        for row in self.rows:
            if row.get('frame'):
                in_frame[row['frame']['begin']].append(row)
                if row['registered']:
                    registered[row['frame']['uuid']].append(row)
        self.by_script = {}
        for frame in self.frames:
            found = registered.get(frame['uuid'], [])
            if len(found) == 1:
                self.by_script[script_identity(frame['uuid'])] = found[0]
            elif found:
                self.gaps.append(('ambiguous_registered_class', dict(script=frame['script'], classes=[r['id'] for r in found])))
            elif in_frame[frame['begin']]:
                self.gaps.append(('frame_without_decorated_class',
                                  dict(script=frame['script'], classes=[r['id'] for r in in_frame[frame['begin']]])))
            else:
                self.gaps.append(('frame_without_class_syntax', dict(script=frame['script'])))

    def chain(self, row):
        seen = []
        while row and row['id'] not in seen:
            seen.append(row['id'])
            base = row.get('base') or {}
            row = self.classes.by_start.get(base.get('classStart')) if base.get('kind') == 'class' else None
        return seen

    def declaring(self, row, name):
        for identity in self.chain(row):
            if name in self.declared[identity]:
                return identity
        return None

    def _instances(self):
        # Serialized instances: attribute each field to the class in the chain that declares it.
        self.instance_kinds = defaultdict(Counter)
        self.instances = Counter()
        # The carrier storage each serialized value needs (prefab_static_carriers' field plan), per declaring class
        # and field: a field the component cannot type keeps this storage when every instance agrees on it.
        self.storage_plans = defaultdict(set)
        for component in self.snapshots:
            owner = self.by_script.get(script_identity(component.get('sourceType')))
            if owner is None:
                self.gaps.append(('instance_without_recovered_class',
                                  dict(component=component['sourceId'], sourceType=component.get('sourceType'))))
                continue
            self.instances[owner['id']] += 1
            for field in component['fields']:
                target = self.declaring(owner, field['name'])
                if target is None:
                    self.gaps.append(('serialized_field_not_declared', dict(
                        component=component['sourceId'], owner=owner['id'], field=field['name'], kind=field['kind'])))
                    continue
                self.instance_kinds[target, field['name']][field['kind']] += 1
                self.storage_plans[target, field['name']].add(storage_plan(field))

    def _type_fields(self):
        self.totals = defaultdict(Counter)
        # Writes a subclass makes to a field a base class declares: the base's field holds what they store too.
        inherited_writes = defaultdict(list)
        for row in self.rows:
            for name, use in row['members'].items():
                target = self.declaring(row, name) if use['write'] else None
                if target is not None and target != row['id']:
                    inherited_writes[target, name].extend(use.get('writeKinds', []))
        for row in self.rows:
            lineage = self.chain(row)
            inherited = (set().union(*(self.declared[i] | self.behaviour[i] for i in lineage[1:]))
                         if len(lineage) > 1 else set())
            decorated = {d['name']: d for d in row['decorated'] if not d['static'] and not d.get('method')}
            ctor = {f['name']: f for f in row['fields']}
            written = {name for name, use in row['members'].items() if use['write']}
            # A member a class extending an engine component writes is the engine's when the engine defines it
            # (`this.enabled = true` runs cc.Component's setter): it stays on the source object, not a field.
            engine = ENGINE_COMPONENT_MEMBERS if (self.by_id[lineage[-1]].get('base') or {}).get('kind') == 'engine' else set()
            names = sorted(self.declared[row['id']] | (written - inherited - self.behaviour[row['id']] - engine))
            status_counts = Counter()
            typed = {}
            for name in names:
                evidence = []
                if name in decorated:
                    text = decorated[name]['type']
                    evidence.append(dict(source='property_declaration', value=text,
                                         type=declared_type(text, self.classes)))
                if name in ctor:
                    init = ctor[name]['init']
                    evidence.append(dict(source='constructor_initializer', value=init,
                                         type=literal_type(init, self.classes)))
                for kind, n in sorted(self.instance_kinds.get((row['id'], name), {}).items()):
                    evidence.append(dict(source='serialized_instances', value=kind, instances=n,
                                         type=INSTANCE_KINDS.get(kind)))
                for kind in [*row['members'].get(name, {}).get('writeKinds', []), *sorted(set(inherited_writes[row['id'], name]))]:
                    head, _, detail = kind.partition(':')
                    evidence.append(dict(source='method_write', value=kind,
                                         type=literal_type(dict(kind=head, detail=detail or None), self.classes)))
                status, chosen = resolve(evidence)
                origin = 'declared' if name in decorated or name in ctor else 'method_assigned'
                status_counts[status] += 1
                self.totals[row['scope'], 'registered' if row['registered'] else 'plain'][status] += 1
                self.totals['all', origin][status] += 1
                plans = self.storage_plans.get((row['id'], name), set())
                typed[name] = dict(status=status, type=chosen, origin=origin, serialized=name in decorated,
                                   initial=ctor[name]['init'] if name in ctor else None,
                                   storagePlan=next(iter(plans)) if len(plans) == 1 else None,
                                   # No instance serializes it: the constructor's value is all there is.
                                   unserialized=not plans)
                self.fields.append((row, dict(classId=row['id'], field=name, origin=origin, type=chosen,
                                              evidence=evidence), status))
            base = row.get('base') or {}
            if base.get('kind') == 'unresolved':
                self.gaps.append(('base_class_unresolved', dict(classId=row['id'], base=base.get('expression'))))
            self.summaries[row['id']] = dict(row=row, fields=status_counts, typed=typed, chain=lineage[1:],
                                             instances=self.instances[row['id']])

    def ownable(self, storage):
        """Registered component classes whose own and inherited fields all have a storage, with or without serialized
        instances: a class only code adds (addComponent) gets its component when its source object is built."""
        def clean(identity):
            item = self.summaries.get(identity)
            return (item is not None and (item['row'].get('base') or {}).get('kind') != 'unresolved'
                    and all(storage(f) is not None for f in item['typed'].values()))
        # A class that names a base this analysis could not find may extend any class no content uses by itself. That one
        # stays with the source runtime: converted alone, its methods would find no component on the derived class.
        unknown = any((row.get('base') or {}).get('kind') == 'unresolved' for row in self.rows if row['registered'])
        return [item for identity, item in self.summaries.items()
                if item['row']['registered'] and item['row']['scope'] == 'source_script'
                and (item['instances'] or not unknown)
                and clean(identity) and all(clean(parent) for parent in item['chain'])]

    def candidates(self, allowed, types=None):
        """Component classes with serialized instances whose own and inherited fields are all typed."""
        def clean(identity):
            item = self.summaries.get(identity)
            return (item is not None and set(item['fields']) <= allowed
                    and (item['row'].get('base') or {}).get('kind') != 'unresolved'
                    and (types is None or all(f['type'] in types for f in item['typed'].values())))
        return [item for identity, item in self.summaries.items()
                if item['row']['registered'] and item['row']['scope'] == 'source_script' and item['instances']
                and clean(identity) and all(clean(parent) for parent in item['chain'])]


# Field types a generated component can own today, with their C# storage.
NATIVE_STORAGE = {'number': 'double', 'bool': 'bool', 'string': 'string',
                  # References: a node is its GameObject; an engine component is the Unity component bound to it.
                  'Node': 'UnityEngine.GameObject', 'component:cc.Sprite': 'UnityEngine.UI.Image',
                  'component:cc.Label': 'UnityEngine.UI.Graphic', 'component:cc.RichText': 'UnityEngine.UI.Graphic',
                  'component:cc.Button': 'UnityEngine.UI.Button', 'component:cc.Toggle': 'UnityEngine.UI.Toggle',
                  'component:cc.Animation': 'UnityEngine.Component', 'component:sp.Skeleton': 'UnityEngine.Component',
                  'component:cc.ProgressBar': 'UnityEngine.Component', 'component:cc.ScrollView': 'UnityEngine.Component',
                  'component:cc.Layout': 'UnityEngine.Component',
                  'component:cc.Mask': 'UnityEngine.Component', 'component:cc.EditBox': 'UnityEngine.Component'}
# Engine components the import binds to no Unity component of their own: a reference to one is held as the carrier
# holds it, on the source object.
UNBOUND_ENGINE_COMPONENTS = frozenset({'component:cc.Widget'})
# Field storages that hold a Unity object reference, not a value.
NATIVE_REFERENCES = frozenset(v for k, v in NATIVE_STORAGE.items() if k not in ('number', 'bool', 'string'))
CS_KEYWORDS = set('''abstract as base bool break byte case catch char checked class const continue decimal default
delegate do double else enum event explicit extern false finally fixed float for foreach goto if implicit in int
interface internal is lock long namespace new null object operator out override params private protected public
readonly ref return sbyte sealed short sizeof stackalloc static string struct switch this throw true try typeof
uint ulong unchecked unsafe ushort using virtual void volatile while'''.split())


# Instance members cc.Component itself defines; a subclass writing one reaches the engine's accessor or state.
ENGINE_COMPONENT_MEMBERS = frozenset({'node', 'enabled', 'enabledInHierarchy', 'name', 'uuid', '_enabled', '_name', '_id',
                                      '_objFlags', '_isOnLoadCalled', '__eventTargets', '_scriptAsset', '__scriptAsset',
                                      '__prefab', 'isValid'})
# A field the component cannot type that stays on the source object. The component keeps its serialized value in
# the storage the carrier would have used; the scene restores it onto the source object.
SOURCE_HELD = 'source'


def storage_plan(field):
    """The carrier storage of one serialized value: (C# type, restore mode); None when no carrier field fits."""
    from grea.recovery.prefab.static.prefab_static_carriers import StaticCarrierError, _field_plan
    try:
        plan, _ = _field_plan(field, 0)
    except StaticCarrierError:
        return None
    # A record array needs a generated record type of its own; the component does not declare those.
    return None if plan.get('recordTypeName') else (plan['storageType'], plan.get('mode', ''))


def ownable(field):
    """How a generated component holds a field: its typed storage, or a source value for a runtime field the class
    never serializes; a serialized field it cannot type stays on the source object (``SOURCE_HELD``) when every
    instance stores it the same way; None otherwise."""
    # A typed runtime field the constructor does not initialize is undefined until written: a source value holds that.
    if field['status'] == 'typed' and field['type'] in NATIVE_STORAGE and not field['serialized'] and field.get('initial') is None:
        return 'object'
    # A serialized field the constructor does not initialize (or sets to undefined) is undefined on a component added
    # at runtime, which a typed member cannot hold: it stays on the source object, where the scene restores it.
    undefined = field.get('initial') is None or (field.get('initial') or {}).get('kind') == 'undefined'
    if field['serialized'] and (undefined or field['type'] in UNBOUND_ENGINE_COMPONENTS) and (field.get('storagePlan') or field.get('unserialized')):
        return SOURCE_HELD
    if field['type'] in UNBOUND_ENGINE_COMPONENTS:
        return 'object' if not field['serialized'] else None
    if field['status'] == 'typed' and field['type'] in NATIVE_STORAGE:
        return NATIVE_STORAGE[field['type']]
    # Another component, a source script's included: the Unity component the import binds to it, which the
    # source object reads back as that component.
    if field['status'] == 'typed' and (field['type'] or '').startswith('component:'):
        return 'UnityEngine.Component'
    if not field['serialized']:
        return 'object'
    return SOURCE_HELD if field.get('storagePlan') or field.get('unserialized') else None


def extended_by_unowned(analysis, planned):
    """Planned classes some class outside the plan extends."""
    return {parent for row in analysis.rows if row['id'] not in planned for parent in analysis.chain(row)[1:]} & planned


def nodeless(analysis, row):
    """Why a registered class's instances may have no node, so no component can hold its fields: the program
    constructs it with `new` (``analysis.constructed``: class start to the offset of the first such `new`), or
    nothing in its chain derives from an engine class. None when every instance is a component on a node."""
    at = (getattr(analysis, 'constructed', None) or {}).get(row['start'])
    if at is not None:
        return dict(kind='constructed_without_a_node', at=at)
    root = analysis.by_id.get(analysis.chain(row)[-1]) or row
    if not root.get('base'):
        return dict(kind='not_a_component')
    return None


def snapshotless_engine_subclass(analysis, item):
    """A class no snapshot shows whose chain derives from an engine component other than cc.Component (a Label,
    say): scenes may still hold it, deserialized through the carrier fields of the engine class's own state, which
    a generated component does not declare."""
    root = analysis.by_id.get(analysis.chain(item['row'])[-1]) or item['row']
    base = root.get('base') or {}
    return not item['instances'] and base.get('kind') == 'engine' and base.get('expression') != 'cc.Component'



def constructions(source_path, rows):
    """Class starts the program constructs with `new`, each with the byte offset of the first such `new`."""
    wanted = [dict(start=r['start'], end=r['end'], binding=r.get('binding'), script=(r.get('frame') or {}).get('script'))
              for r in rows]
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    run = subprocess.run([node_executable(), str(CONSTRUCTIONS), str(source_path)], input=json.dumps(dict(rows=wanted)),
                         capture_output=True, text=True, timeout=600, env=env)
    if run.returncode:
        raise ValueError('Class construction scan failed: ' + run.stderr[-1500:])
    return {int(start): at for start, at in json.loads(run.stdout).items()}


def native_plan(analysis):
    """Select component classes whose whole chain has only fields a generated component can own."""
    plan = []
    found = [item for item in analysis.ownable(ownable)
             if nodeless(analysis, item['row']) is None and not snapshotless_engine_subclass(analysis, item)]
    # A base the planned classes extend gets a component too, without instances of its own: the subclass
    # components derive from it, as the source classes do.
    ids = {item['row']['id'] for item in found}
    for item in list(found):
        for parent in item['chain']:
            base = analysis.summaries.get(parent)
            if (parent not in ids and base and base['row']['registered'] and base['row']['scope'] == 'source_script'
                    and nodeless(analysis, base['row']) is None and not snapshotless_engine_subclass(analysis, base)):
                found.append(base)
                ids.add(parent)
    names = Counter(item['row']['frame']['script'] for item in found)
    for item in sorted(found, key=lambda i: i['row']['frame']['script']):
        row = item['row']
        script = row['frame']['script']
        if names[script] > 1 or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', script) or script in CS_KEYWORDS:
            continue
        fields, seen = [], set()
        for identity in reversed(analysis.chain(row)):  # base fields first, as the constructors run
            for name, field in analysis.summaries[identity]['typed'].items():
                if name in seen:
                    continue
                seen.add(name)
                initial = field['initial'] or {}
                storage = ownable(field)
                literal = initial.get('value') if storage not in ('object', SOURCE_HELD) and initial.get('kind') == field['type'] else None
                entry = dict(name=name, csName=('@' + name if name in CS_KEYWORDS else name),
                             storage=storage, kind=field['type'] if storage != 'object' else 'value',
                             serialized=field['serialized'], initial=literal, declaredBy=identity)
                if storage == SOURCE_HELD:
                    # The component member holding the serialized value of a field that stays on the source object.
                    entry.update(csName='__source_' + name, carrier=list(field['storagePlan']) if field.get('storagePlan') else None)
                fields.append(entry)
        if not all(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', f['name']) for f in fields):
            continue
        # An accessor or method of the same name already owns that property on the prototype.
        members = set().union(*(analysis.behaviour[i] for i in analysis.chain(row)))
        # A field staying on the source object shadows a prototype member there, as in the source.
        if any(f['name'] in members for f in fields if f['storage'] != SOURCE_HELD):
            continue
        plan.append(dict(script=script, uuid=row['frame']['uuid'], classId=row['id'], className=script,
                         instances=item['instances'], methods=len(row['methods']), fields=fields))
    from grea.recovery.pipeline.handoff_package import script_identity
    from grea.recovery.prefab.static.prefab_static_carriers import _native_spec
    analysis.unfit, analysis.unbound = {}, {}
    while True:
        ids = {entry['classId'] for entry in plan}
        # A reference to a source component left in the host has no Unity component to bind: it stays on the source
        # object, which the scene restores to that component's source object.
        held = set()
        for entry in plan:
            for f in entry['fields']:
                target = f['kind'][len('component:'):] if f['storage'] == 'UnityEngine.Component' and f['kind'].startswith('component:') else None
                if target not in analysis.by_id or target in ids:
                    continue
                source = analysis.summaries[f['declaredBy']]['typed'][f['name']]
                if source.get('storagePlan') or source.get('unserialized'):
                    f.update(storage=SOURCE_HELD, csName='__source_' + f['name'],
                             carrier=list(source['storagePlan']) if source.get('storagePlan') else None)
                else:
                    held.add(entry['classId'])
                    analysis.unbound.setdefault(entry['classId'], dict(field=f['name'], target=target))
        # Every serialized instance must fit the component: one that does not would get a carrier of its own, while
        # the lifecycle restores it from the component, which has no carrier fields.
        by_identity = {script_identity(entry['uuid']): entry for entry in plan}
        for snapshot in analysis.snapshots or ():
            entry = by_identity.get(script_identity(snapshot.get('sourceType') or ''))
            if entry is not None and entry['classId'] not in analysis.unfit and _native_spec(entry, snapshot.get('fields') or []) is None:
                analysis.unfit[entry['classId']] = snapshot.get('sourceId')
        # A class another class extends without a component of its own keeps its fields on the source object: that
        # subclass's instances have no component for the base's converted constructor and methods to run on.
        kept = [entry for entry in plan if entry['classId'] not in analysis.unfit and entry['classId'] not in held]
        unowned = extended_by_unowned(analysis, {entry['classId'] for entry in kept})
        kept = [entry for entry in kept if entry['classId'] not in unowned]
        if len(kept) == len(plan):
            break
        plan = kept
    # The parent's component, when the parent is planned, is the base; its fields are inherited, not declared again.
    # The parent's own component already holds the fields of any unplanned class above it.
    by_id = {entry['classId']: entry for entry in plan}
    for entry in plan:
        chain = analysis.chain(analysis.by_id[entry['classId']])
        base = by_id.get(chain[1]) if len(chain) > 1 else None
        if base is not None:
            entry['base'] = base['className']
            entry['inherited'] = [f['name'] for f in base['fields']]
    return plan


NAMES = Path(__file__).parents[2] / 'sources/class-names.cjs'
CONSTRUCTIONS = Path(__file__).parents[2] / 'sources/class-constructions.cjs'
# Types the generated component code already names in its namespace.
RESERVED_TYPES = frozenset({'SourceServices', 'ISourceServices', 'SourceNodes', 'ISourceNodes', 'SourceNodeValue',
                            'Constants', 'SourceData', 'NativeMethodForwards', 'MonoBehaviour', 'Component', 'Object'})


def source_names(source_path, rows):
    """Names the program stores each unnamed class under (`X.Name = C`, `{Name: C}`, `var Name = C`): {start: name}
    for classes with exactly one such name."""
    wanted = [dict(start=r['start'], end=r['end'], binding=r['binding']) for r in rows if r.get('binding')]
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    run = subprocess.run([node_executable(), str(NAMES), str(source_path)], input=json.dumps(dict(rows=wanted)),
                         capture_output=True, text=True, timeout=600, env=env)
    if run.returncode:
        raise ValueError('Class name scan failed: ' + run.stderr[-1500:])
    return {int(start): next(iter(counts)) for start, counts in json.loads(run.stdout).items() if len(counts) == 1}


def record_plan(analysis, tables=frozenset(), names=None, taken=frozenset()):
    """Plain classes (no component) whose instance and static methods convert to static C# methods on the source object
    (the class itself for a static method).

    The source object keeps every field, so no field type is needed. A class may extend another plain class or be
    extended: each class's methods convert on their own, the prototype chain still picks the method, and a call to a
    method some subclass redefines goes through the source object. Classes extending an engine class or an
    unresolved base stay in the host; data tables (``tables``: class starts) are batch 4's. A class has no name in
    minified code: it is named by its binding and offset until a source name is found.
    """
    # A registered class nothing in whose chain derives from an engine class is no component: it is a plain class too.
    registered = {row['id'] for row in analysis.rows
                  if row['registered'] and (nodeless(analysis, row) or {}).get('kind') != 'not_a_component'}
    # A name the source exports the class under, when only one class has it.
    exported = Counter((names or {}).values())
    records, taken = [], set(taken) | RESERVED_TYPES
    for row in analysis.rows:
        base = (row.get('base') or {}).get('kind')
        chain = analysis.chain(row)
        if (row['id'] in registered or row['start'] in tables or base not in (None, 'class')
                or any(parent in registered or (analysis.by_id[parent].get('base') or {}).get('kind') not in (None, 'class')
                       for parent in chain[1:])):
            continue
        # Its prototype methods, or its static methods (a class of statics only, such as a manager), convert.
        if not any(m['kind'] == 'method' for m in row['methods']) and \
                not any(st.get('kind') == 'static_method' and st.get('start') is not None for st in row.get('statics') or ()):
            continue
        binding = row.get('binding') if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', row.get('binding') or '') else None
        source = (names or {}).get(row['start'])
        unique = bool(source) and exported[source] == 1
        if not unique and row['registered'] and (row.get('frame') or {}).get('script'):
            # A registered class has its script's name.
            source, unique = row['frame']['script'], True
        if (unique and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', source) and source not in CS_KEYWORDS
                and source not in taken):
            name = source
        else:
            name = 'Plain_' + (binding + '_' if binding else '') + str(row['start'])
        taken.add(name)
        records.append(dict(record=True, classId=row['id'], className=name, script=name, uuid=None, instances=0,
                            fields=[], methods=len(row['methods'])))
    return records


MODULE_FUNCTIONS = Path(__file__).parents[2] / 'sources/module-functions.cjs'


def module_plan(source_path, modules, taken=frozenset()):
    """Functions a module function declares directly (`function f(){}`, `var f = function(){}`), one plain-class entry
    per module: each converts to a static C# method on the receiver it is called with, as a plain class's method,
    and reads the module's other bindings through their slots. Returns (rows, entries); the rows are shaped as class
    rows for the converter."""
    if not modules:
        return [], []
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    run = subprocess.run([node_executable(), '--stack-size=60000', str(MODULE_FUNCTIONS), str(source_path)],
                         input=json.dumps(dict(modules=sorted(modules))), capture_output=True, text=True, timeout=600, env=env)
    if run.returncode:
        raise ValueError('Module function scan failed: ' + run.stderr[-1500:])
    rows, entries = [], []
    for found in map(json.loads, run.stdout.splitlines()):
        name = 'Module_' + str(found['module'])
        if name in taken:
            continue
        row = dict(id='module@' + str(found['module']), start=found['module'], end=found['end'], binding=None, frame=None,
                   registered=False, className=None, decorators=[], base=None, fields=[], decorated=[], statics=[],
                   accessors=[], members={}, constructor=None, module=True,
                   methods=[dict(name=f['name'], kind='method', start=f['start'], end=f['end']) for f in found['functions']])
        rows.append(row)
        entries.append(dict(record=True, module=True, classId=row['id'], className=name, script=name, uuid=None,
                            instances=0, fields=[], methods=len(row['methods'])))
    return rows, entries


def audit(export_root, expected, output, purpose):
    root, output = safe(export_root), safe(output)
    if not purpose.strip() or output.exists() or output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError('Supply a verification purpose and a new independent output directory')
    candidate = Candidate(root / 'UnityProject', expected)
    callbacks = candidate.document(CALLBACKS)
    summary = next((row for row in candidate.document(DRAFTS)['sources']
                    if row['source']['sha256'] == callbacks['sourceSha256']), None)
    if summary is None:
        raise ValueError('The callback report source is not among the package drafts')
    report = candidate.document(summary['reportPath'])
    if not candidate.has_file(report['sourcePath']):
        raise ValueError('Package source is not part of the pinned candidate')
    source_path = inside(candidate.root, report['sourcePath'])
    checked(source_path, callbacks['sourceSha256'])
    stage_dir = next((inside(root, s) for s in IR_STAGES if (inside(root, s) / 'manifest.json').is_file()), None)
    if stage_dir is None:
        raise ValueError('The export has no normalized IR stage')
    static_raw = (stage_dir / 'ir.json').read_bytes()
    ir = json.loads(static_raw)
    if ir.get('sourceManifestSha256') != candidate.manifest.get('sourceManifestSha256'):
        raise ValueError('Normalized IR belongs to another source manifest')
    snapshots = [c['staticFieldSnapshot'] for c in ir['components'] if c.get('staticFieldSnapshot')]
    del ir

    frames = registration_frames(callbacks['registration']['calls'])
    _, rows = scan(source_path, frames)
    analysis = Analysis(frames, rows, snapshots)

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / 'shapes'
        stage.mkdir()
        counts = defaultdict(Counter)
        with ExitStack() as stack:
            sinks = {name: stack.enter_context((stage / (name + '.jsonl')).open('x', encoding='utf8', newline='\n'))
                     for name in ('classes', 'fields', 'gaps')}

            def emit(name, item, status):
                counts[name][status] += 1
                sinks[name].write(json.dumps(dict(item, status=status), ensure_ascii=False, separators=(',', ':')) + '\n')

            for status, item in analysis.gaps:
                emit('gaps', item, status)
            for _, item, status in analysis.fields:
                emit('fields', item, status)
            for identity, summary in analysis.summaries.items():
                row = summary['row']
                emit('classes', dict(
                    id=row['id'], binding=row.get('binding'), script=(row.get('frame') or {}).get('script'),
                    sourceBytes=[row['start'], row['end']], scope=row['scope'], registered=row['registered'],
                    decorators=row['decorators'], base=row.get('base') or {}, chain=summary['chain'],
                    fields=dict(summary['fields']), methods=len(row['methods']), statics=len(row['statics']),
                    serializedInstances=summary['instances']), row['scope'])

        def candidates(allowed):
            chosen = analysis.candidates(allowed)
            return dict(classes=len(chosen), instances=sum(i['instances'] for i in chosen),
                        methods=sum(len(i['row']['methods']) for i in chosen),
                        scripts=sorted(i['row']['frame']['script'] for i in chosen))

        def share(values):
            total = sum(values.values())
            return dict(total=total, **{k: values[k] for k in ('typed', 'typed_open_writes', 'partial', 'conflict', 'untyped')},
                        typedShare=round(values['typed'] / total, 6) if total else None,
                        typedIncludingOpenWrites=round((values['typed'] + values['typed_open_writes']) / total, 6)
                        if total else None)

        totals = analysis.totals
        groups = defaultdict(Counter)
        for (scope, kind), values in totals.items():
            if scope != 'all':
                groups['all'].update(values)
                groups[kind if scope == 'source_script' else scope].update(values)
        plan = native_plan(analysis)
        files = {p.name: dict(rows=sum(counts[p.stem].values()), sha256=sha(p.read_bytes()))
                 for p in sorted(stage.glob('*.jsonl'))}
        result = dict(
            schemaVersion=1, status='partial', purpose=purpose, candidate=str(candidate.root), candidateSha256=expected,
            output=str(output), sourceSha256=callbacks['sourceSha256'], sourcePath=report['sourcePath'],
            irPath=stage_dir.relative_to(root).as_posix() + '/ir.json', irSha256=sha(static_raw),
            serializedScriptInstances=len(snapshots), registrationFrames=len(frames),
            classes=dict(counts['classes']), registeredClasses=sum(r['registered'] for r in rows),
            # registered: classes Creator binds to a script UUID; plain: other classes in a script frame;
            # outside_registration_frames: bundled modules with no frame, game code and libraries alike.
            fields={name: share(values) for name, values in sorted(groups.items())},
            nativeCandidates=dict(strict=candidates({'typed'}),
                                  includingOpenWrites=candidates({'typed', 'typed_open_writes'}),
                                  ownableNow=dict(classes=len(plan), instances=sum(p['instances'] for p in plan),
                                                  fieldTypes=sorted(NATIVE_STORAGE), scripts=[p['script'] for p in plan])),
            fieldsByScope={f'{scope}/{kind}': dict(values) for (scope, kind), values in sorted(totals.items())},
            counts={name: dict(values) for name, values in counts.items()}, files=files,
            evidenceSources=['property_declaration', 'serialized_instances', 'constructor_initializer', 'method_write'],
            evidenceNotUsed=['engine SDK declarations for inherited engine members', 'configuration table structure',
                             'values flowing through calls and parameters'],
            generation='none')
        write_json(stage / 'shapes.json', result)
        if output.exists():
            raise ValueError('Output directory appeared during audit')
        stage.rename(output)
    return dict(result, report=str(output / 'shapes.json'))


def native_gaps(analysis, plan):
    """Why each instantiated registered class has no component of its own: the fields (its own or a base's) no
    storage fits, an unresolved base, or a name the component cannot take."""
    planned = {entry['classId'] for entry in plan}
    gaps = []
    for identity, item in sorted(analysis.summaries.items()):
        row = item['row']
        if identity in planned or not row['registered'] or row['scope'] != 'source_script' or not item['instances']:
            continue
        reasons = []
        why = nodeless(analysis, row)
        if why:
            reasons.append(why)
        if identity in (getattr(analysis, 'unfit', None) or {}):
            reasons.append(dict(kind='instance_fields_do_not_fit', sourceId=analysis.unfit[identity]))
        if identity in (getattr(analysis, 'unbound', None) or {}):
            reasons.append(dict(kind='reference_to_unowned_component', **analysis.unbound[identity]))
        for owner in [identity, *item['chain']]:
            summary = analysis.summaries.get(owner)
            if summary is None:
                reasons.append(dict(kind='base_not_found', classId=owner))
                continue
            if (summary['row'].get('base') or {}).get('kind') == 'unresolved':
                reasons.append(dict(kind='base_unresolved', classId=owner, base=summary['row']['base'].get('expression')))
            for name, field in sorted(summary['typed'].items()):
                if ownable(field) is None:
                    reasons.append(dict(kind='field_without_storage', classId=owner, field=name, status=field['status'],
                                        type=field['type'], serialized=field['serialized']))
        if not reasons and any(identity in analysis.chain(other)[1:] for other in analysis.rows
                               if other['id'] not in planned and other['id'] != identity):
            reasons.append(dict(kind='extended_by_unowned_subclass'))
        if not reasons:
            reasons.append(dict(kind='name_or_member_conflict'))
        gaps.append(dict(script=row['frame']['script'], uuid=row['frame']['uuid'], classId=identity,
                         instances=item['instances'], reasons=reasons))
    return gaps


def module_scopes(source_path):
    """Byte starts of the module functions the code stage turns into module environments: their own declarations
    are the module slots converted code reads through the services facade."""
    from .code_graph import draft_records
    for row in draft_records(Path(source_path).resolve()):
        if row.get('record') == 'header':
            return frozenset(m['sourceBytes']['start'] for m in row.get('draftModuleCandidates', []))
    return frozenset()


def export_plan(engine_sources, snapshots, gaps=None, dispatched=frozenset()):
    """Native component plan for every package source that registers Creator scripts.

    Classes whose script UUID appears in more than one source are left to the carriers. ``dispatched`` names the
    methods serialized data calls by name (button handlers, animation events); their classes keep the host prototype.
    """
    plans = []
    for digest, path in sorted((engine_sources or {}).items()):
        if b'cc._RF.push' not in Path(path).read_bytes():
            continue
        try:
            plans.append((digest, source_plan(digest, path, snapshots, gaps, dispatched)))
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            # Its classes stay with the carriers and the source runtime; the scenes and Prefabs do not depend on this.
            if gaps is None:
                raise
            gaps.append(dict(script=None, uuid=None, classId=None, instances=0, sourceSha256=digest,
                             reasons=[dict(kind='source_not_converted', message=str(error)[:2000])]))
    # Plain classes become C# files named after them. A second copy of the same library (a mini game's open data context
    # carries its own engine) would write them again: the script whose components the content uses most keeps them, the
    # other one stays whole with the source runtime.
    entries, written = [], set()
    for digest, planned in sorted(plans, key=lambda plan: (-sum(e.get('instances') or 0 for e in plan[1]), plan[0])):
        plain = {e['className'] for e in planned if e.get('record')}
        if plain & written:
            if gaps is not None:
                gaps.append(dict(script=None, uuid=None, classId=None, instances=0, sourceSha256=digest, reasons=[dict(
                    kind='source_not_converted', message='Another script of the package declares the same plain classes: '
                    + ', '.join(sorted(plain & written)[:8]))]))
            continue
        written |= plain
        entries.extend(planned)
    owners = Counter(script_identity(e['uuid']) for e in entries if not e.get('record'))
    return [e for e in entries if e.get('record') or owners[script_identity(e['uuid'])] == 1]


def source_plan(digest, path, snapshots, gaps, dispatched):
    """The native classes, records and modules of one script."""
    frames, rows = scan(path)
    analysis = Analysis(frames, rows, snapshots)
    analysis.constructed = constructions(path, [r for r in rows if r['registered']])
    planned = native_plan(analysis)
    if gaps is not None:
        gaps.extend(dict(g, sourceSha256=digest) for g in native_gaps(analysis, planned))
    # Methods whose every leaf resolves move to the component with the fields (batch 3); they may read the
    # C# data tables the package stage generates from the same source (batch 4).
    from .native_methods import convert
    from .data_tables import converter_tables, tables
    # Functions the decision lowering makes native whole stay its own; the callback lowering, whose bodies still
    # call back into the host, skips the functions converted here.
    from .typed_decisions import definitions
    decided = definitions(Path(path).read_bytes())
    lowered = frozenset([*(r['owner'] for r in decided['bodies']), *(r['owner'] for r in decided['predicates'])])
    found = tables(path, rows)[0]
    from .data_tables import exports
    names = source_names(path, [r for r in rows if not r['registered']])
    names.update({e['classStart']: e['export'] for e in exports(path) if 'export' in e and e.get('classStart') is not None})
    records = record_plan(analysis, frozenset(t['classStart'] for t in found if t.get('classStart') is not None), names,
                          {entry['className'] for entry in planned})
    scopes = module_scopes(path)
    module_rows, modules = module_plan(path, scopes, {e['className'] for e in planned + records})
    chain = lambda row: [row['id']] if row.get('module') else analysis.chain(row)
    convert(path, planned + records + modules, rows + module_rows, chain, converter_tables(found), lowered, frames,
            dispatched, scopes)
    return [dict(entry, sourceSha256=digest) for entry in planned + records + modules]
