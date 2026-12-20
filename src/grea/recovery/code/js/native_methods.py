"""Move source class methods onto the generated components that own the class fields.

A method moves only when every leaf it uses resolves: the class's own typed fields, locals, literals, Math
functions, engine node size, scale and opacity, and the visible view size (``sources/native-methods.cjs``). The
component then declares the method in C#; engine node operations go through ``SourceNodes``, which the source
runtime implements, so node events and source transform state stay exact. In the generated host drafts the
method's body is replaced by one call to its forward, and the forward calls the component. Anything else keeps
the method in the host and records the first leaf that does not resolve.
"""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import subprocess

from grea.host.provider_tools import node_executable
from grea.recovery.code.js.code_draft_render import _identifier
from grea.recovery.io import encoded, sha

CONVERTER = Path(__file__).parents[2] / 'sources/native-methods.cjs'
FORWARDS = 'Assets/Game/Scripts/SourcePackage/Unity/NativeMethodForwards.cs'
NODES_FILE = 'SourceNodes.cs'
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
CS_KEYWORDS = frozenset('''abstract as base bool break byte case catch char checked class const continue decimal default
    delegate do double else enum event explicit extern false finally fixed float for foreach goto if implicit in int
    interface internal is lock long namespace new null object operator out override params private protected public
    readonly ref return sbyte sealed short sizeof stackalloc static string struct switch this throw true try typeof uint
    ulong unchecked unsafe ushort using virtual void volatile while'''.split())
# Members a MonoBehaviour already has, and Unity messages it would start receiving.
UNITY_MEMBERS = frozenset('''name enabled tag transform gameObject isActiveAndEnabled hideFlags useGUILayout runInEditMode
    destroyCancellationToken didStart didAwake Awake Start Update LateUpdate FixedUpdate OnEnable OnDisable OnDestroy
    OnValidate Reset OnGUI GetComponent GetComponents Invoke InvokeRepeating CancelInvoke StartCoroutine StopCoroutine
    StopAllCoroutines SendMessage BroadcastMessage CompareTag print ToString Equals GetHashCode GetType'''.split())
MARKER = re.compile(r'/\* source-function:(?:function|method)@(?P<offset>\d+) \*/\s*\(\(dynamic\)new \w+Function\(\d+, '
                    r'\(dynamic (?P<receiver>\w+), object\[\] (?P<arguments>\w+), \w+Function (?P<function>\w+)\) => \{')
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/|[{}]')
# 'rest': a TypeScript rest parameter, the arguments after the declared ones.
CS_TYPE = {'double': 'double', 'bool': 'bool', 'string': 'string', 'value': 'object', 'rest': 'object[]', 'arguments': 'object[]'}
CONSTANTS_FILE = 'SourceConstants.cs'
# The component member that makes a converted constructor's field writes when the component attaches.
CONSTRUCT = '__construct'
# The static member making a constructor's writes on fields the source object keeps.
SOURCE_CONSTRUCT = '__constructSource'
SERVICES_FILE = 'SourceServices.cs'
LABELS_FILE = 'SourceLabels.cs'
EVENTS_FILE = 'SourceEvents.cs'
HOST_SERVICES = 'Assets/Game/Scripts/SourcePackage/Unity/SourceHostServices.cs'
PLACEHOLDER = re.compile(r'@@(CONST|SVC):(\d+):([^:@]*)(?::([^@]*))?@@')
# JavaScript operations on source values; the host implements each with the value model the drafts use.
VALUE_OPERATIONS = (
    ('object Undefined { get; }', 'public object Undefined => {v}.Undefined;'),
    ('bool Truthy(object value);', 'public bool Truthy(object value) => {v}.Truth(value);'),
    ('double Number(object value);', 'public double Number(object value) => {v}.ToNumber(value);'),
    ('object Add(object left, object right);', 'public object Add(object left, object right) => {v}.Add(left, right);'),
    ('bool Same(object left, object right);', 'public bool Same(object left, object right) => {v}.StrictEqual(left, right);'),
    ('bool Loose(object left, object right);', 'public bool Loose(object left, object right) => {v}.LooseEqual(left, right);'),
    ('bool Less(object left, object right);', 'public bool Less(object left, object right) => {v}.Less(left, right);'),
    ('bool LessOrEqual(object left, object right);', 'public bool LessOrEqual(object left, object right) => {v}.LessOrEqual(left, right);'),
    ('bool Greater(object left, object right);', 'public bool Greater(object left, object right) => {v}.Greater(left, right);'),
    ('bool GreaterOrEqual(object left, object right);', 'public bool GreaterOrEqual(object left, object right) => {v}.GreaterOrEqual(left, right);'),
    ('object Or(object left, System.Func<object> right);', 'public object Or(object left, System.Func<object> right) => {v}.Truth(left) ? left : right();'),
    ('object And(object left, System.Func<object> right);', 'public object And(object left, System.Func<object> right) => {v}.Truth(left) ? right() : left;'),
    ('object Global(string name);', 'public object Global(string name) => {v}.GlobalValue(name);'),
    ('void Set(object value, string name, object item, bool strict);',
     'public void Set(object value, string name, object item, bool strict) => {v}.SetNamed(value, name, item, strict);'),
    ('object Function(int arity, System.Func<object, object[], object> body);',
     'public object Function(int arity, System.Func<object, object[], object> body) => {v}.HostFunction(arity, body);'),
    ('object Arg(object[] arguments, int index);',
     'public object Arg(object[] arguments, int index) => index < arguments.Length ? arguments[index] : (object){v}.Undefined;'),
    ('object Array(object[] items);',
     'public object Array(object[] items) { var array = new {v}Array(); foreach (var item in items) array.Add(item); return array; }'),
    ('object Object(string[] keys, object[] values);',
     'public object Object(string[] keys, object[] values) { var value = new {v}Object(); for (int i = 0; i < keys.Length; i++) value.Add(keys[i], values[i]); return value; }'),
    ('object Async(System.Func<System.Threading.Tasks.Task<object>> body);',
     'public object Async(System.Func<System.Threading.Tasks.Task<object>> body) => HostAsync.Start(body);'),
    ('SourceAwaiter Await(object value);', 'public {c}.SourceAwaiter Await(object value) => HostAsync.Await(value);'),
    ('object Method(object value, string name);', 'public object Method(object value, string name) => {v}.ResolveOperationMember(value, name);'),
    ('object Invoke(object method, object[] arguments);',
     'public object Invoke(object method, object[] arguments) => (({v}.OperationMember)method).Invoke(arguments);'),
    ('object Apply(object function, object[] arguments);',
     'public object Apply(object function, object[] arguments) => {v}.CallFunction(function, {v}.Undefined, arguments);'),
    ('object New(object constructor, object[] arguments);',
     'public object New(object constructor, object[] arguments) => {v}.Construct(constructor, arguments);'),
    ('T Seq<T>(object first, T then);', 'public T Seq<T>(object first, T then) => then;'),
    ('System.Exception Throw(object value);', 'public System.Exception Throw(object value) => {v}.Throw(value);'),
    ('object Caught(System.Exception error);', 'public object Caught(System.Exception error) => {v}.Caught(error);'),
    ('object Assign(object value, string name, object item, bool strict);',
     'public object Assign(object value, string name, object item, bool strict) { {v}.SetNamed(value, name, item, strict); return item; }'),
    ('object Index(object value, object key);', 'public object Index(object value, object key) => {v}.Index(value, key);'),
    ('void SetKey(object value, object key, object item);', 'public void SetKey(object value, object key, object item) => {v}.WriteProperty(value, key, item);'),
    # A computed member assignment used as a value: the write, then the value it assigned.
    ('object AssignKey(object value, object key, object item);',
     'public object AssignKey(object value, object key, object item) { {v}.WriteProperty(value, key, item); return item; }'),
    ('object InvokeKey(object value, object key, object[] arguments);',
     'public object InvokeKey(object value, object key, object[] arguments) => {v}.InvokeKey(value, key, arguments);'),
    ('string TypeOf(object value);', 'public string TypeOf(object value) => {v}.TypeOf(value);'),
    ('string TypeOfGlobal(string name);', 'public string TypeOfGlobal(string name) => {v}.TypeOfGlobal(name);'),
    ('bool InstanceOf(object value, object constructor);', 'public bool InstanceOf(object value, object constructor) => {v}.InstanceOf(value, constructor);'),
    ('bool Has(object value, object key);', 'public bool Has(object value, object key) => {v}.HasProperty(value, key);'),
    ('bool Delete(object value, object key);', 'public bool Delete(object value, object key) => {v}.DeleteProperty(value, key);'),
    # A regular expression literal: a fresh pattern object each time it is evaluated, as the drafts make it.
    ('object RegExp(string source, string flags);', 'public object RegExp(string source, string flags) => {v}.RegExp(source, flags);'),
    ('object Modulo(object left, object right);', 'public object Modulo(object left, object right) => {v}.Modulo(left, right);'),
    ('object Void(System.Action action);', 'public object Void(System.Action action) { action(); return {v}.Undefined; }'),
    ('double Bitwise(object left, object right, string operation);',
     'public double Bitwise(object left, object right, string operation) => {v}.ToNumber({v}.Bitwise(left, right, operation));'),
    ('double BitwiseNot(object value);', 'public double BitwiseNot(object value) => {v}.BitwiseNot(value);'),
    ('double PreIncrement(ref object target, double delta);',
     'public double PreIncrement(ref object target, double delta) { double value = {v}.ToNumber(target) + delta; target = value; return value; }'),
    ('double PostIncrement(ref object target, double delta);',
     'public double PostIncrement(ref object target, double delta) { double old = {v}.ToNumber(target); target = old + delta; return old; }'),
    ('double IncrementMember(object value, string name, double delta, bool prefix, bool strict);',
     'public double IncrementMember(object value, string name, double delta, bool prefix, bool strict) '
     '{ double old = {v}.ToNumber({v}.Index(value, name)); {v}.SetNamed(value, name, old + delta, strict); return prefix ? old + delta : old; }'),
    # `(o.k op= v)` and `(o[k] op= v)` as values: o (and k) evaluated once, the member read, then v evaluated and
    # combined with it by `update`, the result stored and yielded.
    ('object UpdateMember(object value, string name, System.Func<object, object> update, bool strict);',
     'public object UpdateMember(object value, string name, System.Func<object, object> update, bool strict) '
     '{ object item = update({v}.Index(value, name)); {v}.SetNamed(value, name, item, strict); return item; }'),
    ('object UpdateKey(object value, object key, System.Func<object, object> update);',
     'public object UpdateKey(object value, object key, System.Func<object, object> update) '
     '{ object item = update({v}.Index(value, key)); {v}.WriteProperty(value, key, item); return item; }'),
    # `o[k]++`: o and k evaluated once, the member converted to a number once, the new number stored.
    ('double IncrementKey(object value, object key, double delta, bool prefix);',
     'public double IncrementKey(object value, object key, double delta, bool prefix) '
     '{ double old = {v}.ToNumber({v}.Index(value, key)); {v}.WriteProperty(value, key, old + delta); return prefix ? old + delta : old; }'),
    ('object Member(object value, string name);', 'public object Member(object value, string name) => {v}.Index(value, name);'),
    ('object Call(object value, string name, object[] arguments);',
     'public object Call(object value, string name, object[] arguments) => {v}.InvokeMember(value, name, arguments);'),
    ('System.Collections.Generic.IEnumerable<object> ForInKeys(object value);',
     'public System.Collections.Generic.IEnumerable<object> ForInKeys(object value) => {v}.ForInKeys(value);'),
    # A call whose receiver the source proves an instance of a registered class: its component's method once the
    # class has left the host, else the JavaScript member call.
    ('object Direct(string uuid, string name, object value, object[] arguments);',
     'public object Direct(string uuid, string name, object value, object[] arguments) => '
     'global::Grea.NativeMethodForwards.Directs.TryGetValue(uuid + "." + name, out var direct) '
     '? direct(value, arguments) : {v}.InvokeMember(value, name, arguments);'),
)


# Async functions as __awaiter runs them: the body starts synchronously inside a new source Promise's executor, each
# await adopts its value as a Promise and resumes the body inside that Promise's reaction, and the body's result or
# error settles the Promise.
HOST_ASYNC = '''static class HostAsync
{
    sealed class Awaiter : {c}.SourceAwaiter
    {
        System.Action continuation; bool done, failed; object value;
        public override bool IsCompleted => done;
        public override object GetResult() => failed ? throw {v}.Throw(value) : value;
        public override void OnCompleted(System.Action next) { if (done) next(); else continuation += next; }
        internal object Settle(object result, bool rejected)
        {
            value = result; failed = rejected; done = true;
            var next = continuation; continuation = null; next?.Invoke();
            return {v}.Undefined;
        }
    }
    static object Arg(object[] args, int index) => index < args.Length ? args[index] : (object){v}.Undefined;
    internal static {c}.SourceAwaiter Await(object value)
    {
        var awaiter = new Awaiter();
        object promise = {v}.GlobalValue("Promise");
        object adopted = {v}.InstanceOf(value, promise) ? value : (object){v}.Construct(promise, new object[] {
            {v}.HostFunction(1, (self, args) => {v}.CallFunction(Arg(args, 0), {v}.Undefined, value)) });
        {v}.InvokeMember(adopted, "then", new object[] {
            {v}.HostFunction(1, (self, args) => awaiter.Settle(Arg(args, 0), false)),
            {v}.HostFunction(1, (self, args) => awaiter.Settle(Arg(args, 0), true)) });
        return awaiter;
    }
    internal static object Start(System.Func<System.Threading.Tasks.Task<object>> body) =>
        {v}.Construct({v}.GlobalValue("Promise"), new object[] { {v}.HostFunction(2, (self, args) =>
        {
            object resolve = Arg(args, 0), reject = Arg(args, 1);
            void Finish(System.Threading.Tasks.Task<object> task)
            {
                if (task.IsFaulted) {v}.CallFunction(reject, {v}.Undefined, (object){v}.Caught(task.Exception.InnerException));
                else {v}.CallFunction(resolve, {v}.Undefined, task.Result);
            }
            System.Threading.Tasks.Task<object> run;
            try { run = body(); }
            catch (System.Exception error) { {v}.CallFunction(reject, {v}.Undefined, (object){v}.Caught(error)); return {v}.Undefined; }
            if (run.IsCompleted) Finish(run);
            else run.ContinueWith(Finish, System.Threading.Tasks.TaskContinuationOptions.ExecuteSynchronously);
            return {v}.Undefined;
        }) });
}'''


def binding_name(name, start):
    """C# name of a source module binding: its name and the draft generator's identity suffix."""
    return _identifier(name).lstrip('@') + '_' + sha(('binding@' + str(start)).encode())[:8]


def slot_field(name, start):
    """The generated draft field that holds a module-level binding (code_draft_environment's rule)."""
    return 'Slot_' + binding_name(name, start)


def service_member(service):
    """Facade member of a module binding's member chain: `Vu.fireSfx(...)` calls ``Vu_<id>_fireSfx``, a read of
    `TJ.state` is ``Get_TJ_<id>_state``, a write of the binding itself ``Set_TJ_<id>``."""
    name = '_'.join([binding_name(service['name'], service['start']), *service['path']])
    return name if service['kind'] == 'call' else ('Set_' if service['kind'] == 'set' else 'Get_') + name


def service_key(service):
    return service['start'], service['kind'], tuple(service['path'])


def cs_key(key):
    """A C# member name for a constant namespace key: a keyword becomes a verbatim identifier; any other character C#
    does not allow is written as `_x<hex>_`, and a leading digit gets `_` before it."""
    if key in CS_KEYWORDS:
        return '@' + key
    name = re.sub(r'[^A-Za-z0-9_]', lambda m: '_x%X_' % ord(m.group()), key)
    return '_' + name if not name or name[0].isdigit() else name


def settle_uses(uses, taken=None):
    """C# replacements for one method's constants and service members, or the reason they cannot be named.

    ``taken`` maps facade member names to the member chain that already uses them, across all methods."""
    names = {}
    for constant in uses.get('constants', []):
        owner = binding_name(constant['name'], constant['start'])
        chain = [owner, *(cs_key(k) for k in constant['path'])]
        # C# forbids a member named like its enclosing class.
        if any(chain[i].lstrip('@') == chain[i + 1].lstrip('@') for i in range(len(chain) - 1)):
            return None, 'constant key repeats its namespace name'
        names[('CONST', constant['start'], '.'.join(constant['path']))] = 'Constants.' + '.'.join(chain)
    for service in uses.get('services', []):
        if not all(IDENTIFIER.fullmatch(k) for k in service['path']):
            return None, 'service member is not a C# identifier'
        member = service_member(service)
        if taken is not None and taken.setdefault(member, service_key(service)) != service_key(service):
            return None, 'service member name is used by another member chain'
        names[('SVC', service['start'], service['kind'] + ':' + '.'.join(service['path']))] = 'SourceServices.Current.' + member
    return names, None


def fill(body, names):
    return PLACEHOLDER.sub(lambda m: names[(m[1], int(m[2]), m[3] if m[4] is None else m[3] + ':' + m[4])], body)

NODES = '''using UnityEngine;

namespace @@NAMESPACE@@
{
    public enum SourceNodeValue { Width, Height, Scale, Opacity, X, Y, Angle }

    // Engine node operations the generated components use. While the source runtime owns the scene graph it
    // implements them, so a native method changes a node exactly as the source engine would, events included.
    public interface ISourceNodes
    {
        double Get(GameObject node, SourceNodeValue value);
        void Set(GameObject node, SourceNodeValue value, double number);
        void SetScale(GameObject node, double scale);
        void SetScale(GameObject node, double x, double y);
        void SetSize(GameObject node, double width, double height);
        bool Active(GameObject node);
        void SetActive(GameObject node, bool active);
        // Text of a label the source runtime bound to this Unity graphic.
        string Text(UnityEngine.UI.Graphic label);
        void SetText(UnityEngine.UI.Graphic label, string text);
        double VisibleWidth();
        double VisibleHeight();
        // The source runtime's own objects, as the source class sees them: its node, and the value a reference
        // field reads. Engine calls on them go through the services facade's JavaScript operations.
        object SourceNode(GameObject node);
        // The prototype a class's own prototype derives from (the base __extends set), by the class's script UUID.
        object BasePrototype(string uuid);
        // The registered source class itself, by its script UUID: `a.instance` where a names the class.
        object Class(string uuid);
        object Held(UnityEngine.Object target);
        // The source object of a generated component: `this` where the source class uses itself as a value.
        object Self(Component component);
        // One of a class's prototype methods as a value, by script UUID and name: the prototype's function, or
        // the function shared for it once the class has left the host.
        object Method(string uuid, string name);
    }

    public static class SourceNodes
    {
        public static ISourceNodes Current;
    }
}
'''


def cs_member(name):
    """A method or property name as C# writes it: `$` becomes `_S` (`$e` is `_Se`), a keyword a verbatim identifier
    (`@lock`)."""
    name = name.replace('$', '_S')
    return '@' + name if name in CS_KEYWORDS else name


# Unity members a component's converted member may hide with `new`: no Unity message, and nothing the converted code
# itself uses (it uses gameObject, transform, enabled and GetComponent).
HIDEABLE = frozenset({'tag', 'print'})
# A setter-only property's component method: `__set_` and the property's C# name.
SETTER_PREFIX = '__set_'
# Members every C# class has: a plain class's static class declares none of these either.
OBJECT_MEMBERS = frozenset({'ToString', 'Equals', 'GetHashCode', 'GetType', 'ReferenceEquals', 'MemberwiseClone', 'Finalize'})


def free_member(name, kind, taken, record=False):
    """Whether a member of this name can be a C# member: an identifier once `$` is written `_S` (a method only; a
    property's name is the component field's), clear of the class's other names, and not a member its C# class
    already has: a component's Unity members, or a plain class's static class's object members."""
    plain = name.replace('$', '_S')
    if plain != name and (kind not in ('method', 'static') or plain in taken):
        return False
    return bool(IDENTIFIER.fullmatch(plain)) and plain not in (OBJECT_MEMBERS if record else UNITY_MEMBERS - HIDEABLE)


def forward_name(method):
    """The forward's C# name: class, member and accessor kind, all identifiers."""
    if method['kind'] == 'constructor':
        return method['className'] + '_constructor'
    suffix = '' if method['kind'] == 'method' else '_' + method['kind']
    return method['className'] + '_' + method['name'].replace('$', '_S') + suffix


MEMBER_WRITE = re.compile(r'(?<=[\w$\])])\.([A-Za-z_$][\w$]*)\s*=(?![=>])')


def instance_written(text):
    """Member names the program assigns on objects other than a prototype (`x.name = ...`, not `X.prototype.name`)."""
    return {match[1] for match in MEMBER_WRITE.finditer(text)
            if not text.endswith('prototype', 0, match.start()) and not text.endswith('prototype]', 0, match.start())}


def convert(source_path, entries, rows, chain, tables=None, callbacks=frozenset(), frames=(), dispatched=frozenset(),
            module_scopes=None):
    """Attach the convertible methods (``nativeMethods``) and the others (``hostMethods``) to each plan entry.

    ``chain(row)`` lists a class and its bases. A class another class extends keeps its methods in the host:
    a subclass instance owns a different component.
    """
    by_id = {row['id']: row for row in rows}
    # Names a subclass redefines: a base method calling one of them goes through the source object, so JavaScript's
    # lookup picks the subclass's member, converted or not.
    overridden, overridden_statics = defaultdict(set), defaultdict(set)
    for row in rows:
        for identity in chain(row)[1:]:
            overridden[identity].update(m['name'] for m in row['methods'])
            # A static a subclass redefines: a base static calling it through `this` may run with the subclass.
            overridden_statics[identity].update(s['name'] for s in row.get('statics') or () if s.get('kind') == 'static_method')
    # A method decorator receives the prototype and may put another function there: for the decorated name, and
    # for the lifecycle names it wraps to subscribe the instance (onLoad/onDestroy, onEnable/onDisable). Calls to
    # those go through the source object, so JavaScript finds what the decorator left.
    replaced = {row['id']: names for row in rows if (names := decorator_replaced(row))}
    for identity, names in replaced.items():
        overridden[identity] |= names
    # A method that code assigns on an object (`task.onSuc = fn`) may be an instance's own function: JavaScript's
    # lookup finds it before the prototype's. The receiver's class is rarely provable in compiled code, so every
    # class with a method of a name written outside a prototype calls it through the source object.
    written = instance_written(Path(source_path).read_text(encoding='utf-8', errors='replace'))
    for row in rows:
        overridden[row['id']] |= {m['name'] for m in row['methods']} & written
    planned = {entry['classId'] for entry in entries}
    # Each class's identity and the base component it derives from, for super calls.
    ancestry = {entry['className']: dict(uuid=entry.get('uuid'), base=entry.get('base')) for entry in entries}
    # A plain class's base is the plain class its row extends, when that class is planned too.
    record_names = {entry['classId']: entry['className'] for entry in entries if entry.get('record')}
    for entry in entries:
        row = by_id.get(entry['classId'])
        if entry.get('record') and row is not None:
            parents = chain(row)[1:]
            if parents and parents[0] in record_names:
                ancestry[entry['className']]['base'] = record_names[parents[0]]
    bases = {identity for row in rows for identity in chain(row)[1:]} - planned
    # A planned class some planned subclass extends without deriving its component from it (a class between them
    # has no component): the subclass's component cannot run the base's converted members, so they stay in the host.
    by_name = {entry['className']: entry for entry in entries}
    by_class_id = {entry['classId']: entry for entry in entries}
    for entry in entries:
        row = by_id.get(entry['classId'])
        if row is None or entry.get('record'):
            continue
        derived, base = set(), entry.get('base')
        while base in by_name and by_name[base]['classId'] not in derived:
            derived.add(by_name[base]['classId'])
            base = by_name[base].get('base')
        bases |= {parent for parent in chain(row)[1:] if parent in planned and parent not in derived
                  and not by_class_id[parent].get('record')}
    requests, fields, references, ctors, values = [], {}, {}, {}, {}
    for entry in entries:
        row = by_id.get(entry['classId'])
        entry['nativeMethods'], entry['hostMethods'] = [], []
        if row is None:
            continue
        # The class wrapper function: the shell a class keeps in the host once its members moved.
        entry['classSpan'] = [row['start'], row['end']]
        if entry['classId'] in replaced:
            entry['replaced'] = sorted(replaced[entry['classId']] & {m['name'] for m in row['methods']})
        if entry['classId'] in bases:
            entry['hostMethods'] = [dict(name=m['name'], kind=m['kind'], start=m['start'], unresolved='class is a base of another class')
                                    for m in row['methods']]
            continue
        # Only value fields are typed leaves; a reference field still reserves its name.
        # Value fields are typed leaves; a runtime field held as a source value is a value. References are held.
        typed = {f['name']: 'value' if f['storage'] == 'object' else f['storage']
                 for f in entry['fields'] if f['storage'] in CS_TYPE or f['storage'] == 'object'}
        # A field staying on the source object is read and written there, as any member of a source value.
        held = {f['name']: f['storage'] for f in entry['fields'] if f['storage'] not in CS_TYPE and f['storage'] not in ('object', 'source')}
        field_names = {f['name'] for f in entry['fields']}
        names = Counter(m['name'] for m in row['methods'] if m['kind'] == 'method')
        # Every name the class's C# members may take, for a `$` name written `_S`.
        taken = {m['name'] for m in row['methods']} | {s['name'] for s in row.get('statics') or ()} | field_names
        # Prototype methods its code may read as values: defined once, no field or static of the name, never written.
        statics = {s['name'] for s in row.get('statics') or ()}
        values[entry['className']] = [] if entry.get('record') else sorted(n for n, k in names.items() if k == 1 and n not in field_names | statics
                                            and not ((row.get('members') or {}).get(n) or {}).get('write')
                                            and IDENTIFIER.fullmatch(n))
        for method in row['methods']:
            if entry.get('record') and method['kind'] != 'method':
                # A plain class's accessors stay on its prototype in the host.
                continue
            key = entry['className'] + '.' + method['name'] + ('' if method['kind'] == 'method' else ':' + method['kind'])
            reason = None
            # A C# keyword is written as a verbatim identifier; a Unity member of the same name would be hidden or
            # called by the engine, so that member stays in the host.
            if not free_member(method['name'], method['kind'], taken, bool(entry.get('record'))):
                reason = 'member name is not a free C# identifier'
            elif method['start'] in callbacks:
                # The decision lowering already makes this function native whole.
                reason = 'lowered as a typed decision'
            elif method['name'] in field_names or (method['kind'] == 'method' and names[method['name']] > 1):
                reason = 'member name is defined more than once'
            if reason:
                entry['hostMethods'].append(dict(name=method['name'], kind=method['kind'], start=method['start'], unresolved=reason))
                continue
            requests.append(dict(key=key, start=method['start'], kind=method['kind'], name=method['name'], entry=entry))
            fields[key] = typed
            references[key] = held
        if not entry.get('module'):
            # Static methods, of a plain class or a component class: `this` is the class they are called on, taken as
            # __source; their own static calls resolve among the class's statics, in a nested C# class of their own.
            static_names = Counter(s['name'] for s in row.get('statics') or () if s.get('kind') == 'static_method')
            for static in row.get('statics') or ():
                if static.get('kind') != 'static_method' or static.get('start') is None:
                    continue
                key = entry['className'] + '.' + static['name'] + ':static'
                reason = None
                # Static methods live in a nested static class, which has no Unity members.
                if not free_member(static['name'], 'static', taken, True):
                    reason = 'member name is not a free C# identifier'
                elif static['start'] in callbacks:
                    reason = 'lowered as a typed decision'
                elif static_names[static['name']] > 1:
                    reason = 'member name is defined more than once'
                if reason:
                    entry['hostMethods'].append(dict(name=static['name'], kind='static', start=static['start'], unresolved=reason))
                    continue
                requests.append(dict(key=key, start=static['start'], kind='static', name=static['name'], entry=entry))
                fields[key], references[key] = {}, {}
        if entry.get('record'):
            # Its constructor writes the fields the source object keeps: a static method on it too, which the host
            # constructor forwards to; `new` then yields the instance as before.
            if row.get('constructor') and row['constructor'].get('start') is not None:
                key = entry['className'] + '.constructor:init'
                if row['constructor']['start'] in callbacks:
                    entry['hostMethods'].append(dict(name=CONSTRUCT, kind='init', start=row['constructor']['start'],
                                                     unresolved='lowered as a typed decision'))
                else:
                    requests.append(dict(key=key, start=row['constructor']['start'], kind='init', name=CONSTRUCT, entry=entry))
                    fields[key], references[key] = {}, {}
        ctor = None if entry.get('record') else row.get('constructor')
        if ctor:
            # The constructor's field writes move to the component's __construct; the host keeps the base call.
            key = entry['className'] + '.constructor'
            requests.append(dict(key=key, start=ctor['start'], kind='constructor', name=CONSTRUCT, entry=entry))
            fields[key], references[key] = typed, held
            ctors[key] = dict(fields={f['name']: dict(storage=f['storage'], serialized=f['serialized'], initial=f['initial'])
                                      for f in entry['fields'] if f['storage'] != 'source'},
                              source=sorted(f['name'] for f in entry['fields'] if f['storage'] == 'source'))
    if not requests:
        return entries
    # A method may call its own class's methods once those convert, so convert until nothing new does.
    # Its accessors convert too: a property whose get and set both convert, with one type, is then read and
    # written as the component's C# property.
    known, results, properties, readonly = {}, {}, {}, {}
    from .class_shapes import receiver_rows

    def visible(known):
        out = {entry['className']: {n: v for n, v in known.get(entry['className'], {}).items()
                                    if n not in overridden[entry['classId']]} for entry in entries}
        out.update({entry['className'] + ':static': {n: v for n, v in known.get(entry['className'] + ':static', {}).items()
                                                     if n not in overridden_statics[entry['classId']]}
                    for entry in entries if not entry.get('module')})
        return out
    for _ in range(8):
        results = run_converter(source_path, requests, fields, visible(known), references, tables or {}, ctors,
                                dict(ancestry=ancestry, declared=known, methodValues=values, accessors=visible(properties),
                                     readonly={c: sorted(n) for c, n in visible(readonly).items() if n},
                                     replaced={by_class_id[i]['className']: sorted(n) for i, n in replaced.items() if i in by_class_id},
                                     rows=receiver_rows(rows), records=[e['className'] for e in entries if e.get('record')],
                                     modules=[e['className'] for e in entries if e.get('module')],
                                     **({} if module_scopes is None else dict(moduleScopes=sorted(module_scopes)))))
        found, taken, groups = defaultdict(dict), {}, defaultdict(list)
        for request in requests:
            row = results.get(request['key'])
            settled = row and row['ok'] and settle_uses(row.get('uses') or {}, taken)[1] is None
            if settled and request['kind'] == 'method':
                found[request['entry']['className']][request['name']] = dict(returns=row['returns'], params=row['params'])
            if settled and request['kind'] == 'static':
                found[request['entry']['className'] + ':static'][request['name']] = dict(returns=row['returns'], params=row['params'])
            if request['kind'] in ('get', 'set'):
                groups[request['entry']['className'], request['name']].append((request['kind'], row if settled else None))
        typed, getters = defaultdict(dict), defaultdict(dict)
        for (cls, name), group in groups.items():
            kinds = {kind for kind, _ in group}
            types = {row['returns'] if kind == 'get' else setter_type(row) for kind, row in group if row}
            if (kinds == {'get', 'set'} and all(row for _, row in group) and property_type(types)
                    and all(row['returns'] == 'void' for kind, row in group if kind == 'set')):
                typed[cls][name] = property_type(types)
            # A property with only a getter is read through the component's read-only property; converted code
            # never writes it (strict JavaScript would throw).
            if kinds == {'get'} and all(row for _, row in group) and property_type(types):
                typed[cls][name] = property_type(types)
                getters[cls][name] = True
        if found == known and typed == properties:
            break
        known, properties, readonly = found, typed, getters
    taken = {}
    for request in requests:
        entry, result = request['entry'], results.get(request['key'], {'ok': False, 'unresolved': 'not analyzed'})
        method = dict(name=request['name'], kind=request['kind'], className=entry['className'], start=request['start'])
        names, reason = settle_uses(result.get('uses') or {}, taken) if result['ok'] else (None, None)
        if result['ok'] and reason:
            result = dict(ok=False, unresolved=reason)
        if result['ok']:
            entry['nativeMethods'].append(dict(method, marker=result['marker'], returns=result['returns'],
                                               params=result['params'], body=fill(result['body'], names),
                                               uses=result.get('uses') or {},
                                               **({'sourceBody': fill(result['sourceBody'], names), 'sourceConstruct': True}
                                                  if result.get('sourceBody') else {})))
        else:
            entry['hostMethods'].append(dict(name=request['name'], kind=request['kind'], start=request['start'],
                                             unresolved=result['unresolved']))
    for entry in entries:
        settle_accessors(entry)
        # Its methods its converted code reads as values; a class that leaves the host gets a shared function each.
        entry['methodValues'] = sorted({name for m in entry['nativeMethods'] for name in METHOD_VALUE.findall(m['body'])})
    # Every class another class extends, planned or not: a subclass's instances run the base's constructor and find
    # its methods on the base prototype, so the base keeps that prototype in the host.
    extended = {identity for row in rows for identity in chain(row)[1:]}
    mark_exits(source_path, entries, by_id, extended, frames, dispatched)
    return entries


# A converted body reading one of its class's prototype methods as a value.
METHOD_VALUE = re.compile(r'SourceNodes\.Current\.Method\("[^"]*", "([^"]+)"\)')
# Static value kinds the class shell keeps without a function body.
SHELL_VALUES = frozenset({'number', 'string', 'bool', 'null', 'undefined', 'new'})
# A converted body reading a member of the source object by name, or by a computed key.
SELF_MEMBER = re.compile(r'SourceNodes\.Current\.Self\(this\), "([^"]+)"')
SELF_KEY = re.compile(r'\.(?:Index|SetKey|InvokeKey|Has)\(SourceNodes\.Current\.Self\(this\), (?!")')


def exit_blocker(entry, row, bases):
    """Why a class keeps its prototype in the host, or None when only the lifecycle can reach its members."""
    if row is None:
        return 'class not found'
    # A member the typed decision lowering already made native whole keeps its function on the prototype, where
    # every call and the lifecycle find it.
    decided = {m['name'] for m in entry['hostMethods'] if m.get('unresolved') == 'lowered as a typed decision'}
    if any(m.get('unresolved') != 'lowered as a typed decision' for m in entry['hostMethods']):
        return 'members remain in the host'
    if not entry['nativeMethods']:
        return 'no converted members'
    if entry['classId'] in bases or entry.get('hasSubclasses'):
        return 'another class extends it'
    if entry.get('base') or entry.get('inherited'):
        return 'it extends another source class'
    # Names a method decorator may have replaced stay on the prototype as forwards (see ``prototype_kept``), so the lifecycle
    # and every call find what the decorator left there. An accessor among them would lose its function.
    own = {m['name'] for m in row.get('methods') or ()}
    decorated = decorator_replaced(row) & own
    if any(m['name'] in decorated and m['kind'] != 'method' for m in entry['nativeMethods']):
        return 'a method decorator wraps an accessor'
    # Literal and constructed static values stay on the class shell the host keeps, and so do converted static
    # methods, as forwards; other static methods, and values that may hold functions, are host function bodies.
    converted = {m['name'] for m in entry['nativeMethods'] if m['kind'] == 'static'}
    if any(not (s.get('kind') == 'static_method' and s['name'] in converted) and
           (s.get('kind') != 'static_value' or (s.get('value') or {}).get('kind') not in SHELL_VALUES)
           for s in row.get('statics') or ()):
        return 'static methods live on the host class'
    # The source object stays (the scene instantiates the shell) and keeps its field accessors and the engine
    # members; only its own methods leave the prototype. A body reaching one of them through it, or reading a
    # computed member, keeps the class in the host.
    reached = sorted({name for m in entry['nativeMethods'] for name in SELF_MEMBER.findall(m['body'])} & (own - decorated - decided))
    # Its own converted methods read, called or replaced through the source object: once the class leaves, the
    # shared function for each is on the prototype, which those reads and calls find, and an assignment shadows it
    # on the instance as in JavaScript. A lifecycle method is not shared: the lifecycle would run it twice.
    methods = {m['name'] for m in entry['nativeMethods'] if m['kind'] == 'method'} - LIFECYCLE
    if reached and set(reached) <= methods:
        entry['selfReached'] = reached
        reached = []
    if reached:
        return 'a converted body reaches its own methods through the source object: ' + ', '.join(reached)
    if any(SELF_KEY.search(m['body']) for m in entry['nativeMethods']):
        return 'a converted body reads a computed member of the source object'
    return None


def mark_exits(source_path, entries, by_id, bases, frames=(), dispatched=frozenset()):
    """Set ``exit`` on each class that can leave the host, ``exitBlocked`` with the reason on the others.

    A class leaves the host when every member and the constructor converted, it takes part in no inheritance, its
    bodies never need the source object, and nothing outside its own span names its members, its script or its
    binding, other than calls to its methods by name, which the shared functions on the prototype then answer. The host then keeps only the class shell the scene data instantiates; the lifecycle calls the
    component directly.
    """
    ends = {frame['script']: frame.get('end') for frame in frames or ()}
    scan = []
    for entry in entries:
        if entry.get('record'):
            # A plain class keeps its prototype: its methods forward to static C# methods.
            continue
        row = by_id.get(entry['classId'])
        entry['exit'] = False
        blocker = exit_blocker(entry, row, bases)
        if blocker:
            entry['exitBlocked'] = blocker
            continue
        # Methods serialized data calls by name (button handlers, animation events): once the class leaves the host,
        # the glue puts the function shared for each on the prototype, where the engine looks them up.
        # A name a method decorator may have replaced keeps its prototype function, which every lookup finds.
        entry['dispatched'] = sorted((({m['name'] for m in entry['nativeMethods'] if m['kind'] == 'method'} & set(dispatched))
                                      | set(entry.get('selfReached', ()))) - prototype_kept(entry))
        members = sorted({m['name'] for m in entry['nativeMethods'] if m['kind'] in ('method', 'get', 'set')} - LIFECYCLE - prototype_kept(entry))
        frame = row.get('frame') or {}
        scan.append(dict(cls=entry['className'], start=row['start'], end=row['end'], members=members,
                         strings=sorted({*members, entry['className'], frame.get('script') or entry['className']}),
                         binding=row.get('binding'), frameBegin=frame.get('begin', row['start']),
                         frameEnd=ends.get(frame.get('script')) or row['end'], uuid=frame.get('uuid')))
    if not scan:
        return
    from .class_shapes import receiver_rows
    found = run_converter(source_path, [], {}, {}, {}, extra=dict(scan=scan, rows=receiver_rows(by_id.values()))).get('#references', {})
    counts, direct, sites = found.get('counts', {}), found.get('direct', {}), found.get('sites', {})
    spans = converted_spans(entries, by_id)
    for entry in entries:
        if 'exitBlocked' in entry or entry.get('record'):
            continue
        reached = sorted(name for name, n in counts.get(entry['className'], {'?': 1}).items() if n)
        # Code outside the class calling its methods by name on receivers it cannot prove: once the class leaves the
        # host, the shared function for each goes on the prototype, as for methods serialized data calls, so such a
        # call on an instance of this class runs its component's method and one on another class is untouched.
        methods = {m['name'] for m in entry['nativeMethods'] if m['kind'] == 'method'} - LIFECYCLE
        # A property it converted, read or written by name from outside: its accessor functions stay on the
        # prototype and forward to the component's property.
        accessors = {m['name'] for m in entry['nativeMethods'] if m['kind'] in ('get', 'set')}
        # The class named by its name (`getComponent("Name")`, an event handler's component): whatever finds an
        # instance that way may call any of its methods or properties, so all of them stay shared on the prototype.
        named = {entry['className'], (by_id.get(entry['classId']) or {}).get('frame', {}).get('script') or entry['className']}
        if reached and set(reached) & named and set(reached) - named <= methods | accessors:
            reached = sorted(methods | accessors)
        if reached and set(reached) <= methods | accessors:
            # A name the prototype keeps (a decorated method) already has its function there: nothing to share.
            called = sorted(set(reached) & methods - prototype_kept(entry))
            entry['dispatched'] = sorted(set(entry.get('dispatched', ())) | set(called))
            if called:
                entry['calledByName'] = called
            if set(reached) & accessors:
                entry['sharedAccessors'] = sorted(set(reached) & accessors)
            reached = []
        if reached:
            entry['exitBlocked'] = 'referenced outside the class: ' + ', '.join(reached)
            # The first references (byte offsets in the source), for the class's work package.
            entry['exitReferences'] = sites.get(entry['className'], [])
        else:
            entry['exit'] = True
            # Calls whose receiver the source proves an instance of this class: the drafts call the component;
            # one inside a converted function is converted code's, which calls through the services facade.
            entry['directCalls'] = [dict(call, converted=True) if inside(spans, call['at']) else call
                                    for call in direct.get(entry['className'], [])]


def converted_spans(entries, by_id):
    """Byte spans of the functions converted to C#, sorted."""
    spans = []
    for entry in entries:
        row = by_id.get(entry['classId']) or {}
        # Prototype methods, accessors and static methods; constructors (a component's, or a plain class's `init`).
        ends = {m.get('start'): m.get('end') for m in [*row.get('methods', []), *row.get('statics', [])] if m.get('start') is not None}
        ctor = row.get('constructor') or {}
        for method in entry.get('nativeMethods', []):
            start = ctor.get('start') if method['kind'] in ('constructor', 'init') else method.get('start')
            end = ctor.get('end') if method['kind'] in ('constructor', 'init') else ends.get(start)
            if start is not None and end:
                spans.append((start, end))
    return sorted(spans)


def inside(spans, at):
    from bisect import bisect_right
    i = bisect_right(spans, (at, float('inf'))) - 1
    return any(start <= at < end for start, end in spans[max(0, i - 8):i + 1])


def run_converter(source_path, requests, fields, known, references, tables=None, ctors=None, extra=None):
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    payload = json.dumps(dict(methods=[{k: r[k] for k in ('key', 'start', 'kind', 'name')} for r in requests],
                              fields=fields, known=known, refs=references, tables=tables or {}, ctors=ctors or {},
                              **(extra or {}))).encode()
    proc = subprocess.run([node_executable(), str(CONVERTER), str(source_path)], input=payload,
                          capture_output=True, timeout=600, env=env)
    if proc.returncode:
        lines = proc.stderr.decode(errors='replace').splitlines()
        at = next((i for i, line in enumerate(lines) if re.match(r'\w*Error\b|FATAL ERROR', line)), max(0, len(lines) - 6))
        raise ValueError('Cannot convert source methods: ' + '\n'.join(re.sub(r'\(.*[\\/]', '(', line)[:300] for line in lines[at:at + 6]))
    return {row['key']: row for row in map(json.loads, proc.stdout.decode().splitlines())}


def property_type(types):
    """The C# type of a property whose accessors deal in these types: their one type, or a source value when one
    accessor deals in source values and the other in one typed kind; that side converts at the boundary (a typed
    getter's value is boxed, a number setter converts its value once on entry, as a forward does). None otherwise."""
    if None in types or not types <= {'double', 'bool', 'string', 'value'}:
        return None
    if len(types) == 1:
        return next(iter(types))
    return 'value' if len(types) == 2 and 'value' in types else None


def setter_type(row):
    """Type of the value a setter takes; None for a setter that ignores it and declares no parameter."""
    return row['params'][0]['type'] if row['params'] else None


def settle_accessors(entry):
    """A property moves with both accessors, of one type; otherwise both stay in the host."""
    accessors = defaultdict(list)
    for method in entry['nativeMethods']:
        if method['kind'] in ('get', 'set'):
            accessors[method['name']].append(method)
    kept = []
    for method in entry['nativeMethods']:
        if method['kind'] not in ('get', 'set'):
            kept.append(method)
            continue
        if method['kind'] == 'set' and not method['params']:
            entry['hostMethods'].append(dict(name=method['name'], kind='set', start=method.get('start'),
                                             unresolved='setter without a parameter'))
            continue
        group = accessors[method['name']]
        declared = [m for m in entry['hostMethods'] if m['name'] == method['name'] and m['kind'] in ('get', 'set')]
        types = {m['returns'] for m in group if m['kind'] == 'get'} | {setter_type(m) for m in group if m['kind'] == 'set'}
        # JavaScript ignores what a setter returns; a C# set accessor cannot return a value.
        returning = any(m['kind'] == 'set' and m['returns'] != 'void' for m in group)
        typ = property_type(types)
        # A setter whose getter the typed decisions made native whole: the getter stays in the property descriptor
        # in the host; the setter becomes a component method its descriptor function forwards to, and converted
        # code reads and writes the property through the source object, as JavaScript would.
        if (method['kind'] == 'set' and len(group) == 1 and not returning and declared and
                all(m.get('unresolved') == 'lowered as a typed decision' and m['kind'] == 'get' for m in declared)):
            method['setterOnly'] = True
            kept.append(method)
            continue
        if declared or returning or typ is None:
            entry['hostMethods'].append(dict(name=method['name'], kind=method['kind'], start=method.get('start'),
                                             unresolved='property accessors do not move together'))
        else:
            method['propertyType'] = typ
            kept.append(method)
    entry['nativeMethods'] = kept


def record_script(namespace, entry, data_assembly=None):
    """A plain source class's converted methods: static methods taking the source object, which keeps every field."""
    usings = ([f'using SourceData = {data_assembly};', ''] if data_assembly and uses_data(entry.get('nativeMethods', [])) else [])
    lines = [*usings, f'namespace {namespace}', '{',
             f'    // Methods of the plain source class {entry["className"]}. Its source object keeps every field; each',
             '    // method takes that object as __source, and the host prototype forwards to it.',
             f'    public static class {entry["className"]}', '    {']
    def declare(method, pad):
        params = ', '.join(['object __source'] + [CS_TYPE[p['type']] + ' ' + p['name'] for p in method['params']])
        returns = 'void' if method['returns'] == 'void' else CS_TYPE[method['returns']]
        what = {'static': 'static method', 'init': 'constructor'}.get(method['kind'], 'method')
        return [f'{pad}// Source {what} {entry["className"]}.{method["name"]}.',
                f'{pad}public static {returns} {cs_member(method["name"])}({params})', pad + '{', method['body'], pad + '}', '']
    for method in entry.get('nativeMethods', []):
        if method['kind'] != 'static':
            lines += declare(method, '        ')
    statics = [m for m in entry.get('nativeMethods', []) if m['kind'] == 'static']
    if statics:
        # Static methods take the class they are called on as __source, beside the instance methods of one name.
        lines += ['        public static class Statics', '        {']
        for method in statics:
            lines += declare(method, '            ')
        lines += ['        }', '']
    if lines[-1] == '':
        lines.pop()
    lines += ['    }', '}', '']
    return '\n'.join(lines)


def members(entry, hidden=frozenset()):
    """C# members for a component's converted methods and properties. A name in ``hidden`` belongs to a base
    component too; the member hides it, so each forward calls the member of the class it was converted from."""
    out, done = [], set()
    for method in entry.get('nativeMethods', []):
        name = method['name']
        # A static method lives in the nested Statics class, which hides nothing.
        new = 'new ' if (name in hidden or name in HIDEABLE) and method['kind'] != 'static' else ''
        if method['kind'] == 'constructor':
            out += [f'        // Field writes of the source constructor of {entry["script"]}, made when the component attaches.',
                    f'        public {new}void {cs_member(name)}()', '        {', method['body'], '        }', '']
            if method.get('sourceBody'):
                # Writes on the source object itself: made as it is constructed, attached or not.
                out += [f'        // Writes of the source constructor of {entry["script"]} on fields its source object keeps.',
                        f'        public static {new}void {SOURCE_CONSTRUCT}(object __source)', '        {', method['sourceBody'], '        }', '']
            continue
        if method['kind'] == 'method':
            params = ', '.join(CS_TYPE[p['type']] + ' ' + p['name'] for p in method['params'])
            out += [f'        // Source method {entry["script"]}.{name}.',
                    f'        public {new}{"void" if method["returns"] == "void" else CS_TYPE[method["returns"]]} {cs_member(name)}({params})',
                    '        {', method['body'], '        }', '']
            continue
        if method.get('setterOnly'):
            param = method['params'][0]
            out += [f'        // Source setter {entry["script"]}.{name}; its getter stays in the host.',
                    f'        public {new}void {SETTER_PREFIX}{cs_member(name).lstrip("@")}({CS_TYPE[param["type"]]} {param["name"]})',
                    '        {', method['body'], '        }', '']
            continue
        if method['kind'] == 'static' or name in done:
            continue
        done.add(name)
        group = {m['kind']: m for m in entry['nativeMethods'] if m['name'] == name and m['kind'] in ('get', 'set') and not m.get('setterOnly')}
        typ = next((m['propertyType'] for m in group.values() if m.get('propertyType')), None) or \
            (group['get']['returns'] if 'get' in group else group['set']['params'][0]['type'])
        out += [f'        // Source property {entry["script"]}.{name}.', f'        public {new}{CS_TYPE[typ]} {cs_member(name)}', '        {']
        if 'get' in group:
            out += ['            get', '            {', indent(group['get']['body']), '            }']
        if 'set' in group:
            parameter, given = group['set']['params'][0]['name'], group['set']['params'][0]['type']
            # A number setter of a source-value property converts its value once on entry, as a forward does.
            read = 'SourceServices.Current.Number(value)' if given == 'double' and typ == 'value' else 'value'
            out += ['            set', '            {', f'                {CS_TYPE[given]} {parameter} = {read};',
                    indent(group['set']['body']), '            }']
        out += ['        }', '']
    statics = [m for m in entry.get('nativeMethods', []) if m['kind'] == 'static']
    if statics:
        # Static methods take the class they are called on as __source, beside the instance members of one name.
        out += ['        public static class Statics', '        {']
        for method in statics:
            params = ', '.join(['object __source'] + [CS_TYPE[p['type']] + ' ' + p['name'] for p in method['params']])
            out += [f'            // Source static method {entry["script"]}.{method["name"]}.',
                    f'            public static {"void" if method["returns"] == "void" else CS_TYPE[method["returns"]]} '
                    f'{cs_member(method["name"])}({params})', '            {', indent(method['body']), '            }', '']
        out += ['        }', '']
    return out


def indent(body):
    return '\n'.join('    ' + line if line else line for line in body.split('\n'))


def used(owners, kind):
    rows = []
    for owner in owners:
        for method in owner.get('methods', []):
            rows.extend((method.get('uses') or {}).get(kind, []))
    return rows


def constants_script(namespace, owners):
    """The constant namespace values converted methods use, as nested static classes of literals."""
    tree = {}
    for constant in used(owners, 'constants'):
        node = tree.setdefault(binding_name(constant['name'], constant['start']), {})
        for key in constant['path'][:-1]:
            node = node.setdefault(key, {})
        node[constant['path'][-1]] = (constant['type'], constant['value'])
    if not tree:
        return None

    def literal(kind, value):
        if kind == 'string':
            return json.dumps(value, ensure_ascii=False)
        if kind == 'bool':
            return 'true' if value else 'false'
        return repr(float(value))

    def render(name, node, pad, source=None):
        out = ([pad + '// Source constant namespace ' + source + '.'] if source else []) + [pad + 'public static class ' + name, pad + '{']
        for key in sorted(node):
            value = node[key]
            if isinstance(value, dict):
                out += render(cs_key(key), value, pad + '    ')
            else:
                out.append(f'{pad}    public const {CS_TYPE[value[0]]} {cs_key(key)} = {literal(*value)};')
        return out + [pad + '}']
    sources = {binding_name(c['name'], c['start']): c['name'] for c in used(owners, 'constants')}
    lines = ['namespace ' + namespace, '{', '    // Values of source constant namespaces, as the source program defines them.',
             '    public static class Constants', '    {']
    for name in sorted(tree):
        lines += render(name, tree[name], '        ', sources[name])
    return '\n'.join(lines + ['    }', '}', ''])


def uses_data(methods):
    """Whether converted methods read C# data tables (batch 4)."""
    return any((m.get('uses') or {}).get('data') for m in methods)


# Data records passed back to source code: the source record each C# record copies (undefined for none found).
DATA_OPERATIONS = (
    ('object SourceRecord(object record);',
     'public object SourceRecord(object record) => record == null ? (object){v}.Undefined : global::Grea.DataTableMirror.SourceOf(record);'),
)


def uses_services(owners):
    """Whether converted methods reach the source runtime through the services facade."""
    return bool(used(owners, 'services')) or any((m.get('uses') or {}).get('values') for o in owners for m in o.get('methods', []))


def uses_labels(owners):
    """Whether converted methods call a recognized label manager's getLabel (the framework's localization, F2)."""
    return any((m.get('uses') or {}).get('labels') for o in owners for m in o.get('methods', []))


LABELS = r"""using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using Grea.Game.Contracts;

namespace @@NAMESPACE@@
{
    // A recognized source label manager mirrored into the standard framework's localization. The host installs
    // accessors on the manager's `labelData` and `language`, so each table and language the source assigns reaches
    // Labels as well, and the source and converted code share one label table.
    public sealed class SourceLabelMirror
    {
        public readonly Localization Labels = new Localization(Array.Empty<string>(), language => null);
        // Keys whose source value is not a string: the source method decides what those give.
        public readonly HashSet<string> Others = new HashSet<string>(StringComparer.Ordinal);
        // The source functions the fast path stands for, captured when the mirror was installed.
        public object GetLabel, Initialize;
        // A truthy `language`: the source has chosen one, and `initialize()` does nothing more.
        public bool Language;
        // `labelData` is an object whose own entries were read; otherwise every call goes to the source.
        public bool Readable;
    }

    public static class SourceLabels
    {
        // Set by the host: installs the accessors on a manager and returns its mirror, or null when it cannot.
        public static Func<object, SourceLabelMirror> Install;
        static readonly ConditionalWeakTable<object, SourceLabelMirror> mirrors = new ConditionalWeakTable<object, SourceLabelMirror>();
        static readonly SourceLabelMirror none = new SourceLabelMirror();
        // Calls answered from the framework's labels, for reports and probes.
        public static int Answered;

        // `manager.getLabel`, looked up before the arguments run as JavaScript does.
        public readonly struct Call
        {
            public readonly object Manager, Method, Function;
            public readonly bool Initializes;
            public Call(object manager, object method, object function, bool initializes)
            { Manager = manager; Method = method; Function = function; Initializes = initializes; }
        }

        public static Call Look(object manager, bool initializes) =>
            new Call(manager, SourceServices.Current.Method(manager, "getLabel"), SourceServices.Current.Member(manager, "getLabel"), initializes);

        // What `manager.getLabel(key, ...args)` returns: from the framework's labels when the source method would
        // compute exactly that, else from the source method itself.
        public static object Get(Call call, object[] arguments) =>
            TryLabel(call, arguments, out var text) ? text : SourceServices.Current.Invoke(call.Method, arguments);

        // The source method collects its arguments, runs `initialize()` (nothing once a language is chosen), reads
        // `labelData[key]`, gives null for a falsy text and otherwise replaces each `{i}` in turn with String(argument).
        // Only string keys, string texts and primitive arguments take this path; a key the table lacks may still be
        // found along the prototype chain, so it goes to the source.
        static bool TryLabel(Call call, object[] arguments, out object text)
        {
            text = null;
            if (Install == null || call.Manager == null || arguments.Length == 0 || !(arguments[0] is string key)) return false;
            var mirror = mirrors.GetValue(call.Manager, manager => Install(manager) ?? none);
            if (!mirror.Readable || !mirror.Language || !ReferenceEquals(call.Function, mirror.GetLabel)) return false;
            if (call.Initializes && !ReferenceEquals(SourceServices.Current.Member(call.Manager, "initialize"), mirror.Initialize)) return false;
            if (mirror.Others.Contains(key)) return false;
            var found = mirror.Labels.TextOf(key);
            if (found == null) return false;
            if (found.Length == 0) { Answered++; return true; }
            var values = new string[arguments.Length - 1];
            for (int i = 1; i < arguments.Length; i++)
            {
                var value = arguments[i];
                if (!(value == null || value is string || value is bool || value is double || value is int || value is long || value is float ||
                      ReferenceEquals(value, SourceServices.Current.Undefined))) return false;
                values[i - 1] = (string)SourceServices.Current.Add("", value);
            }
            text = LabelTemplate.Format(found, values);
            Answered++;
            return true;
        }
    }
}
"""


def uses_events(owners):
    """Whether converted methods call a recognized event emitter (the framework's EventBus, F1)."""
    return any((m.get('uses') or {}).get('events') for o in owners for m in o.get('methods', []))


EVENTS = r"""using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;

namespace @@NAMESPACE@@
{
    // A recognized source event emitter after the host moved its subscriptions into the standard framework's
    // EventBus: the functions now standing in its on/off/offByContext/emit/once/clear, and the operation they run.
    public sealed class SourceEventBridge
    {
        public readonly Dictionary<string, object> Functions = new Dictionary<string, object>(StringComparer.Ordinal);
        public Func<string, object[], object> Direct;
        public bool Ready;
    }

    public static class SourceEvents
    {
        // Set by the host: moves an emitter's subscriptions into an EventBus and installs the forwarding functions;
        // null when it cannot.
        public static Func<object, SourceEventBridge> Install;
        static readonly ConditionalWeakTable<object, SourceEventBridge> bridges = new ConditionalWeakTable<object, SourceEventBridge>();
        static readonly SourceEventBridge none = new SourceEventBridge();
        // Calls answered from the EventBus directly, for reports and probes.
        public static int Answered;

        public readonly struct Call
        {
            public readonly object Method, Function;
            public readonly string Name;
            public readonly SourceEventBridge Bridge;
            public Call(string name, object method, object function, SourceEventBridge bridge) { Name = name; Method = method; Function = function; Bridge = bridge; }
        }

        // `emitter.name`: the bridge installs first, then the method is looked up as JavaScript does.
        public static Call Look(object emitter, string name)
        {
            var bridge = emitter != null && Install != null ? bridges.GetValue(emitter, e => Install(e) ?? none) : none;
            return new Call(name, SourceServices.Current.Method(emitter, name), SourceServices.Current.Member(emitter, name), bridge);
        }

        // The method's result: from the EventBus when the method is still the bridge's own, else from the method.
        public static object Run(Call call, object[] arguments)
        {
            if (call.Bridge.Ready && call.Bridge.Functions.TryGetValue(call.Name, out var own) && ReferenceEquals(own, call.Function))
            {
                Answered++;
                return call.Bridge.Direct(call.Name, arguments);
            }
            return SourceServices.Current.Invoke(call.Method, arguments);
        }
    }
}
"""


def events_script(namespace, owners):
    return EVENTS.replace('@@NAMESPACE@@', namespace) if uses_events(owners) else None


# The host side of SourceEvents: the emitter's subscriptions move, in their order, into an EventBus; then its
# methods are replaced by host functions running the same operations on that bus, so source and converted code
# share one set of subscriptions. Keys follow a JavaScript Map (strings by value, numbers by SameValueZero, others by
# identity); subscribers are compared by callback and context as findCallback does; a failing subscriber is logged and
# the others still run.
HOST_EVENTS = r"""static readonly string[] EmitterMethods = { "on", "off", "offByContext", "emit", "once", "clear" };
static readonly object NoCallback = new object();
static readonly System.Runtime.CompilerServices.ConditionalWeakTable<object, object> eventKeyIds = new System.Runtime.CompilerServices.ConditionalWeakTable<object, object>();
static int nextEventKey;

static {c}.SourceEventBridge InstallEvents(object emitter)
{
    try
    {
        object map = {v}.Index(emitter, "events");
        if (!{v}.InstanceOf(map, {v}.GlobalValue("Map"))) return null;
        var bus = new Grea.Game.Contracts.EventBus();
        bus.Failed = (error, index, subscriber) => {v}.LogSink("error", "--> " + index + "# subscriber failed: " + {v}.DescribeThrown((object){v}.Caught(error)));
        {v}.InvokeMember(map, "forEach", new object[] { {v}.HostFunction(2, (self, args) =>
        {
            object list = args[0], key = args.Length > 1 ? args[1] : {v}.Undefined;
            int count = (int){v}.ToNumber({v}.Length(list));
            for (int i = 0; i < count; i++)
            {
                object item = {v}.Index(list, i);
                object fn = {v}.Index(item, "fn"), ctx = {v}.Index(item, "ctx");
                bus.Append(EventKey(key), fn ?? NoCallback, ctx, Subscriber(fn, ctx), () => ContextName(ctx), () => NodeId(ctx));
            }
            return {v}.Undefined;
        }) });
        var bridge = new {c}.SourceEventBridge();
        bridge.Direct = (name, args) => EmitterCall(bus, name, args);
        foreach (string name in EmitterMethods)
        {
            string method = name;
            object function = {v}.HostFunction(name == "on" ? 4 : name == "off" || name == "once" ? 3 : name == "emit" ? 2 : name == "clear" ? 0 : 1,
                (self, args) => EmitterCall(bus, method, args));
            bridge.Functions[name] = function;
        }
        foreach (var pair in bridge.Functions) {v}.SetNamed(emitter, pair.Key, pair.Value, false);
        bridge.Ready = true;
        return bridge;
    }
    catch (Exception error)
    {
        UnityEngine.Debug.LogWarning("GREA events: the source event emitter keeps its own subscriptions: " + error.GetBaseException().Message);
        return null;
    }
}

static object EventArg(object[] args, int index) => index < args.Length ? args[index] : (object){v}.Undefined;

static object EmitterCall(Grea.Game.Contracts.EventBus bus, string name, object[] args)
{
    switch (name)
    {
        case "on":
        {
            object fn = EventArg(args, 1), ctx = EventArg(args, 2);
            bus.Subscribe(EventKey(EventArg(args, 0)), fn ?? NoCallback, ctx, Subscriber(fn, ctx), () => ContextName(ctx), () => NodeId(ctx));
            break;
        }
        case "off":
        {
            object fn = EventArg(args, 1);
            if ({v}.Truth(fn)) bus.Unsubscribe(EventKey(EventArg(args, 0)), fn, EventArg(args, 2));
            else bus.Unsubscribe(EventKey(EventArg(args, 0)), null, null);
            break;
        }
        case "offByContext":
            if ({v}.Truth(EventArg(args, 0))) bus.OffByContext(EventArg(args, 0));
            break;
        case "emit":
            bus.Emit(EventKey(EventArg(args, 0)), EventArg(args, 1));
            break;
        case "once":
        {
            string key = EventKey(EventArg(args, 0));
            object fn = EventArg(args, 1), ctx = EventArg(args, 2), token = new object();
            bus.Subscribe(key, token, ctx, payload =>
            {
                bus.Unsubscribe(key, token, ctx);
                {v}.CallFunction(fn, ctx, payload);
            }, () => ContextName(ctx), () => NodeId(ctx));
            break;
        }
        case "clear":
            bus.Clear();
            break;
    }
    return {v}.Undefined;
}

static Action<object> Subscriber(object fn, object ctx) => payload => { if ({v}.Truth(fn)) {v}.CallFunction(fn, ctx, payload); };

// A JavaScript Map key as an EventBus name.
static string EventKey(object key)
{
    if (key is string text) return "s:" + text;
    if (key == null) return "z:";
    if (ReferenceEquals(key, {v}.Undefined)) return "u:";
    if (key is bool flag) return flag ? "b:1" : "b:0";
    if (key is double || key is int || key is long || key is float) return "n:" + {v}.ToStringValue(key);
    return "o:" + eventKeyIds.GetValue(key, k => (object)(++nextEventKey));
}

// The emitter's getContextName: the context's name, else its prototype's __markClassName.
static string ContextName(object ctx)
{
    if (!{v}.Truth(ctx)) return "";
    try
    {
        object name = {v}.Index(ctx, "name");
        if ({v}.Truth(name)) return {v}.ToStringValue(name);
    }
    catch (Exception) { }
    object prototype = {v}.InvokeMember((object){v}.GlobalValue("Object"), "getPrototypeOf", new object[] { ctx });
    object marked = {v}.IsNullish(prototype) ? (object){v}.Undefined : {v}.Index(prototype, "__markClassName");
    return {v}.Truth(marked) ? {v}.ToStringValue(marked) : "";
}

// The context's node uuid, by which an emit orders its subscribers; null without a node.
static string NodeId(object ctx)
{
    if ({v}.IsNullish(ctx)) return null;
    object node = {v}.Index(ctx, "node");
    return {v}.Truth(node) ? {v}.ToStringValue({v}.Index(node, "uuid")) : null;
}
"""


def labels_script(namespace, owners):
    return LABELS.replace('@@NAMESPACE@@', namespace) if uses_labels(owners) else None


# The host side of SourceLabels: accessors on the manager's labelData and language that keep the source's own
# values and copy each assigned table's own string entries, in JavaScript order, into the mirror.
HOST_LABELS = r"""

static {c}.SourceLabelMirror InstallLabels(object manager)
{
    try
    {
        var mirror = new {c}.SourceLabelMirror();
        mirror.GetLabel = {v}.Index(manager, "getLabel");
        mirror.Initialize = {v}.Index(manager, "initialize");
        object labels = {v}.Index(manager, "labelData"), language = {v}.Index(manager, "language");
        ReadLabels(mirror, labels);
        mirror.Language = {v}.Truth(language);
        DefineLabel(manager, "labelData", () => labels, value => { labels = value; ReadLabels(mirror, value); });
        DefineLabel(manager, "language", () => language, value => { language = value; mirror.Language = {v}.Truth(value); });
        return mirror;
    }
    catch (Exception error)
    {
        UnityEngine.Debug.LogWarning("GREA labels: the source label manager keeps its own lookups: " + error.GetBaseException().Message);
        return null;
    }
}

static void ReadLabels({c}.SourceLabelMirror mirror, object labels)
{
    mirror.Others.Clear();
    mirror.Readable = !{v}.IsNullish(labels) && {v}.TypeOf(labels) == "object";
    var entries = new System.Collections.Generic.List<System.Collections.Generic.KeyValuePair<string, string>>();
    if (mirror.Readable)
        foreach (object key in {v}.EnumerableKeys(labels))
        {
            if (!(key is string name)) continue;
            if ({v}.Index(labels, name) is string text) entries.Add(new System.Collections.Generic.KeyValuePair<string, string>(name, text));
            else mirror.Others.Add(name);
        }
    mirror.Labels.Use(Grea.Game.Contracts.LabelTable.From(entries));
}

static void DefineLabel(object manager, string name, Func<object> get, Action<object> set)
{
    var descriptor = new {v}Object();
    descriptor.Add("get", {v}.HostFunction(0, (self, args) => get()));
    descriptor.Add("set", {v}.HostFunction(1, (self, args) => { set(args.Length > 0 ? args[0] : {v}.Undefined); return {v}.Undefined; }));
    descriptor.Add("enumerable", true);
    descriptor.Add("configurable", true);
    {v}.InvokeMember((object){v}.GlobalValue("Object"), "defineProperty", new object[] { manager, name, descriptor });
}
"""


def facade_members(owners):
    """One facade member per member chain and arity, in a stable order."""
    members = {}
    for service in used(owners, 'services'):
        members.setdefault((service_member(service), service['arity']), service)
    return [members[k] for k in sorted(members)]


def services_script(namespace, owners):
    """The services facade: members of source modules converted methods use, and JavaScript operations on the
    values those members return. The source runtime implements it."""
    if not uses_services(owners):
        return None
    lines = ['namespace ' + namespace, '{',
             '    // Source modules converted methods use. The source runtime implements this facade, so each member',
             '    // reaches the module object the source program would use, and each operation on a returned value',
             '    // converts it exactly where JavaScript would.', '    public interface ISourceServices', '    {']
    for service in facade_members(owners):
        params = ', '.join('object a' + str(i) for i in range(service['arity']))
        chain = '.'.join([service['name'], *service['path']])
        lines.append(f'        // {chain}' + ('(...)' if service['kind'] == 'call' else ' = ...' if service['kind'] == 'set' else ''))
        lines.append(f'        object {service_member(service)}({params});')
    lines += ['', '        // JavaScript operations on source values.']
    lines += ['        ' + declaration for declaration, _ in VALUE_OPERATIONS]
    if any(uses_data(o.get('methods', [])) for o in owners):
        lines += ['        ' + declaration for declaration, _ in DATA_OPERATIONS]
    lines += ['    }', '', '    public static class SourceServices', '    {', '        public static ISourceServices Current;', '    }', '',
              '    // What `await` waits on in a converted async function: a source value settling as a source Promise.',
              '    public abstract class SourceAwaiter : System.Runtime.CompilerServices.INotifyCompletion', '    {',
              '        public abstract bool IsCompleted { get; }', '        public abstract object GetResult();',
              '        public abstract void OnCompleted(System.Action continuation);',
              '        public SourceAwaiter GetAwaiter() => this;', '    }', '}', '']
    return '\n'.join(lines)


def host_services(writes, owners, adapter, components):
    """The runtime side of ISourceServices: each member reads its binding from the module and evaluates the chain."""
    if not uses_services(owners):
        return None
    services = facade_members(owners)
    fields = {}
    modules = [p for p in writes if re.search(r'/SourcePackage/Generated/Modules/SourceModule_[0-9a-f]+\.cs$', p)]
    for service in services:
        field = slot_field(service['name'], service['start'])
        found = [p for p in modules if re.search(r'internal dynamic ' + re.escape(field) + r' = ', writes[p].decode())]
        if len(found) != 1:
            raise ValueError('Service binding has no single module field: ' + service['name'] + ' ' + field)
        fields[field] = found[0]
    module_classes = {}
    for path in sorted(set(fields.values())):
        text = writes[path].decode()
        name = re.search(r'public sealed partial class (SourceModule_[0-9a-f]+)', text)[1]
        namespace = re.search(r'^namespace ([\w.]+)', text, re.M)[1]
        module_classes[path] = namespace + '.' + name
        construct = f'var context = new {name}();'
        if construct not in text:
            raise ValueError('Module construction differs: ' + path)
        if 'internal static ' + name + ' Current;' not in text:
            # Services reach the one module invocation; a second invocation makes them fail rather than guess.
            text = text.replace(construct, construct + ' Instances++; Current ??= context;', 1)
            text = text.replace('public sealed partial class ' + name + '\n{',
                                'public sealed partial class ' + name + '\n{\n    internal static ' + name + ' Current;\n    internal static int Instances;', 1)
            if 'internal static ' + name + ' Current;' not in text:
                raise ValueError('Module class layout differs: ' + path)
            writes[path] = text.encode()
    lines = ['using System;', '', 'namespace Grea', '{',
             '    // Implements the services facade with the source module objects and the drafts\' value model.',
             f'    public sealed class SourceHostServices : {components}.ISourceServices', '    {']
    for service in services:
        field = slot_field(service['name'], service['start'])
        module = module_classes[fields[field]]
        params = ', '.join('object a' + str(i) for i in range(service['arity']))
        args = ', '.join('a' + str(i) for i in range(service['arity']))
        target = f'(object)Module({module}.Instances, {module}.Current).{field}'
        path = list(service['path'])
        if service['kind'] == 'set':
            # A write of the module binding: its module slot, which the drafts read too; the value is the assignment's.
            lines.append(f'        public object {service_member(service)}(object a0) {{ Module({module}.Instances, {module}.Current).{field} = a0; return a0; }}')
            continue
        if service['kind'] == 'call' and not path:
            # A module function called by name, as the drafts call it.
            body = f'(object)((dynamic){target})({args})'
        else:
            last = path.pop() if service['kind'] == 'call' else None
            for key in path:
                target = f'(object){adapter}.Index({target}, "{key}")'
            body = target if last is None else f'(object){adapter}.InvokeMember({target}, "{last}", new object[] {{ {args} }})'
        lines.append(f'        public object {service_member(service)}({params}) => {body};')
    lines.append('')
    lines += ['        ' + implementation.replace('{v}', adapter).replace('{c}', components) for _, implementation in VALUE_OPERATIONS]
    if any(uses_data(o.get('methods', [])) for o in owners):
        lines += ['        ' + implementation.replace('{v}', adapter) for _, implementation in DATA_OPERATIONS]
    lines += ['', *('        ' + line for line in HOST_ASYNC.replace('{v}', adapter).replace('{c}', components).splitlines())]
    installs = [f'{components}.SourceLabels.Install = InstallLabels;'] * uses_labels(owners) + [f'{components}.SourceEvents.Install = InstallEvents;'] * uses_events(owners)
    if installs:
        lines += ['', '        public SourceHostServices() { ' + ' '.join(installs) + ' }']
    for used, text in ((uses_labels(owners), HOST_LABELS), (uses_events(owners), HOST_EVENTS)):
        if used:
            lines += ['', *('        ' + line if line else '' for line in text.replace('{v}', adapter).replace('{c}', components).splitlines())]
    lines += ['', '        static T Module<T>(int instances, T module) where T : class =>',
              '            instances == 1 ? module : throw new InvalidOperationException("GREA source service module was invoked " + instances + " times");',
              '    }', '}', '']
    writes[HOST_SERVICES] = '\n'.join(lines).encode()
    asm = 'Assets/Game/Scripts/SourcePackage/GreaRecovery.SourcePackage.asmdef'
    if asm in writes:
        spec = json.loads(writes[asm])
        spec['references'] = list(dict.fromkeys([*spec.get('references', []), components]))
        writes[asm] = encoded(spec)
    return HOST_SERVICES


def nodes_script(namespace):
    return NODES.replace('@@NAMESPACE@@', namespace)


def forwards_script(methods, base=False):
    lines = ['using System;', 'using System.Collections.Generic;', '', 'namespace Grea', '{',
             '    // Calls from the source host into methods its generated components now own. The lifecycle glue',
             '    // assigns each one when it installs the native owners.',
             '    public static class NativeMethodForwards', '    {',
             '        // Converted code calling a method on a proven receiver ("uuid.name"): the forward of a class that',
             '        // left the host.',
             '        public static readonly Dictionary<string, Func<object, object[], dynamic>> Directs =',
             '            new Dictionary<string, Func<object, object[], dynamic>>(StringComparer.Ordinal);']
    if base:
        lines.append('        // The constructor of a class that left the host: the base call only; the component writes the fields.')
        lines.append(f'        public static Func<object, object[], object, object> {BASE_FORWARD} = (self, args, function) =>')
        lines.append('            throw new InvalidOperationException("GREA native constructor not installed");')
    for method in methods:
        name = forward_name(method)
        if method['kind'] == 'constructor':
            lines.append(f'        public static Func<object, object[], object, object> {name} = (self, args, function) =>')
            lines.append(f'            throw new InvalidOperationException("GREA native constructor not installed: {method["className"]}");')
            continue
        # A dynamic result: a draft uses the call as a statement or as a value whose members it reads.
        lines.append(f'        public static Func<object, object[], dynamic> {name} = (self, args) =>')
        lines.append(f'            throw new InvalidOperationException("GREA native method not installed: {method["className"]}.{method["name"]}");')
    lines += ['    }', '}', '']
    return '\n'.join(lines)


def argument(param, index):
    """A forwarded argument: a number parameter converts once on entry, a value parameter passes unchanged."""
    if param['type'] == 'rest':
        return f'Rest(args, {index})'
    # The method reads `arguments`: all the arguments of the call, as given.
    if param['type'] == 'arguments':
        return 'args'
    return f'V.ToNumber(Arg(args, {index}))' if param['type'] == 'double' else f'Arg(args, {index})'


# Methods the source runtime's lifecycle calls by name.
LIFECYCLE = frozenset({'onLoad', 'start', 'update', 'lateUpdate', 'onEnable', 'onDisable', 'onDestroy'})


def decorator_replaced(row):
    """Prototype names a class's method decorators may have replaced: each decorated method and the lifecycle
    methods. Empty for a class without method decorators."""
    decorated = {d['name'] for d in row.get('decorated') or () if d.get('method') and not d.get('static')}
    return decorated | LIFECYCLE if decorated else set()


def glue(owners, components, records=None):
    """Lines for NativeFieldOwners.Install that point each forward at its component. Given ``records``, a plain
    class's forward lines go there instead: they need no registered class and are set before the package runs."""
    lines = []
    if any(entry.get('exit') for entry in owners):
        lines.append(f'            NativeMethodForwards.{BASE_FORWARD} = (self, args, function) => Construct(self, args, function, null);')
    for entry in owners:
        component = components + '.' + entry['className']
        # Static methods need no registered class, and module code may call them while the package loads.
        for method in entry.get('methods', []):
            if method['kind'] == 'static' and entry.get('kind') != 'record':
                (lines if records is None else records).append(forward_line(entry, method, component))
        if entry.get('exit'):
            lines.extend(own_lines(entry, component))
            continue
        for method in entry.get('methods', []):
            if method['kind'] == 'static' and entry.get('kind') != 'record':
                continue
            if method['kind'] == 'constructor':
                lines.append(f'            NativeMethodForwards.{forward_name(method)} = (self, args, function) => '
                             f'Construct(self, args, function, c => (({component})c).{CONSTRUCT}());')
                if method.get('sourceConstruct'):
                    lines.append(f'            SourceConstructor(host, {json.dumps(entry["uuid"])}, s => {component}.{SOURCE_CONSTRUCT}(s));')
                continue
            (records if records is not None and entry.get('kind') == 'record' else lines).append(forward_line(entry, method, component))
            # A lifecycle method a decorator may have wrapped keeps the host call: the wrapper runs, then the forward.
            if (method['kind'] == 'method' and method['name'] in LIFECYCLE and entry.get('kind') != 'record'
                    and method['name'] not in entry.get('replaced', ())):
                lines.append(f'            Lifecycle(host, {json.dumps(entry["uuid"])}, "{method["name"]}", '
                             f'(self, args) => NativeMethodForwards.{forward_name(method)}(self, args));')
    return lines


def forward_line(entry, method, component):
    """The glue line pointing a method's forward at its component: the receiver's component, then the member. A
    plain class's forward calls its static method with the receiver's source object."""
    if entry.get('kind') == 'record' or method['kind'] == 'static':
        args = ', '.join(['self'] + [argument(p, i) for i, p in enumerate(method['params'])])
        owner = component + '.Statics' if method['kind'] == 'static' else component
        invoke = f'{owner}.{cs_member(method["name"])}({args})'
        body = f'{{ {invoke}; return V.Undefined; }}' if method['returns'] == 'void' else f'(object){invoke}'
        return f'            NativeMethodForwards.{forward_name(method)} = (self, args) => {body};'
    call = f'Native<{component}>(self, "{entry["className"]}.{method["name"]}")'
    if method['kind'] == 'get':
        return f'            NativeMethodForwards.{forward_name(method)} = (self, args) => (object){call}.{cs_member(method["name"])};'
    if method['kind'] == 'set' and method.get('setterOnly'):
        return (f'            NativeMethodForwards.{forward_name(method)} = (self, args) => '
                f'{{ {call}.{SETTER_PREFIX}{cs_member(method["name"]).lstrip("@")}({argument(method["params"][0], 0)}); return V.Undefined; }};')
    if method['kind'] == 'set':
        return (f'            NativeMethodForwards.{forward_name(method)} = (self, args) => '
                f'{{ {call}.{cs_member(method["name"])} = '
                f'{"Arg(args, 0)" if method.get("propertyType") == "value" else argument(method["params"][0], 0)}; return V.Undefined; }};')
    args = ', '.join(argument(p, i) for i, p in enumerate(method['params']))
    invoke = f'{call}.{cs_member(method["name"])}({args})'
    body = f'{{ {invoke}; return V.Undefined; }}' if method['returns'] == 'void' else f'(object){invoke}'
    return f'            NativeMethodForwards.{forward_name(method)} = (self, args) => {body};'


def direct_methods(entry):
    """The converted methods of a class that left the host which other code calls on a proven receiver, or its own
    code reads as values: each keeps a forward."""
    called = {call['name'] for call in entry.get('directCalls', [])} | set(entry.get('methodValues', [])) | set(entry.get('dispatched', []))
    return [m for m in entry.get('methods', []) if m['kind'] == 'method' and m['name'] in called - prototype_kept(entry)]


def prototype_kept(entry):
    """Names a class that left the host keeps on its prototype: the methods a method decorator may have replaced
    (each decorated method, and the lifecycle methods it wraps to subscribe the instance), and the properties other
    code reads or writes by name. Their draft functions forward to the component, as for a class in the host, and
    the decorators wrap those: the lifecycle calls the prototype for them, and no call is pointed past it at the
    component."""
    return (set(entry.get('replaced', ())) | set(entry.get('sharedAccessors', ())) |
            {m['name'] for m in (entry.get('nativeMethods') if 'nativeMethods' in entry else entry.get('methods') or [])
             if isinstance(m, dict) and m.get('setterOnly')})


def kept_methods(entry):
    return [m for m in entry.get('methods', []) if m['kind'] in ('method', 'get', 'set') and m['name'] in prototype_kept(entry)]


# A class that left the host: its constructor keeps only the base call, shared by every such class.
BASE_FORWARD = 'Base'
ASSIGNMENT_TAIL = re.compile(r'\}\s*,\s*true\)\)\s*\)')
ACCESSOR_TAIL = re.compile(r'\}\s*,\s*true\)\)')


def prototype_assignment(text, marker, close):
    """Span of the parenthesized ``(target.prototype.name = <marker> function)`` whose function body closes at
    ``close``; raises when the draft has another shape."""
    tail = ASSIGNMENT_TAIL.match(text, close)
    i = marker - 1
    while i >= 0 and text[i].isspace():
        i -= 1
    if not tail or i < 0 or text[i] != '=':
        raise ValueError('Unexpected prototype method assignment in a generated draft at ' + str(marker))
    depth, i = 0, i - 1
    while i >= 0:
        char = text[i]
        if char == ')':
            depth += 1
        elif char == '(':
            if depth == 0:
                return i, tail.end()
            depth -= 1
        # `@lock`: a C# keyword written as a verbatim identifier.
        elif not (char.isalnum() or char in '_.$@ '):
            break
        i -= 1
    raise ValueError('Unexpected prototype method target in a generated draft at ' + str(marker))


def own_lines(entry, component):
    """A class that left the host: the lifecycle calls its component's methods, and the component makes the
    constructor's field writes when it attaches. Calls whose receiver the source proves an instance of the class
    reach the component through their forwards; nothing else calls in from the host."""
    uuid = json.dumps(entry['uuid'])
    # Other code calls these on receivers the source proves instances of the class: the drafts call the forward,
    # converted code finds it by class and name.
    lines = [forward_line(entry, method, component) for method in direct_methods(entry)]
    called = {call['name'] for call in entry.get('directCalls', [])}
    lines += [f'            NativeMethodForwards.Directs[{json.dumps(entry["uuid"] + "." + m["name"])}] = '
              f'(self, args) => NativeMethodForwards.{forward_name(m)}(self, args);'
              for m in direct_methods(entry) if m['name'] in called]
    # One shared function per forwarded method, which runs the receiver's component's method. It goes on the
    # prototype: serialized data calls methods by name, and a call whose receiver the conversion could not prove
    # still finds the method there, as in JavaScript.
    lines += [f'            MethodValue({uuid}, "{m["name"]}", {len(m["params"])}, (self, args) => '
              f'NativeMethodForwards.{forward_name(m)}(self, args));' for m in direct_methods(entry)]
    dispatched = set(entry.get('dispatched', [])) | {m['name'] for m in direct_methods(entry)}
    lines += [f'            Dispatched({uuid}, "{name}");' for name in sorted(dispatched) if name not in prototype_kept(entry)]
    for method in entry.get('methods', []):
        if method['kind'] == 'constructor':
            lines.append(f'            OwnConstructor(host, {uuid}, c => (({component})c).{CONSTRUCT}());')
            if method.get('sourceConstruct'):
                lines.append(f'            SourceConstructor(host, {uuid}, s => {component}.{SOURCE_CONSTRUCT}(s));')
        elif method['kind'] in ('method', 'get', 'set') and method['name'] in prototype_kept(entry):
            # The decorator's function on the prototype runs, then the forward to the component.
            lines.append(forward_line(entry, method, component))
        elif method['kind'] == 'method' and method['name'] in LIFECYCLE:
            args = ', '.join(argument(p, i) for i, p in enumerate(method['params']))
            invoke = f'(({component})c).{cs_member(method["name"])}({args})'
            body = f'{{ {invoke}; return V.Undefined; }}' if method['returns'] == 'void' else f'(object){invoke}'
            lines.append(f'            Own(host, {uuid}, "{method["name"]}", (c, args) => {body});')
    return lines


def lower(writes, owners, host=None, components='Grea.Presentation.Components'):
    """Replace each converted method's body in the generated drafts with its forward; returns the replaced count.

    A class that left the host (``exit``) keeps no forward: its prototype methods are removed from the drafts, so
    the source class is a shell the scene data instantiates, and its constructor keeps only the base call.
    """
    wanted = {method['marker']: method for entry in owners for method in entry.get('methods', [])}
    if not wanted:
        return 0
    exits = {entry['className'] for entry in owners if entry.get('exit')}
    # Methods of classes that left the host which their prototype keeps: forwarded like a class in the host.
    held = {m['marker'] for entry in owners if entry.get('exit') for m in kept_methods(entry)}
    replaced = set()
    for path in sorted(p for p in writes if p.endswith('.cs') and '/SourcePackage/Generated/' in p):
        text = writes[path].decode()
        if 'source-function:' not in text:
            continue
        edits = []
        for match in MARKER.finditer(text):
            method = wanted.get(int(match['offset']))
            if method is None:
                continue
            end = closing(text, match.end())
            replaced.add(method['marker'])
            if method['className'] in exits and method['kind'] in ('get', 'set') and method['marker'] not in held:
                # The accessor's function in its property descriptor: the property stays, without the function.
                tail = ACCESSOR_TAIL.match(text, end)
                if not tail:
                    raise ValueError('Unexpected accessor function in a generated draft at ' + str(method['marker']))
                adapter = re.search(r'new (\w+)Function\(', match[0])[1]
                edits.append((match.start(), tail.end(), f'((dynamic){adapter}.Undefined)'))
                continue
            if method['className'] in exits and method['kind'] not in ('constructor', 'static') and method['marker'] not in held:
                begin, stop = prototype_assignment(text, match.start(), end)
                adapter = re.search(r'new (\w+)Function\(', match[0])[1]
                edits.append((begin, stop, f'((dynamic){adapter}.Undefined)'))
                continue
            extra = f', {match["function"]}' if method['kind'] == 'constructor' else ''
            name = BASE_FORWARD if method['className'] in exits and method['kind'] == 'constructor' else forward_name(method)
            forward = (f'\nreturn global::Grea.NativeMethodForwards.{name}'
                       f'({match["receiver"]}, {match["arguments"]}{extra});\n')
            edits.append((match.end(), end, forward))
        if edits:
            parts, cursor = [], 0
            for begin, end, replacement in sorted(edits):
                if begin < cursor:
                    raise ValueError('Overlapping native method forwards in ' + path)
                parts.extend([text[cursor:begin], replacement])
                cursor = end
            writes[path] = (''.join(parts) + text[cursor:]).encode()
    missing = sorted(set(wanted) - replaced)
    if missing:
        names = [forward_name(wanted[m]) for m in missing]
        raise ValueError('Generated drafts lack the bodies of converted methods: ' + ', '.join(names))
    direct = direct_calls(writes, owners)
    forwarded = [wanted[m] for m in sorted(wanted) if wanted[m]['className'] not in exits]
    forwarded += [m for entry in owners if entry.get('exit')
                  for m in direct_methods(entry) + kept_methods(entry) + [m for m in entry.get('methods', []) if m['kind'] == 'static']]
    writes[FORWARDS] = forwards_script(sorted(forwarded, key=lambda m: m['marker']), base=bool(exits)).encode()
    if host:
        host_services(writes, owners, host['namespace'] + '.' + host['valueAdapter'], components)
    return len(replaced) + direct


# A member call the drafts mark with the component class its receiver is proven to be (code_draft_render).
COMPONENT_CALL = re.compile(r'/\* source-call:(?P<uuid>[^\s.]+)\.(?P<name>[A-Za-z_$][\w$]*)@(?P<at>\d+) \*/'
                            r'(?P<adapter>[\w.:]+)\.InvokeMember\(\(object\)\(')


def direct_calls(writes, owners):
    """Point each marked call on a class that left the host at its method's forward; returns the count.

    The call ``V.InvokeMember((object)(receiver), "name", args)`` becomes ``NativeMethodForwards.Class_name(receiver,
    args)``: the receiver's component runs the method, as the prototype lookup would have found it. Raises when a
    call the export counted is missing from the drafts, since the class's prototype no longer has the method.
    """
    targets = {(entry['uuid'], m['name']): m for entry in owners if entry.get('exit') for m in direct_methods(entry)}
    # A call inside a converted function is converted code's own, made through the services facade.
    expected = {call['at'] for entry in owners if entry.get('exit') for call in entry.get('directCalls', [])
                if not call.get('converted')}
    if not targets:
        return 0
    found = set()
    for path in sorted(p for p in writes if p.endswith('.cs') and '/SourcePackage/Generated/' in p):
        text = writes[path].decode()
        if 'source-call:' not in text:
            continue
        # Inner calls first: a receiver or an argument may itself be a marked call.
        for match in reversed(list(COMPONENT_CALL.finditer(text))):
            method = targets.get((match['uuid'], match['name']))
            if method is None:
                continue
            receiver_end = matching(text, match.end() - 1)
            name = ', ' + json.dumps(match['name']) + ', '
            if not text.startswith(name, receiver_end + 1):
                raise ValueError('Unexpected marked component call in a generated draft at ' + match['at'])
            call_end = matching(text, match.end() - len('(object)(') - 1)
            receiver = text[match.end() - len('(object)('):receiver_end + 1]
            arguments = text[receiver_end + 1 + len(name):call_end]
            text = (text[:match.start()] + f'global::Grea.NativeMethodForwards.{forward_name(method)}'
                    f'({receiver}, {arguments})' + text[call_end + 1:])
            found.add(int(match['at']))
        writes[path] = text.encode()
    missing = sorted(expected - found)
    if missing:
        raise ValueError('Generated drafts lack calls on components that left the host at: ' + ', '.join(map(str, missing)))
    return len(found)


def matching(text, start):
    """Index of the parenthesis that closes the one at ``start``; strings, characters and comments are skipped."""
    depth = 0
    for token in PAREN_TOKEN.finditer(text, start):
        if token[0] == '(':
            depth += 1
        elif token[0] == ')':
            depth -= 1
            if depth == 0:
                return token.start()
    raise ValueError('Unclosed generated call')


PAREN_TOKEN = re.compile(r'@"(?:[^"]|"")*"|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/|[()]')


def closing(text, start):
    """Index of the brace that closes the block opened just before ``start``."""
    depth = 1
    for token in TOKEN.finditer(text, start):
        if token[0] == '{':
            depth += 1
        elif token[0] == '}':
            depth -= 1
            if depth == 0:
                return token.start()
    raise ValueError('Unclosed generated function body')
