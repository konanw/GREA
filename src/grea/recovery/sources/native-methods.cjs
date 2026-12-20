// Lower source class methods to typed C# when every leaf resolves. Never load or execute the source program.
// stdin: {"methods": [{"key", "start", "kind", "name"}], "fields": {"<key>": {"<field>": "double"|"bool"|"string"}}}
// argv[2]: source path (byte offsets in "start"). stdout: one JSON object per method:
//   {"key", "ok": true, "body", "returns": "void"|"double"|"bool"|"string"|"value", "params": [...], "uses"}
//   {"key", "ok": false, "unresolved": "<first leaf that does not resolve>"}
// Leaves: the class's own typed fields and converted methods, locals, literals, Math functions, engine node members
// through Grea.Presentation.Components.SourceNodes, cc.view.getVisibleSize(), constant namespaces, and members of
// module bindings through the SourceServices facade. What a service returns is a source value that native code
// uses only through the facade's JavaScript operations. Everything else stays in the host, which keeps the source
// behavior exact.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = fs.readFileSync(process.argv[2], 'utf8');
const ast = acorn.parse(source, {ecmaVersion: 'latest', allowReturnOutsideFunction: true, allowHashBang: true});

// UTF-8 byte offset of every UTF-16 index: requests and draft markers count bytes.
const byteAt = new Float64Array(source.length + 1);
{
    let bytes = 0;
    for (let i = 0; i < source.length; i++) {
        byteAt[i] = bytes;
        const code = source.charCodeAt(i);
        if (code < 0x80) bytes += 1;
        else if (code < 0x800) bytes += 2;
        else if (code >= 0xd800 && code <= 0xdbff) { byteAt[i + 1] = bytes; bytes += 4; i++; }
        else bytes += 3;
    }
    byteAt[source.length] = bytes;
}
const wanted = new Map(request.methods.map(m => [m.start, m]));
// Data tables the export moves to C# (batch 4): {global: {table: {kind, key, lookups, fields: {name: {type, cs}}}}}.
const TABLES = request.tables || {};
// Class identities and bases ({className: {uuid, base}}), and each class's converted methods before any override
// filter ({className: {name: {returns, params}}}): super calls resolve against these.
const ancestryOf = request.ancestry || {}, declared = request.declared || {};
// Each class's prototype names its method decorators may have replaced ({className: [name]}).
const replacedOf = request.replaced || {};
// Each class's prototype methods that its own code may read as values ({className: [name]}): never written on an
// instance, and no field shares the name.
const methodValues = request.methodValues || {};
// Each class's converted properties ({className: {name: type}}): read and written as the component's C# property.
const accessorsOf = request.accessors || {};
// Properties of a class with only a getter: read as the component's property, never written by converted code.
const readonlyOf = Object.fromEntries(Object.entries(request.readonly || {}).map(([c, names]) => [c, new Set(names)]));
// Byte starts of the module functions whose declarations the host keeps in module slots (the code stage's module
// environments); without them every outer function binding is taken for a module binding.
const moduleScopes = request.moduleScopes ? new Set(request.moduleScopes) : null;
const COMPOUND = new Set(['+=', '-=', '*=', '/=', '%=', '|=', '&=', '^=', '<<=', '>>=', '>>>=']);
// Plain classes (not components) converted as static C# methods on the source object, which keeps every field:
// `this` is the method's `__source` parameter and the class's own converted methods are static calls.
const records = new Set(request.records || []);
// Plain-class entries standing for a module's own functions: no class around them, the module's bindings are slots.
const modules = new Set(request.modules || []);
// Calls whose receiver the source proves an instance of a registered class (component-receivers.cjs), by the byte
// offset of the called name: converted code makes them through the facade's Direct, which reaches the component
// once that class has left the host.
let typedCallsAt = null;
const typedCall = property => {
    if (!request.rows || request.scan) return null;
    if (!typedCallsAt) typedCallsAt = new Map(require('./component-receivers.cjs')({ast, byteAt, source, bindings: sourceBindings, rows: request.rows})
        .calls().map(c => [c.at, c]));
    return typedCallsAt.get(byteAt[property.start]) || null;
};
let currentClass = null;
// The method being converted: its name and kind.
let currentMethod = null;
// Assignments and updates of each binding in the program, counted once on first use.
let writeCounts = null;
function bindingWrites() {
    if (writeCounts) return writeCounts;
    writeCounts = new Map();
    const stack = [ast];
    while (stack.length) {
        const node = stack.pop();
        if (!node || typeof node.type !== 'string') continue;
        const target = node.type === 'AssignmentExpression' ? node.left : node.type === 'UpdateExpression' ? node.argument : null;
        if (target?.type === 'Identifier') {
            const binding = sourceBindings.resolve(target);
            if (binding) writeCounts.set(binding, (writeCounts.get(binding) || 0) + 1);
        }
        for (const key in node) {
            if (key === 'type' || key === 'start' || key === 'end') continue;
            const value = node[key];
            if (Array.isArray(value)) value.forEach(v => stack.push(v)); else if (value && typeof value.type === 'string') stack.push(value);
        }
    }
    return writeCounts;
}
const sourceBindings = require('./source-bindings.cjs')(ast, byteAt);

// A label manager, which the standard framework's localization serves (F2): a module binding holding a static class
// whose `getLabel(key, ...args)` collects its arguments, may call `this.initialize()`, reads `this.labelData[key]` and
// returns null for a falsy text, else `X.substitute(text, args)`. That substitute's array branch replaces each
// numbered placeholder `{i}` in turn with String.replace. `labelData` starts as `{}` and is only ever replaced, never
// written into, so a mirror of each table assigned to it stays exact. The bindings of the manager and of X are never
// reassigned and the source assigns `.substitute` once. What the runtime still checks on each call (that getLabel
// and initialize are the original functions, a language is set, the text and the arguments are primitives) is the
// fast path's own condition; any other call goes to the source method.
const LABEL_GET = /\.getLabel=function\((\w+)\)\{for\(var(\w+)=\[\],(\w+)=1;\3<arguments\.length;\3\+\+\)\2\[\3-1\]=arguments\[\3\];(this\.initialize\(\);)?var(\w+)=this\.labelData\[\1\];return\5\?\5=([A-Za-z_$][\w$]*)\.substitute\(\5,\2\):null;\}/;
const LABEL_SUBSTITUTE = /\.substitute=function\((\w+)\)\{for\(var(\w+)=\[\],(\w+)=1;\3<arguments\.length;\3\+\+\)\2\[\3-1\]=arguments\[\3\];if\(null==\1\|\|""==\1\)return"";var[\w$,=]*;switch\([\w$]+\(\2\[0\]\)\)\{case"number":case"boolean":case"string":.*?break;case"object":if\(\2\[0\]instanceofArray\)for\((\w+)=\((\w+)=\2\[0\]\)\.length,(\w+)=0;\6<\4;\6\+\+\)\1=\1\.replace\(newRegExp\("\\\\\{"\+\6\+"\\\\\}","gm"\),\5\[\6\]\);else\{/;
const LABEL_WRITES = /labelData(?:\[[^\]]*\]|\.[A-Za-z_$][\w$]*)(?:=(?!=)|\+=|-=|\+\+|--)/;
let labelFacts = null;
function labelSourceFacts() {
    if (labelFacts) return labelFacts;
    const flat = source.replace(/\s+/g, '');
    const reassigned = new Set();
    (function walk(n) {
        if (!n || typeof n.type !== 'string') return;
        const target = n.type === 'AssignmentExpression' ? n.left : n.type === 'UpdateExpression' ? n.argument : null;
        if (target && target.type === 'Identifier') { const b = sourceBindings.resolve(target); if (b) reassigned.add(b); }
        for (const key of Object.keys(n)) {
            const v = n[key];
            if (Array.isArray(v)) v.forEach(walk); else if (v && typeof v.type === 'string' && key !== 'parent') walk(v);
        }
    })(ast);
    labelFacts = {flat, writesInto: LABEL_WRITES.test(flat), substitutes: (flat.match(/\.substitute=/g) || []).length, reassigned};
    return labelFacts;
}
// A global event emitter, which the standard framework's EventBus serves (F1): a module binding holding a static
// class with `events = new Map()` whose on/off/offByContext/emit/once/clear, findCallback, insertSort and
// getContextName have the shapes below (subscriptions by callback and context, kept sorted by context name;
// emits run a snapshot sorted by the context node's uuid, a failing subscriber is logged). The source never
// reassigns the binding, reads it by a computed key, or touches its events map, helpers or methods outside its
// own body, so the runtime can move its subscriptions into an EventBus and answer every method from it.
const EMITTER_SHAPES = [
    /\.on=function\((\w+),(\w+),(\w+),(\w+)\)\{var(\w+)=this\.events\.get\(\1\)\|\|\[\];-1==this\.findCallback\(\5,\2,\3\)&&\(this\.insertSort\(\5,\2,\3,\4\),this\.events\.set\(\1,\5\)\);\}/,
    /\.off=function\((\w+),(\w+),(\w+)\)\{if\(\2\)\{var(\w+)=this\.events\.get\(\1\);if\(\4\)\{var(\w+)=this\.findCallback\(\4,\2,\3\);\5>=0&&\(\4\.splice\(\5,1\),\4\.length<=0&&this\.events\.delete\(\1\)\);\}\}elsethis\.events\.delete\(\1\);\}/,
    /\.offByContext=function\((\w+)\)\{var(\w+)=this;\1&&this\.events\.forEach\(function\((\w+),(\w+)\)\{for\(var(\w+)=\3\.length;\5--;\)\3\[\5\]\.ctx===\1&&\3\.splice\(\5,1\);0===\3\.length&&\2\.events\.delete\(\4\);\}\);\}/,
    /\.emit=function\((\w+),(\w+)\)\{var(\w+)=Array\.from\(this\.events\.get\(\1\)\|\|\[\]\);\3&&\(\3\.sort\(function\(\w+,\w+\)\{[^{}]*?\.ctx\)[^{}]*?\.node[^{}]*?return(\w+)&&(\w+)\?\4\.uuid\.localeCompare\(\5\.uuid\):\4\?1:\5\?-1:0;\}\),\3\.forEach\(function\((\w+),\w+\)\{var[\w,]*;try\{\6&&\6\.fn&&\6\.fn\.call\(\6\.ctx,\2\);\}catch\(\w+\)\{/,
    /\.once=function\((\w+),(\w+),(\w+)\)\{var(\w+)=this,(\w+)=function\5\((\w+)\)\{\4\.off\(\1,\5,\3\),\2\.call\(\3,\6\);\};this\.on\(\1,\5,\3\);\}/,
    /\.clear=function\(\)\{this\.events\.clear\(\);\}/,
    /\.getContextName=function\((\w+)\)\{if\(!\1\)return"";try\{var(\w+)=\1\.name;if\(\2\)return\2;\}catch\(\w+\)\{\}var(\w+)=Object\.getPrototypeOf\(\1\);return\(null==\3\?void0:\3\.__markClassName\)\|\|"";\}/,
    /\.insertSort=function\((\w+),(\w+),(\w+),(\w+)\)\{for\(var(\w+)=this\.getContextName\(\3\),(\w+)=0;\6<\1\.length;\6\+\+\)\{var(\w+)=this\.getContextName\(\1\[\6\]\.ctx\);if\(\5\.localeCompare\(\7\)<0\)returnvoid\1\.splice\(\6,0,\{fn:\2,ctx:\3,methodName:\4\}\);\}\1\.push\(\{fn:\2,ctx:\3,methodName:\4\}\);\}/,
    /\.findCallback=function\((\w+),(\w+),(\w+)\)\{for\(var(\w+)=\1\.length,(\w+)=0;\5<\4;\5\+\+\)\{var(\w+)=\1\[\5\];if\(\6\.fn===\2&&\6\.ctx===\3\)return\5;\}return-1;\}/,
    /\.events=newMap\(\)/,
];
const EMITTER_METHODS = new Set(['on', 'off', 'offByContext', 'emit', 'once', 'clear']);
const EMITTER_INTERNALS = new Set([...EMITTER_METHODS, 'events', 'findCallback', 'insertSort', 'getContextName']);
let emitterUses = null;
// Member accesses of each module binding outside a given range: {binding -> [{name, computed, write}]}.
function bindingMembers() {
    if (emitterUses) return emitterUses;
    emitterUses = new Map();
    (function walk(n, parentNode) {
        if (!n || typeof n.type !== 'string') return;
        if (n.type === 'MemberExpression' && n.object.type === 'Identifier') {
            const b = sourceBindings.resolve(n.object);
            if (b) {
                const write = parentNode && (parentNode.type === 'AssignmentExpression' && parentNode.left === n ||
                                             parentNode.type === 'UpdateExpression' && parentNode.argument === n);
                const list = emitterUses.get(b) || [];
                list.push({start: n.start, name: n.computed ? null : n.property.name, computed: n.computed, write});
                emitterUses.set(b, list);
            }
        }
        for (const key of Object.keys(n)) {
            const v = n[key];
            if (Array.isArray(v)) v.forEach(c => walk(c, n)); else if (v && typeof v.type === 'string') walk(v, n);
        }
    })(ast, null);
    return emitterUses;
}
const emitters = new Map();
function eventEmitter(binding) {
    if (!binding) return false;
    if (emitters.has(binding)) return emitters.get(binding);
    let found = false;
    const init = binding.kind === 'var' && binding.node && binding.node.type === 'VariableDeclarator' ? binding.node.init : null;
    const text = init ? source.slice(init.start, init.end).replace(/\s+/g, '') : '';
    if (init && EMITTER_SHAPES.every(shape => shape.test(text)) && !labelSourceFacts().reassigned.has(binding)) {
        const outside = (bindingMembers().get(binding) || []).filter(u => u.start < init.start || u.start >= init.end);
        found = !outside.some(u => u.computed || (u.name !== null && (u.write ? EMITTER_INTERNALS.has(u.name) : EMITTER_INTERNALS.has(u.name) && !EMITTER_METHODS.has(u.name))));
    }
    emitters.set(binding, found);
    return found;
}
const labelManagers = new Map();
// The manager's recognized shape ({initialize}) or null.
function labelManager(binding) {
    if (!binding) return null;
    if (labelManagers.has(binding)) return labelManagers.get(binding);
    let found = null;
    const init = binding.kind === 'var' && binding.node && binding.node.type === 'VariableDeclarator' ? binding.node.init : null;
    const text = init ? source.slice(init.start, init.end).replace(/\s+/g, '') : '';
    const get = LABEL_GET.exec(text);
    if (get && /\.labelData=\{\}[,;]/.test(text)) {
        const facts = labelSourceFacts();
        let id = null;
        (function walk(n) {
            if (id || !n || typeof n.type !== 'string') return;
            if (n.type === 'MemberExpression' && !n.computed && n.property.name === 'substitute' && n.object.type === 'Identifier' && n.object.name === get[6]) { id = n.object; return; }
            for (const key of Object.keys(n)) { const v = n[key]; if (Array.isArray(v)) v.forEach(walk); else if (v && typeof v.type === 'string') walk(v); }
        })(init);
        const helper = id && sourceBindings.resolve(id);
        const helperInit = helper && helper.kind === 'var' && helper.node && helper.node.init;
        // The runtime mirror is installed on first use, so the methods it stands for must be the ones written here:
        // the source never assigns the manager's getLabel or initialize, nor writes the manager by a computed key.
        const name = binding.name.replace(/[$]/g, '\\$&');
        const replaced = new RegExp('(^|[^\\w$.])' + name + '(\\.(getLabel|initialize)=(?!=)|\\[)').test(facts.flat);
        if (helperInit && !replaced && !facts.writesInto && facts.substitutes === 1 && !facts.reassigned.has(binding) && !facts.reassigned.has(helper) &&
            LABEL_SUBSTITUTE.test(source.slice(helperInit.start, helperInit.end).replace(/\s+/g, '')))
            found = {initialize: !!get[4]};
    }
    labelManagers.set(binding, found);
    return found;
}

// Lookup tables without a prototype: a name such as `toString` or `constructor` is never one of their entries.
const table = entries => Object.assign(Object.create(null), entries);
const NODE_VALUES = table({width: 'Width', height: 'Height', scale: 'Scale', opacity: 'Opacity', x: 'X', y: 'Y', angle: 'Angle'});
const MATH = table({max: 'Max', min: 'Min', abs: 'Abs', floor: 'Floor', ceil: 'Ceiling', sqrt: 'Sqrt'});
// "value" is a source runtime value (C# object): what a service returns. Native code uses it only through the
// service facade's JavaScript operations, so every conversion happens exactly where JavaScript would make it.
const CS = table({double: 'double', bool: 'bool', string: 'string', value: 'object'});
const CS_KEYWORDS = new Set(('abstract as base bool break byte case catch char checked class const continue decimal default delegate do double ' +
    'else enum event explicit extern false finally fixed float for foreach goto if implicit in int interface internal is lock long ' +
    'namespace new null object operator out override params private protected public readonly ref return sbyte sealed short sizeof ' +
    'stackalloc static string struct switch this throw true try typeof uint ulong unchecked unsafe ushort using virtual void volatile while').split(' '));
// Locals of the method and of each closure in it. C# forbids reusing an enclosing local's name, so every local
// gets a C# name of its own.
class Scope {
    constructor(parent, taken) { this.parent = parent; this.taken = taken; this.map = new Map(); }
    find(name) { for (let s = this; s; s = s.parent) if (s.map.has(name)) return s.map.get(name); return null; }
    has(name) { return this.find(name) !== null; }
    hasOwn(name) { return this.map.has(name); }
    get(name) { const entry = this.find(name); return entry ? entry.type : undefined; }
    cs(name) { return this.find(name).cs; }
    // binding: the source binding the name declares here, when known; a use of the name that resolves to another
    // binding then does not mean this local.
    set(name, type, binding) {
        const entry = this.map.get(name);
        if (entry) { entry.type = type; if (binding) entry.binding = binding; return; }
        const base = csName(name);
        let cs = base;
        for (let k = 1; this.taken.has(cs) || /^__(self|args|sent)\d/.test(cs); k++) cs = base + '_' + k;
        this.taken.add(cs);
        this.map.set(name, {type, cs, binding});
    }
}
// A class field's C# member: a keyword becomes a verbatim identifier, as the generated component declares it.
const fieldCs = name => CS_KEYWORDS.has(name) ? '@' + name : name;
// A converted method's C# member, as the export declares it: `$` is written `_S`, a keyword verbatim.
const memberCs = name => fieldCs(name.replace(/\$/g, '_S'));
// A C# name for a JavaScript name: `$` is not a C# identifier character, keywords become verbatim identifiers.
function csName(name) {
    // `_` alone is C#'s discard, which converted code writes for values it drops.
    if (name === '_') return '__underscore';
    const plain = name.replace(/\$/g, '_S');
    return CS_KEYWORDS.has(plain) ? '@' + plain : plain;
}
// The code of a body without the closures and async bodies nested in it: their jumps and labels are their own.
function ownCode(code) {
    let previous;
    do { previous = code; code = code.replace(/\/\*<(closure|async)>\*\/(?:(?!\/\*<(?:closure|async)>\*\/)[\s\S])*?\/\*<\/\1>\*\//g, ''); } while (code !== previous);
    return code;
}
// Closure bodies do not run where the closure is created.
function outsideClosures(code) {
    let previous;
    do { previous = code; code = code.replace(/\/\*<closure>\*\/(?:(?!\/\*<closure>\*\/)[\s\S])*?\/\*<\/closure>\*\//g, ''); } while (code !== previous);
    return code;
}
const S = 'SourceServices.Current.';
const COMPARE = table({'<': 'Less', '<=': 'LessOrEqual', '>': 'Greater', '>=': 'GreaterOrEqual'});
// Code that may run source code: calls, reads (a getter may run), conversions that may call valueOf, and own
// methods. A call whose arguments may run source code resolves its method first, as JavaScript does.
const EFFECTS = /@@SVC:|SourceServices\.Current\.(?!Truthy\(|Same\(|Undefined\b|Array\(|Object\()|SourceNodes\.Current\.(?!SourceNode\(|Held\(|Self\()|this\.\w+\(/;

class Unresolved extends Error { constructor(leaf) { super(leaf); this.leaf = leaf; } }
const fail = leaf => { throw new Unresolved(leaf); };
// A parameter typed as a number by an earlier use is also used as a value: convert again with it as a value.
class Retry extends Error { constructor(name) { super(name); this.param = name; } }
// A local given values of different types: convert again with it holding source values from the start.
class Widen extends Error { constructor(binding) { super('widen'); this.binding = binding; } }

// While a method converts: whether `this` is the component (not inside a nested non-arrow function), and the
// locals that only alias it (`var e = this`, never written).
let componentThis = true, aliases = new Set();
const isAlias = n => n?.type === 'Identifier' && aliases.size > 0 && aliases.has(sourceBindings.resolve(n));
// The component itself: `this` of the method or an arrow function in it, or an alias of it.
const isSelf = n => (n?.type === 'ThisExpression' && componentThis) || isAlias(n);

function path(n) {
    if (n?.type === 'ThisExpression') return componentThis ? 'this' : null;
    if (isAlias(n)) return 'this';
    if (n?.type === 'Identifier') return n.name;
    if (n?.type === 'MemberExpression' && !n.computed) { const b = path(n.object); return b ? b + '.' + n.property.name : null; }
    if (n?.type === 'CallExpression') { const b = path(n.callee); return b ? b + '()' : null; }
    return null;
}

function number(value) {
    if (!Number.isFinite(value)) fail('non-finite literal');
    const text = String(value);
    return /[.eE]/.test(text) ? text : text + '.0';
}

function lower(fn, fields, siblings, refs, valueParams, ctor = null, widened = new Set()) {
    const uses = {constants: [], services: [], values: false, data: [], labels: false, events: false};
    const helper = name => { uses.values = true; return S + name; };
    const ancestry = ancestryOf[currentClass] || {};
    // A static method, of a plain class or a component class, runs with the class as `this`: like a plain class's
    // methods, it has no component, and its receiver is its own __source parameter.
    const plain = records.has(currentClass) || !!(currentMethod && currentMethod.kind === 'static');
    // The source object of the receiver: the component's, or a plain class method's own parameter.
    const selfCode = () => plain ? '__source' : 'SourceNodes.Current.Self(this)';
    // A C# data record is a copy of the source record: it never flows back into source code.
    const isRecord = type => typeof type === 'string' && type.startsWith('record:');
    // A C# data record leaving converted code is the source record it copies.
    const obj = v => isRecord(v.type) ? helper('SourceRecord') + '(' + v.code + ')' : v.type === 'value' ? v.code : '(object)' + v.code;
    const csType = type => isRecord(type) ? 'SourceData.' + type.slice(7) : CS[type];
    // JavaScript converts to a number here (arithmetic, comparison, Math).
    function num(v, what) {
        if (v.type === 'double') return v.code;
        if (v.type === 'value') return helper('Number') + '(' + v.code + ')';
        return fail(what + ' on ' + v.type);
    }
    // A number the engine stores as given: only a number, or a parameter the forward converts once on entry.
    function sinkNum(v, what) {
        if (v.type === 'double') return v.code;
        if (v.type === 'value' && v.param) return helper('Number') + '(' + v.code + ')';
        return fail(what + ' = ' + v.type);
    }
    // JavaScript truthiness of a test; && and || keep their short-circuit order.
    function truth(n) {
        if (n.type === 'LogicalExpression' && (n.operator === '&&' || n.operator === '||'))
            return '(' + truth(n.left) + ' ' + n.operator + ' ' + truth(n.right) + ')';
        if (n.type === 'UnaryExpression' && n.operator === '!') {
            const inner = truth(n.argument);
            return inner === 'true' ? 'false' : inner === 'false' ? 'true' : '(!' + inner + ')';
        }
        // A literal's truthiness is known: minifiers write `false` as `!1` and `true` as `!0`.
        if (n.type === 'Literal' && !n.regex) return String(Boolean(n.value));
        const v = expr(n);
        if (isRecord(v.type)) return '(' + v.code + ' != null)';
        return v.type === 'bool' ? v.code : helper('Truthy') + '(' + obj(v) + ')';
    }
    // A member chain into a constant namespace: `xu.Common.ButtonClick` is a typed constant.
    function constantChain(n) {
        const keys = [];
        let root = n;
        while (root.type === 'MemberExpression' && !root.computed) { keys.unshift(root.property.name); root = root.object; }
        if (root.type !== 'Identifier' || locals.has(root.name) || paramTypes.has(root.name)) return null;
        const binding = sourceBindings.resolve(root);
        const table = binding && sourceBindings.constant(binding);
        if (!table) return null;
        let value = table;
        for (const key of keys) { if (value === null || typeof value !== 'object' || !Object.hasOwn(value, key)) fail(path(n) + ' is not a constant'); value = value[key]; }
        const type = typeof value === 'number' ? 'double' : typeof value === 'boolean' ? 'bool' : typeof value === 'string' ? 'string' : null;
        if (!type) {
            // A nested namespace (`xu.Level`) used as a value: the object at that path, read from the module slot.
            const module = value !== null && typeof value === 'object' ? moduleBinding(root, true) : null;
            if (module) return {code: serviceRead(module, keys), type: 'value'};
            fail(path(n) + ' is not a constant value');
        }
        uses.constants.push({start: binding.start, name: binding.name, path: keys, value, type});
        return {code: '@@CONST:' + binding.start + ':' + keys.join('.') + '@@', type};
    }
    // A var or function of a module function around the class, which the host drafts keep in a module slot. The
    // program's own names and the function that defines the class (its constructor, base and decorators) are not.
    // `constants`: a namespace of literal constants counts too. Its fixed paths become C# constants; read as a value
    // (`$p[key]`), it is the object in its module slot.
    function moduleBinding(root, constants = false) {
        if (root.type !== 'Identifier' || locals.has(root.name) || paramTypes.has(root.name)) return null;
        const binding = sourceBindings.resolve(root);
        if (!binding || binding.scope.kind !== 'function' || !['var', 'function'].includes(binding.kind)) return null;
        if (!binding.scope.outer || binding.scope === classScope || isAlias(root)) return null;
        // A name the method itself declares, aliases of `this` included, is never a module.
        for (let scope = binding.scope; scope; scope = scope.outer) if (scope === methodScope) return null;
        if (!constants && sourceBindings.constant(binding)) return null;
        // The host reads a module binding from its module's slot: only a module function's own declarations have one.
        if (moduleScopes && !moduleScopes.has(binding.scope.start)) fail('outer binding without a module slot');
        return binding;
    }
    // `svc.a.b` or `svc.a.b(...)` rooted in a module binding: one facade member, evaluated by the host as the source does.
    function serviceChain(n) {
        const keys = [];
        let root = n;
        while (root.type === 'MemberExpression' && !root.computed) { keys.unshift(root.property.name); root = root.object; }
        const binding = moduleBinding(root);
        return binding ? {binding, keys} : null;
    }
    // JavaScript looks the member up before it evaluates the arguments; arguments that run no source code keep that order.
    // Arguments as C# code, and whether evaluating them runs source code.
    function callArgs(args) {
        const codes = args.map(a => isRecord(a.type) ? obj(a) : a.code);
        return {codes, effects: codes.some(code => EFFECTS.test(outsideClosures(code)))};
    }
    const array = codes => 'new object[] { ' + codes.join(', ') + ' }';
    // `target.name(args)` where the arguments run source code: the method is resolved first, as JavaScript does.
    const ordered = (target, name, codes) => helper('Invoke') + '(' + helper('Method') + '(' + target + ', ' + JSON.stringify(name) + '), ' + array(codes) + ')';
    // A write of a module binding itself: the host stores the value in the module slot the drafts read; the
    // expression is the value assigned.
    function serviceWrite(binding, code) {
        uses.services.push({start: binding.start, name: binding.name, kind: 'set', path: [], arity: 1});
        return '@@SVC:' + binding.start + ':set:@@(' + code + ')';
    }
    function serviceRead(binding, keys) {
        uses.services.push({start: binding.start, name: binding.name, kind: 'get', path: keys, arity: 0});
        return '@@SVC:' + binding.start + ':get:' + keys.join('.') + '@@()';
    }
    // TypeScript's emitted async helpers (__awaiter, __generator), recognized by shape: a call to one is a compiled
    // async function, which stays in the host until async functions get a mapping of their own.
    function helperText(binding) {
        return binding && binding.kind === 'function' && /Function/.test(binding.node.type)
            ? source.slice(binding.node.start, binding.node.end).replace(/\s+/g, '') : '';
    }
    const awaiterHelper = b => { const t = helperText(b); return /Promise\)\)/.test(t) && /\.next\(/.test(t) && /\.throw\(/.test(t); };
    const generatorHelper = b => { const t = helperText(b); return /label:0/.test(t) && /sent:/.test(t) && /trys:/.test(t); };
    const asyncHelper = b => awaiterHelper(b) || generatorHelper(b);
    // A module's own compiled helpers (__awaiter, __generator, __extends, __decorate): the drafts and the converter
    // recognize them by shape, so they stay as the host has them.
    if (modules.has(currentClass)) {
        const text = source.slice(fn.start, fn.end).replace(/\s+/g, '');
        if ((/Promise\)\)/.test(text) && /\.next\(/.test(text) && /\.throw\(/.test(text)) ||
            (/label:0/.test(text) && /sent:/.test(text) && /trys:/.test(text)) || /setPrototypeOf|__proto__|Reflect\.decorate/.test(text))
            fail('compiled helper');
    }
    const typeofHelper = b => {
        const init = b && b.kind === 'var' && b.node && b.node.type === 'VariableDeclarator' ? b.node.init : null;
        return !!(init && init.type === 'CallExpression' && init.callee.type === 'Identifier' && init.callee.name === 'require' &&
                  init.arguments.length === 1 && typeof init.arguments[0].value === 'string' &&
                  /(^|\/)@babel\/runtime\/helpers\/(esm\/)?typeof(\.js)?$/.test(init.arguments[0].value));
    };
    function service(binding, keys, kind, args) {
        if (kind === 'call' && !keys.length && asyncHelper(binding)) fail('compiled async function');
        if (kind === 'call' && keys.length === 1 && EMITTER_METHODS.has(keys[0]) && eventEmitter(binding)) {
            // A call on the recognized event emitter: the bridge installs before the method is looked up, then
            // SourceEvents answers from the framework's EventBus when the method is still the bridge's own.
            const {codes} = callArgs(args);
            uses.events = true;
            return {code: 'SourceEvents.Run(SourceEvents.Look(' + serviceRead(binding, []) + ', ' + JSON.stringify(keys[0]) + '), ' + array(codes) + ')', type: 'value'};
        }
        const labels = kind === 'call' && keys.length === 1 && keys[0] === 'getLabel' ? labelManager(binding) : null;
        if (labels) {
            // `manager.getLabel(...)` of a recognized label manager: the method is looked up before the arguments
            // run, as JavaScript does; SourceLabels answers from the framework's localization when its fast path
            // holds and calls that method otherwise.
            const {codes} = callArgs(args);
            uses.labels = true;
            return {code: 'SourceLabels.Get(SourceLabels.Look(' + serviceRead(binding, []) + ', ' + labels.initialize + '), ' + array(codes) + ')', type: 'value'};
        }
        const {codes, effects} = callArgs(args);
        if (kind === 'call' && effects) {
            // A module function or a member of a module chain, read before the arguments run.
            if (!keys.length) return {code: helper('Apply') + '(' + serviceRead(binding, []) + ', ' + array(codes) + ')', type: 'value'};
            return {code: ordered(serviceRead(binding, keys.slice(0, -1)), keys[keys.length - 1], codes), type: 'value'};
        }
        uses.services.push({start: binding.start, name: binding.name, kind, path: keys, arity: args.length});
        return {code: '@@SVC:' + binding.start + ':' + kind + ':' + keys.join('.') + '@@(' + codes.join(', ') + ')', type: 'value'};
    }
    // `config.Item` where `config` is the global a data namespace is published as, not shadowed here.
    function dataTable(n) {
        if (n.type !== 'MemberExpression' || n.computed || n.object.type !== 'Identifier') return null;
        const global = n.object.name, tables = Object.hasOwn(TABLES, global) ? TABLES[global] : null;
        if (!tables || locals.has(global) || paramTypes.has(global) || sourceBindings.resolve(n.object)) return null;
        const name = n.property.name;
        return Object.hasOwn(tables, name) ? {global, name, table: tables[name]} : null;
    }
    function record(found, code) {
        uses.data.push({global: found.global, table: found.name});
        return {code, type: 'record:' + found.global + '.' + found.name};
    }
    // `e.prototype.name.call(this, args)` with e the base the class wrapper receives: the base class's member.
    // A base component with that member converted is called as C#'s base; otherwise the base prototype's function.
    function superCall(n) {
        const callee = n.callee;
        if (callee.type !== 'MemberExpression' || callee.computed || callee.property.name !== 'call') return null;
        const member = callee.object;
        if (member.type !== 'MemberExpression' || member.computed || member.object.type !== 'MemberExpression' || member.object.computed ||
            member.object.property.name !== 'prototype' || member.object.object.type !== 'Identifier') return null;
        const base = sourceBindings.resolve(member.object.object);
        if (!base || base.kind !== 'parameter' || base.scope !== classScope) return null;
        if (!n.arguments.length || !isSelf(n.arguments[0])) fail('super call receiver');
        if (plain && !records.has(currentClass)) fail('super call in a static method');
        const name = member.property.name, rest = n.arguments.slice(1);
        for (let at = ancestry.base; at; at = (ancestryOf[at] || {}).base) {
            // A base whose method decorators may have replaced the member: its prototype holds what JavaScript calls.
            if ((replacedOf[at] || []).includes(name)) break;
            const own = Object.hasOwn(declared[at] || {}, name) && declared[at][name];
            if (!own) continue;
            // Another argument count than the converted base member: JavaScript allows it, so call the prototype's.
            const variadic = own.params.length && own.params[own.params.length - 1].type === 'rest';
            if (variadic ? rest.length < own.params.length - 1 : own.params.length !== rest.length) break;
            const args = ownArgs('super.' + name, own, rest);
            // A plain base class's method is its static method, called with this source object.
            if (plain && Object.hasOwn(declared[currentClass] || {}, at)) fail('super call base named like a member');
            const call = plain ? at + '.' + memberCs(name) + '(' + ['__source', ...args].join(', ') + ')' : 'base.' + memberCs(name) + '(' + args.join(', ') + ')';
            if (own.returns === 'void') return {code: helper('Void') + '(() => ' + call + ')', type: 'value', statement: call + ';'};
            return {code: call, type: own.returns, statement: call + ';'};
        }
        if (!ancestry.uuid) {
            // A plain class has no registration: its base is what its wrapper is called with, read from that module
            // binding; the base prototype's member is looked up when the call runs, as `e.prototype.m` is.
            const base = plain && records.has(currentClass) ? plainBase(member.object.object) : null;
            if (!base) fail('super call without the class identity');
            const fn = helper('Member') + '(' + helper('Member') + '(' + base + ', "prototype"), ' + JSON.stringify(name) + ')';
            const {codes} = callArgs(rest.map(a => expr(a)));
            return {code: ordered(fn, 'call', [selfCode(), ...codes]), type: 'value'};
        }
        const fn = helper('Member') + '(SourceNodes.Current.BasePrototype(' + JSON.stringify(ancestry.uuid) + '), ' + JSON.stringify(name) + ')';
        const {codes} = callArgs(rest.map(a => expr(a)));
        return {code: ordered(fn, 'call', [selfCode(), ...codes]), type: 'value'};
    }
    // A member of a node or label the class holds in a reference field: `this.panel.active`, `this.title.string`.
    function heldMember(n) {
        if (n.type !== 'MemberExpression' || n.computed || n.object.type !== 'MemberExpression' || n.object.computed ||
            !isSelf(n.object.object) || !Object.hasOwn(refs, n.object.property.name)) return null;
        const field = 'this.' + fieldCs(n.object.property.name), storage = refs[n.object.property.name], prop = n.property.name;
        if (storage === 'UnityEngine.GameObject' && NODE_VALUES[prop]) return {type: 'double',
            read: {code: 'SourceNodes.Current.Get(' + field + ', SourceNodeValue.' + NODE_VALUES[prop] + ')', type: 'double'},
            write: c => 'SourceNodes.Current.Set(' + field + ', SourceNodeValue.' + NODE_VALUES[prop] + ', ' + c + ');'};
        if (storage === 'UnityEngine.GameObject' && prop === 'active') return {type: 'bool',
            read: {code: 'SourceNodes.Current.Active(' + field + ')', type: 'bool'},
            write: c => 'SourceNodes.Current.SetActive(' + field + ', ' + c + ');'};
        if (storage === 'UnityEngine.UI.Graphic' && prop === 'string') return {type: 'string',
            read: {code: 'SourceNodes.Current.Text(' + field + ')', type: 'string'},
            write: c => 'SourceNodes.Current.SetText(' + field + ', ' + c + ');'};
        return null;
    }
    // Arguments to one of the class's own converted methods, by the parameter types it was converted with.
    function ownArgs(p, own, args) {
        // A rest parameter takes the arguments after the declared ones, as source values, in their order.
        const rest = own.params.length && own.params[own.params.length - 1].type === 'rest';
        const fixed = rest ? own.params.slice(0, -1) : own.params;
        if (rest) return [...ownArgs(p, {params: fixed}, args.slice(0, fixed.length)),
                          'new object[] { ' + args.slice(fixed.length).map(a => obj(expr(a))).join(', ') + ' }'];
        // Fewer arguments than parameters: JavaScript passes undefined (a number parameter then holds NaN).
        if (args.length > own.params.length) fail(p + '() arity');
        const missing = own.params.slice(args.length).map(param => param.type === 'double' ? 'double.NaN' : param.type === 'value' ? helper('Undefined') : fail(p + '() arity'));
        return [...args.map((a, i) => {
            const type = own.params[i].type;
            // A number parameter converts its argument once on entry, as the forward does.
            if (type === 'double') { const v = expr(a, true); return v.type === 'value' ? helper('Number') + '(' + v.code + ')' : sinkNum(v, p + '() argument'); }
            const v = expr(a);
            if (type === 'value') return obj(v);
            if (v.type !== type) fail(p + '() argument');
            return v.code;
        }), ...missing];
    }
    // The class's typed fields and its converted properties, both members of the component.
    const props = Object.assign(Object.create(null), accessorsOf[currentClass] || {}, fields);
    const readonly = readonlyOf[currentClass] || new Set();
    // A write to a property that has only a getter: strict JavaScript throws, so the method stays in the host.
    const writable = name => { if (readonly.has(name) && !Object.hasOwn(fields, name)) fail('write to the getter-only property ' + name); };
    // A target JavaScript evaluates without running source code: a name, or a named member of a name or of `this`.
    // A longer chain would read its inner members twice, and one of them may be a getter.
    const pureTarget = t => t.type === 'Identifier' || (t.type === 'MemberExpression' && !t.computed &&
        (t.object.type === 'Identifier' || t.object.type === 'ThisExpression' || isAlias(t.object)));
    // A method taking the call's own arguments is called through the source runtime, whose forward passes them.
    // So is a call C# cannot make directly: more arguments than parameters, or a missing boolean or string one
    // (undefined in JavaScript); the forward converts what the call passes, as for a call from other code.
    const fits = (own, args) => (own.params || []).some(q => q.type === 'rest') ||
        (args.length <= own.params.length && own.params.slice(args.length).every(q => q.type === 'double' || q.type === 'value'));
    const ownOf = (p, callee, args) => p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && Object.hasOwn(siblings, callee.property.name) &&
        !(siblings[callee.property.name].params || []).some(q => q.type === 'arguments') && fits(siblings[callee.property.name], args)
        ? siblings[callee.property.name] : null;
    if (fn.async || fn.generator) fail(fn.async ? 'async function' : 'generator');
    const params = fn.params.map(p => p.type === 'Identifier' ? p.name : fail('parameter pattern'));
    // Parameters keep their names in C#, made identifiers.
    const paramCs = new Map();
    for (const p of params) { const cs = csName(p); if ([...paramCs.values()].includes(cs)) fail('parameter name ' + p); paramCs.set(p, cs); }
    let locals = new Scope(null, new Set(paramCs.values()));
    componentThis = true; aliases = new Set();
    let depth = 0, selfName = null, caught = 0, switches = 0, argumentsParam = false;
    // Whether a body reads the function's own `arguments` (functions inside it have their own).
    function readsArguments(root) {
        let found = false;
        (function walk(n) {
            if (found || !n || typeof n.type !== 'string') return;
            if (n !== root && (n.type === 'FunctionExpression' || n.type === 'FunctionDeclaration')) return;
            if (n.type === 'Identifier' && n.name === 'arguments' && !sourceBindings.resolve(n)) { found = true; return; }
            if (n.type === 'MemberExpression' && !n.computed) return walk(n.object);
            if (n.type === 'Property' && !n.computed) return walk(n.value);
            for (const key in n) {
                if (key === 'type' || key === 'start' || key === 'end') continue;
                const value = n[key];
                if (Array.isArray(value)) value.forEach(walk); else if (value && typeof value.type === 'string') walk(value);
            }
        })(root);
        return found;
    }
    const isArguments = n => n?.type === 'Identifier' && n.name === 'arguments' && !sourceBindings.resolve(n) && argumentsParam && depth === 0;
    const paramTypes = new Map(params.map(p => [p, valueParams.has(p) ? 'value' : null]));
    // The binding each parameter declares, for uses of its name that resolve elsewhere.
    const paramBindings = new Map(fn.params.filter(p => p.type === 'Identifier').map(p => [p.name, sourceBindings.resolve(p)]));
    // Parameters known to be numbers whatever the method does with them.
    const numberParams = new Set();
    // The engine calls a component's update and lateUpdate with the frame time, a number (decided 2026-11-29): the
    // forward converts what it is given once on entry, as for any number parameter.
    if (!plain && depth === 0 && currentMethod && currentMethod.kind === 'method' && ['update', 'lateUpdate'].includes(currentMethod.name) &&
        params.length && !valueParams.has(params[0])) { paramTypes.set(params[0], 'double'); numberParams.add(params[0]); }
    // `var x;` declares x for the whole function, and compiled code often assigns it before that line (a
    // downleveled for-of, say): such names are locals from the start, holding undefined.
    const prehoisted = new Set();
    function hoistBare(root) {
        (function walk(n) {
            if (!n || typeof n.type !== 'string' || n.type === '__Raw') return;
            if (n !== root && /Function|Class/.test(n.type)) return;
            if (n.type === 'VariableDeclaration' && n.kind === 'var') for (const d of n.declarations) {
                if (d.init || d.id.type !== 'Identifier' || locals.hasOwn(d.id.name) || (depth === 0 && paramTypes.has(d.id.name))) continue;
                const binding = sourceBindings.resolve(d.id);
                if (!binding || prehoisted.has(binding)) continue;
                locals.set(d.id.name, 'value', binding);
                prehoisted.add(binding);
                lines.push({hoist: 'object ' + locals.cs(d.id.name) + ' = ' + helper('Undefined') + ';'});
            }
            for (const k in n) {
                if (k === 'type' || k === 'start' || k === 'end') continue;
                const v = n[k];
                if (Array.isArray(v)) v.forEach(walk); else if (v && typeof v.type === 'string') walk(v);
            }
        })(root);
    }
    // Strict mode decides what a failed or primitive write does: a `"use strict"` prologue here or around.
    let strict = false;
    for (let up = fn; up && !strict; up = sourceBindings.parent.get(up)) {
        const body = up.type === 'Program' ? up.body : /Function/.test(up.type) && up.body.type === 'BlockStatement' ? up.body.body : null;
        if (body) for (const item of body) { if (item.type !== 'ExpressionStatement' || !item.directive) break; if (item.directive === 'use strict') strict = true; }
    }
    const methodScope = sourceBindings.functionScope(fn);
    let classScope = modules.has(currentClass) ? null : methodScope?.outer || null;
    while (classScope && classScope.kind !== 'function') classScope = classScope.outer;
    // The class wrapper `function(e){ function i(){...} ...; return i }(base)` returns the class.
    let wrapper = sourceBindings.parent.get(fn);
    while (wrapper && !/Function/.test(wrapper.type)) wrapper = sourceBindings.parent.get(wrapper);
    // Names the wrapper returns as the class: `return i`, or a chain such as `return i = a = n([...], i)`.
    const returned = (() => {
        const items = wrapper?.body?.type === 'BlockStatement' ? wrapper.body.body : [];
        const last = items[items.length - 1];
        // A wrapper whose result nothing keeps ends with the decoration itself (`i = s = n([...], i);`): the class
        // is the constructor it declares at the end of that chain.
        const bare = last?.type === 'ExpressionStatement';
        let value = last?.type === 'ReturnStatement' ? last.argument : bare ? last.expression : null;
        if (value?.type === 'SequenceExpression') value = value.expressions[value.expressions.length - 1];
        const names = new Set();
        for (let n = value; n; ) {
            if (n.type === 'Identifier') { names.add(n.name); break; }
            if (n.type === 'AssignmentExpression' && n.operator === '=' && n.left.type === 'Identifier') { names.add(n.left.name); n = n.right; continue; }
            if (n.type === 'CallExpression' && n.arguments.length) { n = n.arguments[n.arguments.length - 1]; continue; }
            break;
        }
        if (bare) {
            // Only a chain ending at a constructor the wrapper declares names the class.
            let end = value;
            while (end && end.type !== 'Identifier') end = end.type === 'AssignmentExpression' ? end.right : end.type === 'CallExpression' ? end.arguments[end.arguments.length - 1] : null;
            end = end && end.name;
            const declared = end && items.some(i => i.type === 'FunctionDeclaration' && i.id && i.id.name === end);
            const chain = value && (value.type === 'AssignmentExpression' || value.type === 'CallExpression');
            if (!declared || !chain) return new Set();
        }
        return names;
    })();
    // A binding of the wrapper that is the class itself: its constructor declaration, or a var only ever assigned
    // the constructor or a decoration of it (`i = a = n([...], i)`). It reads as the registered source class.
    function classRef(id) {
        const binding = id.type === 'Identifier' ? sourceBindings.resolve(id) : null;
        if (!binding || binding.scope !== classScope || !returned.size || (!ancestry.uuid && !plain)) return false;
        if (binding.kind === 'function') return returned.has(binding.name);
        if (binding.kind !== 'var') return false;
        const isClass = n => (n.type === 'Identifier' && returned.has(n.name)) ||
            (n.type === 'AssignmentExpression' && n.operator === '=' && isClass(n.right)) ||
            (n.type === 'CallExpression' && n.arguments.length > 0 && isClass(n.arguments[n.arguments.length - 1]));
        let writes = 0, other = false;
        (function walk(node) {
            if (other || !node || typeof node.type !== 'string') return;
            if (node.type === 'AssignmentExpression' && node.left.type === 'Identifier' && sourceBindings.resolve(node.left) === binding) {
                writes++;
                if (node.operator !== '=' || !isClass(node.right)) other = true;
            }
            if (node.type === 'UpdateExpression' && node.argument.type === 'Identifier' && sourceBindings.resolve(node.argument) === binding) other = true;
            for (const key in node) {
                if (key === 'type' || key === 'start' || key === 'end') continue;
                const value = node[key];
                if (Array.isArray(value)) value.forEach(walk); else if (value && typeof value.type === 'string') walk(value);
            }
        })(wrapper);
        return writes > 0 && !other && !binding.node?.init;
    }
    // A plain class has no registration: the class is the module binding its wrapper's result is stored in once
    // (`var Q = function(){...}()`), read from its module slot when the expression runs.
    function plainClass() {
        const call = wrapper && sourceBindings.parent.get(wrapper);
        const holder = call && call.type === 'CallExpression' && call.callee === wrapper ? sourceBindings.parent.get(call) : null;
        const id = holder?.type === 'VariableDeclarator' && holder.init === call ? holder.id :
            holder?.type === 'AssignmentExpression' && holder.operator === '=' && holder.right === call ? holder.left : null;
        const binding = id?.type === 'Identifier' ? sourceBindings.resolve(id) : null;
        if (!binding) fail('class of a plain class');
        const writes = (holder.type === 'AssignmentExpression' ? 0 : 1) + (bindingWrites().get(binding) || 0);
        if (writes !== 1) fail('class of a plain class');
        const module = moduleBinding(id);
        if (!module) fail('class of a plain class');
        return serviceRead(module, []);
    }
    function plainBase(id) {
        const binding = sourceBindings.resolve(id);
        if (!binding || binding.kind !== 'parameter' || binding.node !== wrapper || wrapper.params[0] !== binding.id) return null;
        const call = sourceBindings.parent.get(wrapper);
        const argument = call && call.type === 'CallExpression' && call.callee === wrapper ? call.arguments[0] : null;
        const module = argument?.type === 'Identifier' ? moduleBinding(argument) : null;
        return module ? serviceRead(module, []) : null;
    }
    // A TypeScript namespace block's parameter: `!function(e){...}(ns || (ns = {}))` passes the namespace held in ns.
    function namespaceObject(id) {
        const binding = sourceBindings.resolve(id);
        if (!binding || binding.kind !== 'parameter' || binding.node.params[0] !== binding.id) return null;
        const call = sourceBindings.parent.get(binding.node);
        const arg = call && call.type === 'CallExpression' && call.callee === binding.node ? call.arguments[0] : null;
        if (!arg || arg.type !== 'LogicalExpression' || arg.operator !== '||' || arg.left.type !== 'Identifier' ||
            arg.right.type !== 'AssignmentExpression' || arg.right.left.type !== 'Identifier' || arg.right.left.name !== arg.left.name) return null;
        const module = moduleBinding(arg.left);
        return module ? serviceRead(module, []) : null;
    }
    let lines = [];
    let returns = null;

    // Loops in progress: each entry is the for loop's update as C# lines (null for while loops).
    const loops = [];
    function loop(body, update, pad) {
        let updateLines = null;
        if (update) {
            // The update as statements, rendered once so `continue` can repeat it.
            const saved = lines; lines = [];
            statement({type: 'ExpressionStatement', expression: update}, '');
            updateLines = lines.filter(l => !l.hoist).map(l => l.code);
            const hoisted = lines.filter(l => l.hoist);
            lines = saved; hoisted.forEach(h => lines.push(h));
        }
        loops.push(updateLines);
        try { statement(body, pad); } finally { loops.pop(); }
        if (updateLines) updateLines.forEach(line => lines.push({pad, code: line}));
    }
    // While a compiled async function converts: its generator state parameter, the await result and case labels.
    let generator = null;
    const isState = n => n?.type === 'Identifier' && generator && sourceBindings.resolve(n) === generator.state;
    const isVoid = n => n?.type === 'UnaryExpression' && n.operator === 'void' && n.argument.type === 'Literal';
    // `null !== e && e.apply(this, arguments) || this`, the compiled call of a constructor's base.
    const isBaseCall = n => n?.type === 'LogicalExpression' && n.operator === '||' && n.right.type === 'ThisExpression' &&
        n.left.type === 'LogicalExpression' && n.left.operator === '&&' && n.left.right.type === 'CallExpression' &&
        n.left.right.callee.type === 'MemberExpression' && !n.left.right.callee.computed && n.left.right.callee.property.name === 'apply';
    // `return o(this, void 0, void 0, function(){ ...; return r(this, function(g){ ... }); })`: TypeScript's
    // __awaiter around __generator. Returns the generator function and the declarations around it, or null.
    function asyncShape(body) {
        const last = body.body[body.body.length - 1];
        let call = last?.type === 'ReturnStatement' ? last.argument : null, leading = [];
        // `return void 0 === i && (i = 0), o(this, ...)`: the defaults run first, then the async body starts.
        if (call?.type === 'SequenceExpression') {
            leading = call.expressions.slice(0, -1).map(x => ({type: 'ExpressionStatement', expression: x}));
            call = call.expressions[call.expressions.length - 1];
        }
        const found = awaiterCall(call);
        return found && {before: [...body.body.slice(0, -1), ...leading], ...found};
    }
    // `o(this, void 0, void 0, function(){ ...; return r(this, function(g){ ... }); })` anywhere: the generator
    // function and the declarations around it, or null for another call.
    function awaiterCall(call) {
        if (!call || call.type !== 'CallExpression' || call.callee.type !== 'Identifier' || call.arguments.length !== 4) return null;
        if (!awaiterHelper(sourceBindings.resolve(call.callee))) return null;
        const [self, args, promise, wrapper] = call.arguments;
        if (!isSelf(self) || !isVoid(args) || !isVoid(promise) || wrapper.type !== 'FunctionExpression' || wrapper.params.length) fail('async function shape');
        const items = wrapper.body.body, inner = items[items.length - 1]?.argument;
        if (!inner || inner.type !== 'CallExpression' || inner.callee.type !== 'Identifier' || !generatorHelper(sourceBindings.resolve(inner.callee)) ||
            inner.arguments.length !== 2 || inner.arguments[0].type !== 'ThisExpression' || inner.arguments[1].type !== 'FunctionExpression' ||
            inner.arguments[1].params.length !== 1 || items.slice(0, -1).some(i => i.type !== 'VariableDeclaration')) fail('async function shape');
        return {declarations: items.slice(0, -1), step: inner.arguments[1]};
    }
    // A generator instruction `[op, value]`: 2 returns, 4 awaits and resumes at the next case, 3 jumps.
    function instruction(n, pad) {
        if (n.type === 'SequenceExpression') {
            n.expressions.slice(0, -1).forEach(x => statement({type: 'ExpressionStatement', expression: x}, pad));
            return instruction(n.expressions[n.expressions.length - 1], pad);
        }
        if (n.type === 'ConditionalExpression') {
            lines.push({pad, code: 'if (' + truth(n.test) + ') {'});
            instruction(n.consequent, pad + '    ');
            lines.push({pad, code: '} else {'});
            instruction(n.alternate, pad + '    ');
            lines.push({pad, code: '}'});
            return;
        }
        if (n.type !== 'ArrayExpression' || !n.elements.length || n.elements[0]?.type !== 'Literal') fail('async instruction');
        const op = n.elements[0].value, value = n.elements[1];
        // `[7]` ends a finally region: C# leaves its finally block at the closing brace.
        if (op === 7 && generator.inFinally) return;
        // C# cannot return from a finally block.
        if (op === 2 && generator.inFinally) fail('async return in finally');
        if (op === 2) { lines.push({pad, code: 'return ' + (value ? obj(expr(value)) : helper('Undefined')) + ';'}); return; }
        if (op === 4) {
            lines.push({pad, code: generator.sent + ' = await ' + helper('Await') + '(' + (value ? obj(expr(value)) : helper('Undefined')) + ');'});
            // Resuming at a finally's start leaves its try: C# runs the finally, then goes on at the end.
            const next = generator.finallyAt.has(generator.index + 1) ? generator.finallyAt.get(generator.index + 1) : generator.index + 1;
            lines.push({pad, code: 'goto ' + generator.label(next) + ';', block: generator.block});
            return;
        }
        if (op === 3 && value?.type === 'Literal' && Number.isInteger(value.value)) {
            const target = generator.finallyAt.has(value.value) ? generator.finallyAt.get(value.value) : value.value;
            lines.push({pad, code: 'goto ' + generator.label(target) + ';', block: generator.block});
            return;
        }
        fail('async operation ' + op);
    }
    // The async function as a C# async lambda; the source Promise it returns is made as __awaiter makes it.
    function compileAsync(shape) {
        const saved = {lines, returns, locals, componentThis, selfName, generator};
        depth++;
        const step = shape.step, tag = 'L' + depth + '_';
        lines = []; returns = null; locals = new Scope(locals, locals.taken); componentThis = true;
        generator = {state: sourceBindings.resolve(step.params[0]), sent: '__sent' + depth, index: 0, label: k => tag + k, block: '',
                     finallyAt: new Map(), inFinally: 0};
        try {
            lines.push({hoist: 'object ' + generator.sent + ' = null;'});
            shape.declarations.forEach(d => statement(d, ''));
            hoistBare(step.body);
            const items = step.body.body, sw = items[items.length - 1];
            if (sw?.type === 'SwitchStatement') {
                const d = sw.discriminant;
                if (d.type !== 'MemberExpression' || d.computed || d.property.name !== 'label' || !isState(d.object)) fail('async switch');
                items.slice(0, -1).forEach(item => statement(item, ''));
                const cases = sw.cases;
                cases.forEach((c, i) => { if (!c.test || c.test.type !== 'Literal' || c.test.value !== i) fail('async case order'); });
                // `g.trys.push([try, catch, finally, end])` opening a case: cases try..catch-1 are a try block, catch..end-1
                // its catch, entered with the error as the await result.
                const trysOf = c => {
                    const first = c.consequent[0];
                    let e = first?.type === 'ReturnStatement' ? first.argument : first?.type === 'ExpressionStatement' ? first.expression : null;
                    if (e?.type === 'SequenceExpression') e = e.expressions[0];
                    if (e?.type !== 'CallExpression' || e.callee.type !== 'MemberExpression' || e.callee.property.name !== 'push') return null;
                    const t = e.callee.object;
                    if (t.type !== 'MemberExpression' || t.computed || t.property.name !== 'trys' || !isState(t.object)) return null;
                    const list = e.arguments[0];
                    if (list?.type !== 'ArrayExpression') fail('async try');
                    return [0, 1, 2, 3].map(k => list.elements[k] && list.elements[k].type === 'Literal' ? list.elements[k].value : null);
                };
                // A case that returns, or throws (a catch region rethrowing what it caught), never falls into the next one.
                const ends = c => { const last = c.consequent[c.consequent.length - 1]; return last && (last.type === 'ReturnStatement' || last.type === 'ThrowStatement'); };
                const caseAt = (k, pad) => {
                    generator.index = k;
                    lines.push({pad, code: tag + k + ': ;', label: tag + k, block: generator.block});
                    cases[k].consequent.forEach(item => statement(item, pad));
                };
                const emit = (from, to, pad) => {
                    for (let k = from; k < to; ) {
                        const region = trysOf(cases[k]);
                        if (!region) { caseAt(k, pad); k++; continue; }
                        const [start, handler, finalizer, end] = region;
                        // Cases start..: the try block; handler..: its catch; finalizer..end-1: its finally, which the
                        // generator runs however the try or catch is left, as C# runs a finally block.
                        const tryEnd = handler ?? finalizer;
                        if (start !== k || !(tryEnd > start) || !(end > (finalizer ?? handler)) || end > cases.length ||
                            (handler !== null && finalizer !== null && !(finalizer > handler))) fail('async try');
                        if (!ends(cases[tryEnd - 1]) || (handler !== null && !ends(cases[(finalizer ?? end) - 1])) || !ends(cases[end - 1]))
                            fail('async try falls through');
                        const outer = generator.block, error = '__error' + (++caught), id = outer + '/' + k;
                        lines.push({pad, code: tag + k + ': ;', label: tag + k, block: outer});
                        lines.push({pad, code: 'try {'});
                        // A jump to the finally's own start leaves the try: C# runs the finally, then goes on at end.
                        if (finalizer !== null) generator.finallyAt.set(finalizer, end);
                        generator.block = id + 't';
                        generator.index = k;
                        cases[k].consequent.forEach(item => statement(item, pad + '    '));
                        emit(k + 1, tryEnd, pad + '    ');
                        if (handler !== null) {
                            lines.push({pad, code: '} catch (System.Exception ' + error + ') {'});
                            generator.block = id + 'c';
                            lines.push({pad: pad + '    ', code: generator.sent + ' = ' + helper('Caught') + '(' + error + ');'});
                            emit(handler, finalizer ?? end, pad + '    ');
                        }
                        if (finalizer !== null) {
                            lines.push({pad, code: '} finally {'});
                            generator.block = id + 'f';
                            generator.inFinally++;
                            try { emit(finalizer, end, pad + '    '); } finally { generator.inFinally--; }
                        }
                        lines.push({pad, code: '}'});
                        generator.block = outer;
                        k = end;
                    }
                };
                emit(0, cases.length, '');
            } else {
                items.forEach(item => statement(item, ''));
            }
            // Falling off the end finishes with undefined.
            lines.push({pad: '', code: 'return ' + helper('Undefined') + ';'});
            // A jump to the line right after it is a fall-through; a label no jump uses is dropped.
            for (let i = lines.length - 2; i >= 0; i--) {
                const next = lines.slice(i + 1).find(l => !l.hoist);
                if (!lines[i].hoist && next && next.label && lines[i].pad === next.pad && lines[i].code === 'goto ' + next.label + ';') lines.splice(i, 1);
            }
            const used = new Set(lines.filter(l => !l.label).flatMap(l => [...ownCode(l.code || '').matchAll(/goto (\w+);/g)].map(m => m[1])));
            const defined = new Set(lines.filter(l => l.label).map(l => l.label));
            if ([...used].some(label => !defined.has(label))) fail('async jump outside the cases');
            // C# jumps only to labels in the same or an enclosing block: never into a try or catch from outside it.
            const blockOf = new Map(lines.filter(l => l.label).map(l => [l.label, l.block || '']));
            for (const line of lines) {
                const target = (line.code || '').match(/^goto (\w+);$/)?.[1];
                if (!target) continue;
                const from = line.block || '', to = blockOf.get(target);
                if (!(from === to || from.startsWith(to + '/') || to === '' || (from.startsWith(to) && /^[\/tc]/.test(from.slice(to.length)))))
                    fail('async jump into a try block');
            }
            lines = lines.filter(l => !l.label || used.has(l.label));
            return {code: '/*<async>*/' + helper('Async') + '(async () =>\n{\n' + render(lines, '    ') + '\n})/*</async>*/', type: 'value'};
        } finally {
            ({lines, returns, locals, componentThis, selfName, generator} = saved);
            depth--;
        }
    }

    // A function expression: a source function whose body is a C# lambda. Its parameters are source values, its
    // `this` the receiver (an arrow function keeps the enclosing one), and captured locals are shared as in JavaScript.
    function closure(n) {
        if (n.async || n.generator) fail(n.async ? 'async function' : 'generator');
        const saved = {lines, returns, locals, componentThis, selfName, strict, generator};
        depth++;
        const self = '__self' + depth, args = '__args' + depth;
        lines = []; returns = null; locals = new Scope(locals, locals.taken); generator = null;
        if (n.type !== 'ArrowFunctionExpression') { componentThis = false; selfName = self; }
        try {
            let body = n.body.type === 'BlockStatement' ? n.body : {type: 'BlockStatement', body: [{type: 'ReturnStatement', argument: n.body}]};
            for (const item of body.body) { if (item.type !== 'ExpressionStatement' || !item.directive) break; if (item.directive === 'use strict') strict = true; }
            // TypeScript's rest parameter in a function of its own (not an arrow, which has no arguments): the loop
            // opening the body takes the arguments after the K declared ones from this function's argument array;
            // its index ends at K or the argument count, whichever is more.
            const rest = n.type !== 'ArrowFunctionExpression' && body.body.length ? restShape(body.body[0], n.params.length) : null;
            if (rest) {
                const K = n.params.length, raw = (code, valueType) => ({type: '__Raw', code, valueType});
                const extra = '(' + args + '.Length > ' + K + ' ? new System.ArraySegment<object>(' + args + ', ' + K + ', ' + args + '.Length - ' + K +
                    ').ToArray() : new object[0])';
                const declarations = [...rest.others,
                    {type: 'VariableDeclarator', id: rest.array.id, init: raw(helper('Array') + '(' + extra + ')', 'value')},
                    {type: 'VariableDeclarator', id: rest.index.id, init: raw('(double)System.Math.Max(' + K + ', ' + args + '.Length)', 'double')}];
                const declaration = {type: 'VariableDeclaration', kind: 'var', declarations};
                declarations.forEach(d => { d.start = d.end = body.body[0].end; });
                placed.set(declaration, {holder: body, skip: body.body[0]});
                body = {...body, body: [declaration, ...body.body.slice(1)]};
            }
            n.params.forEach((param, i) => {
                if (param.type !== 'Identifier') fail('parameter pattern');
                locals.set(param.name, 'value', sourceBindings.resolve(param));
                lines.push({hoist: 'object ' + locals.cs(param.name) + ' = ' + helper('Arg') + '(' + args + ', ' + i + ');'});
            });
            hoistBare(body);
            const shape = asyncShape(body);
            if (shape) {
                shape.before.forEach(item => statement(item, ''));
                lines.push({pad: '', code: 'return ' + compileAsync(shape).code + ';'});
            } else {
                statement(body, '');
                const last = body.body[body.body.length - 1];
                if (!last || last.type !== 'ReturnStatement') lines.push({pad: '', code: 'return ' + helper('Undefined') + ';'});
            }
            const text = render(lines, '    ');
            return {code: '/*<closure>*/' + helper('Function') + '(' + n.params.length + ', (' + self + ', ' + args + ') =>\n{\n' + text + '\n})/*</closure>*/', type: 'value'};
        } finally {
            ({lines, returns, locals, componentThis, selfName, strict, generator} = saved);
            depth--;
        }
    }

    // Whether every use of a `var` follows its declarator inside the block or switch case holding the declaration
    // (a for loop's header counts as the loop's place in it): no path then reads it before the declaration runs, so
    // a C# local of the value's type, starting at its default, never shows what JavaScript would not (undefined).
    function confined(declaration, declarator) {
        const binding = sourceBindings.resolve(declarator.id), place = placed.get(declaration);
        let holder = place ? place.holder : sourceBindings.parent.get(declaration);
        if (holder && holder.type === 'ForStatement' && holder.init === declaration) holder = sourceBindings.parent.get(holder);
        if (!holder || (holder.type !== 'BlockStatement' && holder.type !== 'SwitchCase')) return false;
        let ok = true;
        (function walk(node) {
            if (!ok || !node || typeof node.type !== 'string' || (place && node === place.skip)) return;
            if (node.type === 'Identifier' && node !== declarator.id && sourceBindings.resolve(node) === binding &&
                (node.start < declarator.end || node.end > holder.end)) { ok = false; return; }
            for (const key in node) {
                if (key === 'type' || key === 'start' || key === 'end') continue;
                const value = node[key];
                if (Array.isArray(value)) value.forEach(walk); else if (value && typeof value.type === 'string') walk(value);
            }
        })(fn.body);
        return ok;
    }

    // `var a = function a() { ... a ... }`: inside, a names the function, which is also what the local a holds as
    // long as nothing writes a again. The local's name, or null.
    function selfLocal(binding) {
        const up = sourceBindings.parent.get(binding.node);
        if (!up || up.type !== 'VariableDeclarator' || up.init !== binding.node || up.id.name !== binding.name || written(up.id)) return null;
        return up.id.name;
    }
    const selfNamed = d => d.init && d.init.type === 'FunctionExpression' && d.init.id && d.init.id.name === d.id.name &&
        mentions(d.init.body, sourceBindings.resolve(d.init.id));

    // Whether a node uses a binding anywhere inside it.
    function mentions(node, binding) {
        let found = false;
        (function walk(x) {
            if (found || !x || typeof x.type !== 'string') return;
            if (x.type === 'Identifier' && sourceBindings.resolve(x) === binding) { found = true; return; }
            for (const key in x) {
                if (key === 'type' || key === 'start' || key === 'end') continue;
                const value = x[key];
                if (Array.isArray(value)) value.forEach(walk); else if (value && typeof value.type === 'string') walk(value);
            }
        })(node);
        return found;
    }

    // Whether the method writes a local anywhere after declaring it, closures included.
    function written(id) {
        const binding = sourceBindings.resolve(id);
        let found = false;
        (function walk(node) {
            if (found || !node || typeof node.type !== 'string') return;
            if ((node.type === 'AssignmentExpression' && node.left.type === 'Identifier' && sourceBindings.resolve(node.left) === binding) ||
                (node.type === 'UpdateExpression' && node.argument.type === 'Identifier' && sourceBindings.resolve(node.argument) === binding)) { found = true; return; }
            for (const key in node) {
                if (key === 'type' || key === 'start' || key === 'end') continue;
                const value = node[key];
                if (Array.isArray(value)) value.forEach(walk); else if (value && typeof value.type === 'string') walk(value);
            }
        })(fn.body);
        return found;
    }

    function expr(n, numericSink) {
        switch (n.type) {
        case '__Raw':
            // C# the converter itself wrote (a loop's key), of a known type.
            return {code: n.code, type: n.valueType};
        case 'ThisExpression':
            // The class itself as a value is the source object of this component; inside a nested function, the receiver.
            return componentThis ? {code: selfCode(), type: 'value'} : {code: selfName, type: 'value'};
        case 'FunctionExpression':
        case 'ArrowFunctionExpression':
            return closure(n);
        case 'ArrayExpression': {
            // A new source array, built as the drafts build array literals.
            const items = n.elements.map(item => !item || item.type === 'SpreadElement' ? fail('array hole or spread') : obj(expr(item)));
            return {code: helper('Array') + '(new object[] { ' + items.join(', ') + ' })', type: 'value'};
        }
        case 'ObjectExpression': {
            const keys = [], values = [];
            for (const prop of n.properties) {
                if (prop.type !== 'Property' || prop.kind !== 'init' || prop.computed || prop.method) fail('object literal member');
                // A number key is the string JavaScript makes of it (`{1: a}` has the key "1").
                const key = prop.key.type === 'Identifier' ? prop.key.name : prop.key.type === 'Literal' && typeof prop.key.value === 'string' ? prop.key.value :
                    prop.key.type === 'Literal' && typeof prop.key.value === 'number' ? String(prop.key.value) : fail('object literal key');
                keys.push(JSON.stringify(key));
                values.push(obj(expr(prop.value)));
            }
            return {code: helper('Object') + '(new string[] { ' + keys.join(', ') + ' }, new object[] { ' + values.join(', ') + ' })', type: 'value'};
        }
        case 'Literal':
            if (typeof n.value === 'number') return {code: number(n.value), type: 'double'};
            if (typeof n.value === 'boolean') return {code: String(n.value), type: 'bool'};
            if (typeof n.value === 'string') return {code: JSON.stringify(n.value), type: 'string'};
            if (n.value === null && !n.regex) return {code: 'null', type: 'value'};
            // A regular expression literal makes a new pattern object each time it is evaluated.
            if (n.regex) return {code: helper('RegExp') + '(' + JSON.stringify(n.regex.pattern) + ', ' + JSON.stringify(n.regex.flags) + ')', type: 'value'};
            return fail('literal ' + n.raw);
        case 'Identifier': {
            if (generator && isState(n)) fail('async state');
            // A named function expression's own name (`function e(t) { ... e(t) ... }`) is the function itself; the
            // converter keeps locals by name, where an outer `e` would answer instead.
            const named = sourceBindings.resolve(n);
            if (named?.kind === 'function-name' && !(selfLocal(named) && locals.has(n.name))) fail('function expression name ' + n.name);
            // A local or parameter of this name declared for another binding (an inner name shadowing it) is not it.
            const local = locals.find(n.name);
            if (local && local.binding && named && named !== local.binding && !(named.kind === 'function-name' && selfLocal(named)))
                fail('name bound elsewhere ' + n.name);
            if (!local && paramTypes.has(n.name) && named && paramBindings.get(n.name) && named !== paramBindings.get(n.name)) fail('name bound elsewhere ' + n.name);
            if (isAlias(n)) return {code: selfCode(), type: 'value'};
            if (locals.has(n.name)) return {code: locals.cs(n.name), type: locals.get(n.name)};
            if (paramTypes.has(n.name)) {
                const type = paramTypes.get(n.name);
                const cs = paramCs.get(n.name);
                if (type === 'value') return {code: cs, type: 'value', param: true};
                // A parameter is a number where JavaScript itself would convert it: the forward converts it once.
                if (numericSink) { paramTypes.set(n.name, 'double'); return {code: cs, type: 'double'}; }
                if (type === 'double' && numberParams.has(n.name)) return {code: cs, type: 'double'};
                if (type === 'double') throw new Retry(n.name);
                paramTypes.set(n.name, 'value');
                return {code: cs, type: 'value', param: true};
            }
            if (classRef(n)) return {code: ancestry.uuid ? 'SourceNodes.Current.Class(' + JSON.stringify(ancestry.uuid) + ')' : plainClass(), type: 'value'};
            // A module binding as a value: read from its module slot when the expression runs.
            const module = moduleBinding(n, true);
            if (module) {
                if (asyncHelper(module)) fail('compiled async function');
                return {code: serviceRead(module, []), type: 'value'};
            }
            // A name no declaration binds is a global of the source runtime, such as the engine namespace `cc`.
            // The function's own arguments, as a source array of them.
            if (isArguments(n)) return {code: helper('Array') + '(__arguments)', type: 'value'};
            // A plain class's base: the class wrapper's parameter, which its call passes a module binding for.
            const base = !plain ? null : modules.has(currentClass) ? namespaceObject(n) : plainBase(n);
            if (base) return {code: base, type: 'value'};
            if (!sourceBindings.resolve(n) && n.name !== 'arguments') return {code: helper('Global') + '(' + JSON.stringify(n.name) + ')', type: 'value'};
            return fail(n.name);
        }
        case 'UnaryExpression':
            if (n.operator === '-') return {code: '(-' + num(expr(n.argument, true), '-') + ')', type: 'double'};
            if (n.operator === '!') return {code: truth(n), type: 'bool'};
            if (n.operator === 'void' && n.argument.type === 'Literal') return {code: helper('Undefined'), type: 'value'};
            // `void x` runs x, then is undefined.
            if (n.operator === 'void') return {code: helper('Seq') + '(' + obj(expr(n.argument)) + ', ' + helper('Undefined') + ')', type: 'value'};
            // `+x` is ToNumber(x).
            if (n.operator === '+') { const v = expr(n.argument, true); return {code: v.type === 'double' ? v.code : helper('Number') + '(' + obj(v) + ')', type: 'double'}; }
            // JavaScript's ToInt32 and bitwise not, as the value model computes them; the result is a number.
            if (n.operator === '~') return {code: helper('BitwiseNot') + '(' + obj(expr(n.argument)) + ')', type: 'double'};
            if (n.operator === 'typeof') {
                // An undeclared global is "undefined" rather than an error, as JavaScript makes it.
                if (n.argument.type === 'Identifier' && !locals.has(n.argument.name) && !paramTypes.has(n.argument.name) &&
                    !sourceBindings.resolve(n.argument) && !isAlias(n.argument))
                    return {code: helper('TypeOfGlobal') + '(' + JSON.stringify(n.argument.name) + ')', type: 'string'};
                return {code: helper('TypeOf') + '(' + obj(expr(n.argument)) + ')', type: 'string'};
            }
            // `delete x.k` on a source value removes the property as the host drafts do; the component's own members
            // are C# fields, which nothing removes.
            if (n.operator === 'delete' && n.argument.type === 'MemberExpression' && !isSelf(n.argument.object) && !isAlias(n.argument.object)) {
                const target = n.argument, key = target.computed ? obj(expr(target.property)) : '(object)' + JSON.stringify(target.property.name);
                return {code: helper('Delete') + '(' + obj(expr(target.object)) + ', ' + key + ')', type: 'bool'};
            }
            return fail('operator ' + n.operator);
        case 'BinaryExpression': {
            if (n.operator === '+') {
                const a = expr(n.left), b = expr(n.right);
                if (a.type === 'double' && b.type === 'double') return {code: '(' + a.code + ' + ' + b.code + ')', type: 'double'};
                if (a.type === 'string' && b.type === 'string') return {code: '(' + a.code + ' + ' + b.code + ')', type: 'string'};
                // Any other operands: JavaScript's own +. A string operand makes the result a string.
                const sum = helper('Add') + '(' + obj(a) + ', ' + obj(b) + ')';
                return a.type === 'string' || b.type === 'string' ? {code: '((string)' + sum + ')', type: 'string'} : {code: sum, type: 'value'};
            }
            if (['|', '&', '^', '<<', '>>', '>>>'].includes(n.operator))
                return {code: helper('Bitwise') + '(' + obj(expr(n.left)) + ', ' + obj(expr(n.right)) + ', ' + JSON.stringify(n.operator) + ')', type: 'double'};
            if (n.operator === 'instanceof') return {code: helper('InstanceOf') + '(' + obj(expr(n.left)) + ', ' + obj(expr(n.right)) + ')', type: 'bool'};
            if (n.operator === 'in') {
                const key = expr(n.left), owner = expr(n.right);
                return {code: helper('Has') + '(' + obj(owner) + ', ' + obj(key) + ')', type: 'bool'};
            }
            if (n.operator === '%') {
                // A remainder of two numbers is C#'s, which follows JavaScript's (the dividend's sign, NaN cases).
                const a = expr(n.left, true), b = expr(n.right, true);
                if (a.type === 'double' && b.type === 'double') return {code: '(' + a.code + ' % ' + b.code + ')', type: 'double'};
                return {code: helper('Modulo') + '(' + obj(a) + ', ' + obj(b) + ')', type: 'value'};
            }
            if (['-', '*', '/'].includes(n.operator)) {
                const a = expr(n.left, true), b = expr(n.right, true);
                return {code: '(' + num(a, n.operator) + ' ' + n.operator + ' ' + num(b, n.operator) + ')', type: 'double'};
            }
            if (COMPARE[n.operator]) {
                const a = expr(n.left, true), b = expr(n.right, true);
                if (a.type === 'double' && b.type === 'double') return {code: '(' + a.code + ' ' + n.operator + ' ' + b.code + ')', type: 'bool'};
                return {code: helper(COMPARE[n.operator]) + '(' + obj(a) + ', ' + obj(b) + ')', type: 'bool'};
            }
            if (['===', '!==', '==', '!='].includes(n.operator)) {
                const a = expr(n.left), b = expr(n.right);
                const negate = n.operator.startsWith('!');
                if (a.type === b.type && a.type !== 'value') return {code: '(' + a.code + (negate ? ' != ' : ' == ') + b.code + ')', type: 'bool'};
                const test = helper(n.operator.length === 3 ? 'Same' : 'Loose') + '(' + obj(a) + ', ' + obj(b) + ')';
                return {code: negate ? '(!' + test + ')' : test, type: 'bool'};
            }
            return fail('operator ' + n.operator);
        }
        case 'LogicalExpression': {
            if (!['&&', '||'].includes(n.operator)) fail('operator ' + n.operator);
            const a = expr(n.left), b = expr(n.right);
            if (a.type === 'bool' && b.type === 'bool') return {code: '(' + a.code + ' ' + n.operator + ' ' + b.code + ')', type: 'bool'};
            // JavaScript returns an operand: the left one decides, the right one runs only when JavaScript runs it.
            return {code: helper(n.operator === '||' ? 'Or' : 'And') + '(' + obj(a) + ', () => ' + obj(b) + ')', type: 'value'};
        }
        case 'AssignmentExpression': {
            if (n.operator === '=' && n.left.type === 'MemberExpression' && !n.left.computed) {
                // `(obj.name = v)` is v. A typed field of the class assigns natively; anything else through the runtime.
                const p = path(n.left), field = p && /^this\.[A-Za-z_$][\w$]*$/.test(p) ? props[n.left.property.name] : null;
                if (field) {
                    writable(n.left.property.name);
                    const v = expr(n.right);
                    if (field === 'value') return {code: '(this.' + fieldCs(n.left.property.name) + ' = ' + obj(v) + ')', type: 'value'};
                    if (v.type !== field) fail(p + ' = ' + v.type);
                    return {code: '(this.' + fieldCs(n.left.property.name) + ' = ' + v.code + ')', type: field};
                }
                let owner;
                try { owner = expr(n.left.object); } catch (error) { if (error instanceof Unresolved) fail((p || 'member') + ' ='); throw error; }
                if (owner.type !== 'value') fail((p || 'member') + ' =');
                const v = expr(n.right);
                return {code: helper('Assign') + '(' + owner.code + ', ' + JSON.stringify(n.left.property.name) + ', ' + obj(v) + ', ' + strict + ')', type: 'value'};
            }
            if (n.operator === '=' && n.left.type === 'Identifier' && !locals.has(n.left.name) && paramTypes.has(n.left.name)) {
                // A parameter written as a value: the value it now holds, as a number or else as a source value.
                const v = expr(n.right), type = paramTypes.get(n.left.name), cs = paramCs.get(n.left.name);
                if (type === 'double' && v.type === 'double') return {code: '(' + cs + ' = ' + v.code + ')', type: 'double'};
                if (type === 'double') throw new Retry(n.left.name);
                paramTypes.set(n.left.name, 'value');
                return {code: '(' + cs + ' = ' + obj(v) + ')', type: 'value'};
            }
            // `(a op= b)` is `(a = a op b)` on a target whose evaluation runs no source code.
            if (n.operator !== '=' && COMPOUND.has(n.operator) && pureTarget(n.left))
                return expr({type: 'AssignmentExpression', operator: '=', left: n.left, start: n.start, end: n.end,
                             right: {type: 'BinaryExpression', operator: n.operator.slice(0, -1), left: n.left, right: n.right, start: n.start, end: n.end}});
            // `(o.k op= v)` on another object: o (and the key) once, then the member read, v evaluated and combined
            // with it, the result stored; the expression is that result.
            if (n.operator !== '=' && COMPOUND.has(n.operator) && n.left.type === 'MemberExpression' && !ctor) {
                const owner = expr(n.left.object);
                if (owner.type !== 'value') fail(n.operator + ' assignment as a value');
                const key = n.left.computed ? obj(expr(n.left.property)) : null;
                const old = '__old' + (++caught);
                const v = expr({type: 'BinaryExpression', operator: n.operator.slice(0, -1), left: {type: '__Raw', code: old, valueType: 'value'},
                                right: n.right, start: n.start, end: n.end});
                const update = '(System.Func<object, object>)(' + old + ' => ' + obj(v) + ')';
                return {code: key !== null ? helper('UpdateKey') + '(' + owner.code + ', ' + key + ', ' + update + ')'
                                           : helper('UpdateMember') + '(' + owner.code + ', ' + JSON.stringify(n.left.property.name) + ', ' + update + ', ' + strict + ')',
                        type: 'value'};
            }
            // `(t = x)` on a local is the assigned value, as in JavaScript.
            if (n.operator !== '=') fail(n.operator + ' assignment as a value');
            if (n.left.type === 'MemberExpression') return memberAssignment(n);
            if (n.left.type === 'Identifier' && !locals.has(n.left.name)) {
                const module = moduleBinding(n.left);
                if (module) return {code: serviceWrite(module, obj(expr(n.right))), type: 'value'};
            }
            if (n.left.type !== 'Identifier' || !locals.has(n.left.name)) fail('assignment as a value to ' + (n.left.type === 'Identifier' ? 'an outer name' : n.left.type));
            const v = expr(n.right), type = locals.get(n.left.name), name = locals.cs(n.left.name);
            if (type === 'value') return {code: '(' + name + ' = ' + obj(v) + ')', type: 'value'};
            if (v.type !== type) throw new Widen(sourceBindings.resolve(n.left));
            return {code: '(' + name + ' = ' + v.code + ')', type};
        }
        case 'ConditionalExpression': {
            const t = truth(n.test), a = expr(n.consequent), b = expr(n.alternate);
            if (a.type === b.type) return {code: '(' + t + ' ? ' + a.code + ' : ' + b.code + ')', type: a.type};
            return {code: '(' + t + ' ? ' + obj(a) + ' : ' + obj(b) + ')', type: 'value'};
        }
        case 'MemberExpression': {
            if (isArguments(n.object) && !n.computed && n.property.name === 'length') return {code: '(double)__arguments.Length', type: 'double'};
            const p = path(n);
            if (!plain && p && p.startsWith('this.node.') && p.split('.').length === 3 && NODE_VALUES[n.property.name])
                return {code: 'SourceNodes.Current.Get(gameObject, SourceNodeValue.' + NODE_VALUES[n.property.name] + ')', type: 'double'};
            if (!plain && p === 'this.node.active') return {code: 'SourceNodes.Current.Active(gameObject)', type: 'bool'};
            const held = heldMember(n);
            if (held) return held.read;
            if (!plain && (p === 'this.node.getContentSize().width' || p === 'this.node.getContentSize().height'))
                return {code: 'SourceNodes.Current.Get(gameObject, SourceNodeValue.' + (n.property.name === 'width' ? 'Width' : 'Height') + ')', type: 'double'};
            if (p === 'cc.view.getVisibleSize().width' || p === 'cc.view.getVisibleSize().height')
                return {code: 'SourceNodes.Current.Visible' + (n.property.name === 'width' ? 'Width' : 'Height') + '()', type: 'double'};
            if (p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && props[n.property.name])
                return {code: 'this.' + fieldCs(n.property.name), type: props[n.property.name]};
            // The class's node and its reference fields are source runtime objects: values for the facade.
            // A plain class's `node` is a field of its source object.
            if (!plain && p === 'this.node') return {code: 'SourceNodes.Current.SourceNode(gameObject)', type: 'value'};
            if (p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && Object.hasOwn(refs, n.property.name))
                return {code: 'SourceNodes.Current.Held(this.' + fieldCs(n.property.name) + ')', type: 'value'};
            // One of the class's prototype methods as a value (a callback, `.bind(this)`): the function the class
            // shares for it, which keeps its identity across reads, as the prototype's function does.
            if (!plain && p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && (methodValues[currentClass] || []).includes(n.property.name))
                return {code: 'SourceNodes.Current.Method(' + JSON.stringify(ancestry.uuid) + ', ' + JSON.stringify(n.property.name) + ')', type: 'value'};
            if (!n.computed) {
                const single = dataTable(n.object);
                if (single && single.table.kind === 'single' && n.property.name === 'config')
                    return record(single, 'SourceData.' + single.global + '.' + single.name + '.config');
            }
            const constant = constantChain(n);
            if (constant) return constant;
            if (!n.computed && !dataTable(n)) {
                let target;
                try { target = expr(n.object); } catch (error) { if (error instanceof Unresolved) target = null; else throw error; }
                if (target && isRecord(target.type)) {
                    const [global, table] = target.type.slice(7).split('.');
                    const field = TABLES[global][table].fields[n.property.name];
                    if (!field) fail(p + ' is not a declared field of the data table');
                    return {code: target.code + '.' + field.cs, type: field.type};
                }
            }
            if (!n.computed) {
                const chain = serviceChain(n);
                if (chain) return service(chain.binding, chain.keys, 'get', []);
                // A member of a value a service returned: the source runtime reads it.
                let owner;
                try { owner = expr(n.object); } catch (error) { if (error instanceof Unresolved) fail(p || 'member'); throw error; }
                if (owner.type === 'value') return {code: helper('Member') + '(' + owner.code + ', ' + JSON.stringify(n.property.name) + ')', type: 'value'};
            }
            if (n.computed) {
                // `obj[key]`: the source runtime reads the key, as the drafts do.
                const owner = expr(n.object), key = expr(n.property);
                return {code: helper('Index') + '(' + obj(owner) + ', ' + obj(key) + ')', type: 'value'};
            }
            return fail(p || 'computed member');
        }
        case 'CallExpression': {
            const parent = superCall(n);
            if (parent) return parent;
            // A compiled async function started inside the method (not its whole body): its source Promise.
            const started = awaiterCall(n);
            if (started) return compileAsync(started);
            // `g.sent()`: the value the last await produced.
            if (generator && n.callee.type === 'MemberExpression' && !n.callee.computed && n.callee.property.name === 'sent' &&
                isState(n.callee.object) && !n.arguments.length) return {code: generator.sent, type: 'value'};
            const p = path(n.callee);
            const name = n.callee.type === 'MemberExpression' && !n.callee.computed ? n.callee.property.name : null;
            const own = ownOf(p, n.callee, n.arguments);
            if (own) {
                const args = ownArgs(p, own, n.arguments);
                // A converted method without a value returns undefined to JavaScript.
                const call = plain ? memberCs(name) + '(' + ['__source', ...args].join(', ') + ')' : 'this.' + memberCs(name) + '(' + args.join(', ') + ')';
                if (own.returns === 'void') return {code: helper('Void') + '(() => ' + call + ')', type: 'value'};
                return {code: call, type: own.returns};
            }
            if (p === 'Math.' + name && MATH[name]) {
                const args = n.arguments.map(a => num(expr(a, true), p));
                if ((name === 'max' || name === 'min') && args.length >= 2)
                    return {code: args.slice(1).reduce((acc, a) => 'System.Math.' + MATH[name] + '(' + acc + ', ' + a + ')', args[0]), type: 'double'};
                if (name !== 'max' && name !== 'min' && args.length === 1) return {code: 'System.Math.' + MATH[name] + '(' + args[0] + ')', type: 'double'};
                return fail(p + ' arity');
            }
            if (name !== null) {
                const found = dataTable(n.callee.object);
                if (found && found.table.kind === 'keyed' && found.table.lookups.includes(name)) {
                    if (n.arguments.length !== 1) fail(p + '() arity');
                    const v = expr(n.arguments[0]);
                    // A source value finds a record as the source Map would: only a key of the same type matches.
                    const arg = v.type === found.table.key ? v.code : v.type === 'value' ? '(object)' + v.code : fail(p + '() key ' + v.type);
                    return record(found, 'SourceData.' + found.global + '.' + found.name + '.' + name + '(' + arg + ')');
                }
            }
            if (n.callee.type === 'Identifier' && (locals.has(n.callee.name) || paramTypes.has(n.callee.name))) {
                // A function held in a local or a parameter, called with `this` undefined.
                const callee = expr(n.callee);
                if (callee.type !== 'value') fail(n.callee.name + '() on ' + callee.type);
                const {codes} = callArgs(n.arguments.map(a => expr(a)));
                return {code: helper('Apply') + '(' + callee.code + ', ' + array(codes) + ')', type: 'value'};
            }
            if (n.callee.type === 'Identifier') {
                // Babel's typeof helper (`require(".../helpers/typeof")`) is the typeof operator.
                if (!locals.has(n.callee.name) && !paramTypes.has(n.callee.name) && typeofHelper(sourceBindings.resolve(n.callee)) &&
                    n.arguments.length === 1)
                    return {code: helper('TypeOf') + '(' + obj(expr(n.arguments[0])) + ')', type: 'string'};
                const binding = moduleBinding(n.callee);
                if (binding && asyncHelper(binding)) fail('compiled async function');
                if (binding) return service(binding, [], 'call', n.arguments.map(a => expr(a)));
            }
            if (name !== null) {
                const chain = serviceChain(n.callee);
                if (chain && chain.keys.length) return service(chain.binding, chain.keys, 'call', n.arguments.map(a => expr(a)));
                // A method of a value a service returned, called with that value as `this`.
                let owner;
                try { owner = expr(n.callee.object); } catch (error) { if (error instanceof Unresolved) fail(p ? p + '()' : error.leaf); throw error; }
                // A string, number or boolean's own method (`"a ".concat(x)`, `"\t".repeat(n)`): the source runtime's.
                if (['string', 'double', 'bool'].includes(owner.type)) {
                    const {codes} = callArgs(n.arguments.map(a => expr(a)));
                    return {code: helper('Call') + '(' + obj(owner) + ', ' + JSON.stringify(name) + ', ' + array(codes) + ')', type: 'value'};
                }
                if (owner.type === 'value') {
                    const {codes, effects} = callArgs(n.arguments.map(a => expr(a)));
                    const typed = typedCall(n.callee.property);
                    if (typed && typed.name === name)
                        return {code: helper('Direct') + '(' + JSON.stringify(typed.uuid) + ', ' + JSON.stringify(name) + ', ' + owner.code + ', ' + array(codes) + ')', type: 'value'};
                    if (effects) return {code: ordered(owner.code, name, codes), type: 'value'};
                    return {code: helper('Call') + '(' + owner.code + ', ' + JSON.stringify(name) + ', ' + array(codes) + ')', type: 'value'};
                }
            }
            if (n.callee.type === 'MemberExpression' && n.callee.computed) {
                // `obj[key](args)` with `this` obj; arguments that run source code would run before the lookup here.
                const owner = expr(n.callee.object), key = expr(n.callee.property);
                const {codes, effects} = callArgs(n.arguments.map(a => expr(a)));
                if (effects) fail('computed call argument that runs source code');
                return {code: helper('InvokeKey') + '(' + obj(owner) + ', ' + obj(key) + ', ' + array(codes) + ')', type: 'value'};
            }
            if (n.callee.type !== 'MemberExpression' && n.callee.type !== 'Identifier' && n.callee.type !== 'Super') {
                // Any other callee, such as a function expression called at once: its value, called with `this` undefined.
                const callee = expr(n.callee);
                if (callee.type !== 'value') fail('call of ' + callee.type);
                const {codes} = callArgs(n.arguments.map(a => expr(a)));
                return {code: helper('Apply') + '(' + callee.code + ', ' + array(codes) + ')', type: 'value'};
            }
            if (n.callee.type === 'Identifier' && !sourceBindings.resolve(n.callee) && n.callee.name !== 'arguments') {
                // A global function such as parseInt, read before its arguments run, called with `this` undefined.
                const {codes} = callArgs(n.arguments.map(a => expr(a)));
                return {code: helper('Apply') + '(' + helper('Global') + '(' + JSON.stringify(n.callee.name) + '), ' + array(codes) + ')', type: 'value'};
            }
            return fail(p ? p + '()' : 'call of ' + n.callee.type);
        }
        case 'NewExpression': {
            const callee = expr(n.callee);
            if (callee.type !== 'value') fail('new on ' + callee.type);
            const {codes} = callArgs(n.arguments.map(a => expr(a)));
            return {code: helper('New') + '(' + callee.code + ', ' + array(codes) + ')', type: 'value'};
        }
        case 'SequenceExpression': {
            // `(a, b)` runs a, then is b.
            const items = n.expressions.map(x => expr(x)), last = items[items.length - 1];
            // A literal null has no C# type of its own; as an object, Seq's type argument is inferred.
            const tail = last.code === 'null' ? '(object)null' : last.code;
            return {code: items.slice(0, -1).reduceRight((acc, item) => helper('Seq') + '(' + obj(item) + ', ' + acc + ')', tail), type: last.type};
        }
        case 'UpdateExpression': {
            const numeric = numberTargetOrNull(n.argument);
            if (numeric) return {code: '(' + (n.prefix ? n.operator + numeric : numeric + n.operator) + ')', type: 'double'};
            return {code: valueUpdate(n), type: 'double'};
        }
        default:
            return fail(n.type);
        }
    }
    function numberTargetOrNull(n) {
        try { return numberTarget(n); } catch (error) { if (error instanceof Unresolved) return null; throw error; }
    }
    // `x++` on a source value: JavaScript converts x to a number once, stores the new number and yields the old (or
    // new) one. A local, parameter or value field is updated in place; a member of a source value through the runtime.
    function valueUpdate(n) {
        const delta = n.operator === '++' ? '1.0' : '-1.0', fn = helper(n.prefix ? 'PreIncrement' : 'PostIncrement');
        const t = n.argument, p = path(t);
        if (t.type === 'Identifier' && locals.has(t.name) && locals.get(t.name) === 'value') return fn + '(ref ' + locals.cs(t.name) + ', ' + delta + ')';
        if (t.type === 'Identifier' && !locals.has(t.name) && paramTypes.has(t.name) && paramTypes.get(t.name) !== 'double') {
            paramTypes.set(t.name, 'value');
            return fn + '(ref ' + paramCs.get(t.name) + ', ' + delta + ')';
        }
        if (p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && fields[t.property.name] === 'value') return fn + '(ref this.' + fieldCs(t.property.name) + ', ' + delta + ')';
        if (t.type === 'MemberExpression' && !t.computed) {
            const owner = expr(t.object);
            if (owner.type === 'value')
                return helper('IncrementMember') + '(' + owner.code + ', ' + JSON.stringify(t.property.name) + ', ' + delta + ', ' + n.prefix + ', ' + strict + ')';
        }
        if (t.type === 'MemberExpression' && t.computed) {
            const owner = expr(t.object);
            if (owner.type === 'value') return helper('IncrementKey') + '(' + owner.code + ', ' + obj(expr(t.property)) + ', ' + delta + ', ' + n.prefix + ')';
        }
        return fail((p || t.type) + ' is not a number the method owns');
    }
    // A number the method owns: a typed number field of the class or a number local.
    function numberTarget(n) {
        const p = path(n);
        if (p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && props[n.property.name] === 'double') { writable(n.property.name); return 'this.' + fieldCs(n.property.name); }
        if (n.type === 'Identifier' && locals.get(n.name) === 'double') return locals.cs(n.name);
        return fail((p || n.type) + ' is not a number the method owns');
    }

    // `(o[k] = v)` as a value (`(o.k = v)` is handled above): o, k and v evaluate in that order, the write follows,
    // and the value is v. A constructor's writes follow its own rules, so there it stays in the host.
    function memberAssignment(n) {
        if (ctor || !n.left.computed) fail('member assignment as a value');
        const owner = expr(n.left.object);
        if (owner.type !== 'value') fail('member assignment as a value');
        const key = expr(n.left.property);
        return {code: helper('AssignKey') + '(' + owner.code + ', ' + obj(key) + ', ' + obj(expr(n.right)) + ')', type: 'value'};
    }

    function assign(target, value) {
        const p = path(target);
        if (target.type === 'Identifier' && sourceBindings.resolve(target)?.kind === 'function-name') fail('function expression name ' + target.name);
        // `obj.name = v` on a source value: the source runtime's own write, in the method's strictness.
        const generic = v => {
            if (target.type === 'MemberExpression' && target.computed) {
                const owner = expr(target.object), key = expr(target.property);
                return helper('SetKey') + '(' + obj(owner) + ', ' + obj(key) + ', ' + obj(v) + ');';
            }
            if (target.type !== 'MemberExpression') return fail((p || 'target') + ' =');
            let owner;
            try { owner = expr(target.object); } catch (error) { if (error instanceof Unresolved) fail((p || 'target') + ' ='); throw error; }
            if (owner.type !== 'value') fail((p || 'target') + ' =');
            return helper('Set') + '(' + owner.code + ', ' + JSON.stringify(target.property.name) + ', ' + obj(v) + ', ' + strict + ');';
        };
        const number = v => v.type === 'double' || (v.type === 'value' && v.param);
        if (!plain && p && p.startsWith('this.node.') && p.split('.').length === 3 && NODE_VALUES[target.property.name]) {
            const v = expr(value, true);
            return number(v) ? 'SourceNodes.Current.Set(gameObject, SourceNodeValue.' + NODE_VALUES[target.property.name] + ', ' + sinkNum(v, p) + ');' : generic(v);
        }
        const held = heldMember(target);
        if (held) {
            if (held.type === 'double') { const v = expr(value, true); return number(v) ? held.write(sinkNum(v, p)) : generic(v); }
            const v = expr(value);
            return v.type === held.type ? held.write(v.code) : generic(v);
        }
        if (!plain && p === 'this.node.active') {
            const v = expr(value);
            return v.type === 'bool' ? 'SourceNodes.Current.SetActive(gameObject, ' + v.code + ');' : generic(v);
        }
        if (ctor && p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && ctor.fields[target.property.name]?.serialized) {
            // Deserialization replaces a serialized field later; the component's initializer must already be this value.
            const field = ctor.fields[target.property.name];
            const literal = value.type === 'Literal' ? value.value : value.type === 'UnaryExpression' && value.operator === '!' && value.argument.type === 'Literal'
                ? !value.argument.value : value.type === 'UnaryExpression' && value.operator === '-' && value.argument.type === 'Literal' ? -value.argument.value : undefined;
            if (literal !== (field.initial ?? null)) fail('serialized default of ' + target.property.name + ' differs');
            return '';
        }
        if (p && /^this\.[A-Za-z_$][\w$]*$/.test(p) && props[target.property.name]) {
            writable(target.property.name);
            const v = expr(value), type = props[target.property.name];
            // A runtime field holds any source value, as the source object would.
            if (type === 'value') return 'this.' + fieldCs(target.property.name) + ' = ' + obj(v) + ';';
            // A value of another type would stay on the source object while converted code reads the component.
            if (v.type !== type) fail(p + ' = ' + v.type);
            return 'this.' + fieldCs(target.property.name) + ' = ' + v.code + ';';
        }
        if (target.type === 'Identifier' && !locals.has(target.name) && paramTypes.has(target.name)) {
            // A parameter written in the body: a number stays a number, anything else makes it a source value.
            const v = expr(value), type = paramTypes.get(target.name);
            if (type === 'double' && v.type === 'double') return paramCs.get(target.name) + ' = ' + v.code + ';';
            if (type === 'double') throw new Retry(target.name);
            paramTypes.set(target.name, 'value');
            return paramCs.get(target.name) + ' = ' + obj(v) + ';';
        }
        if (target.type === 'Identifier' && locals.has(target.name)) {
            const v = expr(value), type = locals.get(target.name), name = locals.cs(target.name);
            // A value local holds whatever JavaScript would store in it.
            if (type === 'value') return name + ' = ' + obj(v) + ';';
            if (v.type !== type) throw new Widen(sourceBindings.resolve(target));
            return name + ' = ' + v.code + ';';
        }
        if (target.type === 'Identifier') {
            const module = moduleBinding(target);
            if (module) return serviceWrite(module, obj(expr(value))) + ';';
        }
        return generic(expr(value));
    }

    function statement(n, pad) {
        switch (n.type) {
        case 'EmptyStatement': return;
        case 'BlockStatement': n.body.forEach(s => statement(s, pad)); return;
        case 'VariableDeclaration':
            if (n.kind !== 'var' && n.kind !== 'let' && n.kind !== 'const') fail(n.kind);
            for (const d of n.declarations) {
                if (d.id.type !== 'Identifier') fail('declaration pattern');
                if (!d.init && prehoisted.has(sourceBindings.resolve(d.id))) continue;
                if (locals.hasOwn(d.id.name) || (depth === 0 && paramTypes.has(d.id.name))) fail('redeclared ' + d.id.name);
                // A constructor's `var t = null !== e && e.apply(this, arguments) || this`: the host made the base call;
                // here t is the component itself.
                if (ctor && depth === 0 && isBaseCall(d.init) && !written(d.id)) { aliases.add(sourceBindings.resolve(d.id)); continue; }
                // `var e = this` that nothing writes again is the component itself, in closures too.
                if (d.init && d.init.type === 'ThisExpression' && componentThis && !written(d.id)) {
                    aliases.add(sourceBindings.resolve(d.id));
                    continue;
                }
                if (!d.init) {
                    // `var t;` holds undefined from the start of the function; the declaration itself does nothing.
                    if (n.kind !== 'var') fail(n.kind + ' without value');
                    locals.set(d.id.name, 'value');
                    lines.push({hoist: 'object ' + locals.cs(d.id.name) + ' = ' + helper('Undefined') + ';'});
                    continue;
                }
                // An initializer whose closures use the local itself (`var o = p.finally(function () { ... o ... })`):
                // the local exists, undefined, while the initializer runs, so it is a source value declared first.
                const binding = sourceBindings.resolve(d.id);
                if ((!confined(n, d) && mentions(d.init, binding)) || selfNamed(d)) locals.set(d.id.name, 'value', binding);
                let v = expr(d.init);
                // A local read where its declaration may not have run holds undefined there: a source value.
                if (widened.has(sourceBindings.resolve(d.id)) || (v.type !== 'value' && !confined(n, d))) v = {code: obj(v), type: 'value'};
                locals.set(d.id.name, v.type, binding);
                // Declared at the top as in JavaScript, holding undefined; the first write is the initializer.
                lines.push({hoist: v.type === 'value' ? 'object ' + locals.cs(d.id.name) + ' = ' + helper('Undefined') + ';'
                                                        : csType(v.type) + ' ' + locals.cs(d.id.name) + ' = default;'});
                lines.push({pad, code: locals.cs(d.id.name) + ' = ' + v.code + ';'});
            }
            return;
        case 'ExpressionStatement': {
            const e = n.expression;
            // `g.trys.push(...)` opens a try region; the case emission already made it a C# try block.
            if (generator && e.type === 'CallExpression' && e.callee.type === 'MemberExpression' && e.callee.property.name === 'push' &&
                e.callee.object.type === 'MemberExpression' && e.callee.object.property.name === 'trys' && isState(e.callee.object.object)) return;
            // `g.sent()` alone discards the awaited value.
            if (generator && e.type === 'CallExpression' && e.callee.type === 'MemberExpression' && !e.callee.computed &&
                e.callee.property.name === 'sent' && isState(e.callee.object)) return;
            // `g.label = k` moves the compiled async function to case k.
            if (generator && e.type === 'AssignmentExpression' && e.operator === '=' && e.left.type === 'MemberExpression' && !e.left.computed &&
                e.left.property.name === 'label' && isState(e.left.object)) {
                if (e.right.type !== 'Literal' || !Number.isInteger(e.right.value)) fail('async label');
                lines.push({pad, code: 'goto ' + generator.label(e.right.value) + ';', block: generator.block});
                return;
            }
            if (e.type === 'AssignmentExpression' && e.operator === '=') { lines.push({pad, code: assign(e.left, e.right)}); return; }
            if (e.type === 'UpdateExpression') {
                const t = numberTargetOrNull(e.argument);
                lines.push({pad, code: t ? (e.prefix ? e.operator + t : t + e.operator) + ';' : valueUpdate(e) + ';'});
                return;
            }
            if (e.type === 'AssignmentExpression' && ['+=', '-=', '*=', '/=', '%=', '|=', '&=', '^=', '<<=', '>>=', '>>>='].includes(e.operator)) {
                // On a number the method owns; `+=` adds only a number, as a string would concatenate.
                const t = numberTargetOrNull(e.left);
                if (t && ['+=', '-=', '*=', '/='].includes(e.operator)) {
                    const v = expr(e.right, e.operator !== '+=');
                    if (e.operator !== '+=' || v.type === 'double') { lines.push({pad, code: t + ' ' + e.operator + ' ' + num(v, e.operator) + ';'}); return; }
                }
                // Otherwise `a op= b` is `a = a op b` on a target whose evaluation runs no source code.
                let left = e.left, pre = null;
                if (!pureTarget(left)) {
                    // `x.k op= b` on another object expression: x is evaluated once, then k read, b evaluated and k written.
                    // `x[k] op= b`: x, then the key, each evaluated once.
                    if (left.type !== 'MemberExpression') fail('compound assignment target');
                    const target = '__target' + (++caught);
                    pre = 'object ' + target + ' = ' + obj(expr(left.object)) + ';';
                    left = {...left, object: {type: '__Raw', code: target, valueType: 'value'}};
                    if (left.computed) {
                        const key = '__key' + caught;
                        pre += ' object ' + key + ' = ' + obj(expr(left.property)) + ';';
                        left = {...left, property: {type: '__Raw', code: key, valueType: 'value'}};
                    }
                }
                const binary = {type: 'BinaryExpression', operator: e.operator.slice(0, -1), left, right: e.right, start: e.start, end: e.end};
                const code = assign(left, binary);
                lines.push({pad, code: pre ? '{ ' + pre + ' ' + code + ' }' : code});
                return;
            }
            if (e.type === 'SequenceExpression') { e.expressions.forEach(x => statement({type: 'ExpressionStatement', expression: x}, pad)); return; }
            if (e.type === 'CallExpression') {
                const parent = superCall(e);
                if (parent) { lines.push({pad, code: parent.statement || parent.code + ';'}); return; }
                const p = path(e.callee);
                const own = ownOf(p, e.callee, e.arguments);
                if (own) {
                    const args = ownArgs(p, own, e.arguments);
                    lines.push({pad, code: (plain ? memberCs(e.callee.property.name) + '(' + ['__source', ...args].join(', ') + ')'
                                                  : 'this.' + memberCs(e.callee.property.name) + '(' + args.join(', ') + ')') + ';'});
                    return;
                }
                if (!plain && p === 'this.node.setContentSize' && e.arguments.length === 2) {
                    const args = e.arguments.map(a => sinkNum(expr(a, true), p));
                    lines.push({pad, code: 'SourceNodes.Current.SetSize(gameObject, ' + args.join(', ') + ');'});
                    return;
                }
                if (!plain && p === 'this.node.setScale' && e.arguments.length >= 1 && e.arguments.length <= 2) {
                    const args = e.arguments.map(a => sinkNum(expr(a, true), p));
                    lines.push({pad, code: 'SourceNodes.Current.SetScale(gameObject, ' + args.join(', ') + ');'});
                    return;
                }
                // A call whose result is not used: service members, members of service values and Math.
                lines.push({pad, code: expr(e).code + ';'});
                return;
            }
            // `a && b()` is `if (a) b();`, `a || b()` is `if (!a) b();`, `a ? b() : c()` is an if-else.
            const wrap = x => ({type: 'ExpressionStatement', expression: x});
            if (e.type === 'LogicalExpression' && e.operator === '&&')
                return statement({type: 'IfStatement', test: e.left, consequent: wrap(e.right)}, pad);
            if (e.type === 'LogicalExpression' && e.operator === '||')
                return statement({type: 'IfStatement', test: {type: 'UnaryExpression', operator: '!', argument: e.left}, consequent: wrap(e.right)}, pad);
            if (e.type === 'ConditionalExpression')
                return statement({type: 'IfStatement', test: e.test, consequent: wrap(e.consequent), alternate: wrap(e.alternate)}, pad);
            // Any other expression runs for its effects, such as a getter's: C# discards the value.
            const v = expr(e);
            // C# cannot infer a discard's type from a bare null.
            lines.push({pad, code: '_ = ' + (obj(v) === 'null' ? '(object)null' : obj(v)) + ';'});
            return;
        }
        case 'ForStatement': {
            // `for (init; test; update)`: the init runs once as statements, the update as statements per pass.
            if (n.init) statement(n.init.type === 'VariableDeclaration' ? n.init : {type: 'ExpressionStatement', expression: n.init}, pad);
            const test = n.test ? truth(n.test) : 'true';
            lines.push({pad, code: 'for (; ' + test + '; ) {'});
            loop(n.body, n.update, pad + '    ');
            lines.push({pad, code: '}'});
            return;
        }
        case 'WhileStatement':
            lines.push({pad, code: 'while (' + truth(n.test) + ') {'});
            loop(n.body, null, pad + '    ');
            lines.push({pad, code: '}'});
            return;
        case 'DoWhileStatement':
            lines.push({pad, code: 'do {'});
            loop(n.body, null, pad + '    ');
            lines.push({pad, code: '} while (' + truth(n.test) + ');'});
            return;
        case 'ForInStatement': {
            // `for (k in o)`: the keys JavaScript enumerates (own and inherited, enumerable, string), each assigned
            // to k before the body runs. Inside one state of a compiled async function the body awaits nothing (an
            // await splits the loop across states); its return and jumps leave the foreach as C# allows.
            if (generator && JSON.stringify(n.body, (k, v) => k === 'start' || k === 'end' ? undefined : v).includes('"trys"')) fail('ForInStatement');
            let target = n.left;
            if (n.left.type === 'VariableDeclaration') {
                if (n.left.declarations.length !== 1 || n.left.declarations[0].init || n.left.declarations[0].id.type !== 'Identifier')
                    fail('for-in declaration');
                statement(n.left, pad);
                target = n.left.declarations[0].id;
            }
            if (target.type !== 'Identifier') fail('for-in target');
            const key = '__key' + (++caught);
            lines.push({pad, code: 'foreach (object ' + key + ' in ' + helper('ForInKeys') + '(' + obj(expr(n.right)) + ')) {'});
            statement({type: 'ExpressionStatement', expression: {type: 'AssignmentExpression', operator: '=', left: target,
                       right: {type: '__Raw', code: key, valueType: 'value'}}}, pad + '    ');
            loop(n.body, null, pad + '    ');
            lines.push({pad, code: '}'});
            return;
        }
        case 'SwitchStatement': {
            // JavaScript tests the cases in order with ===, lazily, and falls back to default; a case without break
            // falls through. The matching case's index picks a C# switch section; each falls through with goto.
            // Inside an async state machine a source switch keeps its shape: its await and jump instructions are gotos
            // to labels outside it, which C# allows from inside a switch section.
            // A `var` belongs to the function: declared at its top, it is an assignment where it stands. A block-scoped
            // declaration or a function declaration in a case keeps the switch in the host.
            if (n.cases.some(c => c.consequent.some(st => (st.type === 'VariableDeclaration' && st.kind !== 'var') || st.type === 'FunctionDeclaration')))
                fail('declaration in a switch case');
            const id = ++caught, value = '__switch' + id, index = '__case' + id;
            const fallback = n.cases.findIndex(c => !c.test);
            lines.push({pad, code: '{'});
            lines.push({pad: pad + '    ', code: 'object ' + value + ' = ' + obj(expr(n.discriminant)) + ';'});
            lines.push({pad: pad + '    ', code: 'int ' + index + ' = ' + fallback + ';'});
            let first = true;
            n.cases.forEach((c, i) => {
                if (!c.test) return;
                lines.push({pad: pad + '    ', code: (first ? '' : 'else ') + 'if (' + helper('Same') + '(' + value + ', ' + obj(expr(c.test)) + ')) ' + index + ' = ' + i + ';'});
                first = false;
            });
            lines.push({pad: pad + '    ', code: 'switch (' + index + ') {'});
            switches++;
            try {
                n.cases.forEach((c, i) => {
                    lines.push({pad: pad + '    ', code: 'case ' + i + ': {'});
                    c.consequent.forEach(st => statement(st, pad + '        '));
                    lines.push({pad: pad + '    ', code: '} ' + (i + 1 < n.cases.length ? 'goto case ' + (i + 1) + ';' : 'break;')});
                });
            } finally { switches--; }
            lines.push({pad: pad + '    ', code: '}'});
            lines.push({pad, code: '}'});
            return;
        }
        case 'BreakStatement':
        case 'ContinueStatement':
            // A break inside a switch leaves the switch, in C# as in JavaScript.
            if (n.type === 'BreakStatement' && !n.label && switches > 0) { lines.push({pad, code: 'break;'}); return; }
            if (n.label || !loops.length) fail(n.type === 'BreakStatement' ? 'break outside a loop' : 'labeled continue');
            // `continue` in a for loop runs the update first, as JavaScript does.
            if (n.type === 'ContinueStatement' && loops[loops.length - 1]) loops[loops.length - 1].forEach(line => lines.push({pad, code: line}));
            lines.push({pad, code: n.type === 'BreakStatement' ? 'break;' : 'continue;'});
            return;
        case 'ThrowStatement':
            lines.push({pad, code: 'throw ' + helper('Throw') + '(' + obj(expr(n.argument)) + ');'});
            return;
        case 'TryStatement': {
            // A source error caught in C# is the value JavaScript's catch would bind.
            lines.push({pad, code: 'try {'});
            statement(n.block, pad + '    ');
            if (n.handler) {
                const error = '__error' + (++caught);
                lines.push({pad, code: '} catch (System.Exception ' + error + ') {'});
                // The catch parameter exists only inside the catch block, as in JavaScript.
                const outer = locals;
                locals = new Scope(outer, outer.taken);
                try {
                    if (n.handler.param) {
                        if (n.handler.param.type !== 'Identifier') fail('catch pattern');
                        locals.set(n.handler.param.name, 'value', sourceBindings.resolve(n.handler.param));
                        lines.push({pad: pad + '    ', code: 'object ' + locals.cs(n.handler.param.name) + ' = ' + helper('Caught') + '(' + error + ');'});
                    }
                    statement(n.handler.body, pad + '    ');
                } finally { locals = outer; }
            }
            if (n.finalizer) { lines.push({pad, code: '} finally {'}); statement(n.finalizer, pad + '    '); }
            lines.push({pad, code: '}'});
            return;
        }
        case 'IfStatement': {
            // `if (a, b)` runs a, then tests b.
            if (n.test.type === 'SequenceExpression') {
                n.test.expressions.slice(0, -1).forEach(x => statement({type: 'ExpressionStatement', expression: x}, pad));
                return statement({...n, test: n.test.expressions[n.test.expressions.length - 1]}, pad);
            }
            lines.push({pad, code: 'if (' + truth(n.test) + ') {'});
            statement(n.consequent, pad + '    ');
            if (n.alternate) { lines.push({pad, code: '} else {'}); statement(n.alternate, pad + '    '); }
            lines.push({pad, code: '}'});
            return;
        }
        case 'ReturnStatement': {
            if (generator && n.argument) return instruction(n.argument, pad);
            if (ctor && depth === 0) {
                // `return t.a = 1, ..., t`: the writes run; the instance itself is the host's to return.
                const items = n.argument?.type === 'SequenceExpression' ? n.argument.expressions : n.argument ? [n.argument] : [];
                const last = items[items.length - 1];
                if (last && !(isSelf(last) || isBaseCall(last))) fail('constructor returns another value');
                items.slice(0, -1).forEach(x => statement({type: 'ExpressionStatement', expression: x}, pad));
                return;
            }
            // `return a, b;` runs a for its effects, then returns b.
            if (n.argument && n.argument.type === 'SequenceExpression') {
                const items = n.argument.expressions;
                items.slice(0, -1).forEach(x => statement({type: 'ExpressionStatement', expression: x}, pad));
                return statement({type: 'ReturnStatement', argument: items[items.length - 1]}, pad);
            }
            if (depth > 0) {
                // A closure returns a source value; without a value, undefined.
                lines.push({pad, code: 'return ' + (n.argument ? obj(expr(n.argument)) : helper('Undefined')) + ';'});
                return;
            }
            // A bare return and a return with a value in one method: JavaScript returns undefined for the bare one, so
            // the method is converted again returning source values.
            const valueReturns = valueParams.has('#return');
            if (!n.argument) {
                if (valueReturns) { returns = 'value'; lines.push({pad, code: 'return ' + helper('Undefined') + ';'}); return; }
                if (returns && returns !== 'void') throw new Retry('#return');
                returns = 'void'; lines.push({pad, code: 'return;'}); return;
            }
            let v = expr(n.argument);
            // A returned C# record is the source record it copies.
            if (isRecord(v.type)) v = {code: obj(v), type: 'value'};
            if (returns === 'void') throw new Retry('#return');
            if (valueReturns) { returns = 'value'; lines.push({pad, code: 'return ' + obj(v) + ';'}); return; }
            // Returns of different types make a value; C# boxes each returned operand.
            returns = returns && returns !== v.type ? 'value' : v.type;
            lines.push({pad, code: 'return ' + v.code + ';'});
            return;
        }
        default:
            return fail(n.type);
        }
    }
    let body = fn.body.type === 'BlockStatement' ? fn.body : {type: 'ReturnStatement', argument: fn.body};
    // Declarations made in place of source statements: the block they stand in, and the statement they replace.
    const placed = new Map();
    // TypeScript's rest parameter: `for (var r = [], i = K; i < arguments.length; i++) r[i - K] = arguments[i];`
    // opening the body, K the declared parameters. C# takes the further arguments as __rest; r is their source
    // array, and i ends where the loop leaves it, at K plus their count.
    const rest = body.type === 'BlockStatement' ? restShape(body.body[0], params.length) : null;
    if (rest) {
        const raw = (code, valueType) => ({type: '__Raw', code, valueType});
        const declarations = [...rest.others, {type: 'VariableDeclarator', id: rest.array.id, init: raw(helper('Array') + '(__rest)', 'value')},
                              {type: 'VariableDeclarator', id: rest.index.id, init: raw('(double)(' + params.length + ' + __rest.Length)', 'double')}];
        const declaration = {type: 'VariableDeclaration', kind: 'var', declarations};
        // It stands where the loop stood, which it replaces: its uses after the loop follow it.
        declarations.forEach(d => { d.start = d.end = body.body[0].end; });
        placed.set(declaration, {holder: body, skip: body.body[0]});
        body = {...body, body: [declaration, ...body.body.slice(1)]};
    }
    if (body.type === 'BlockStatement') hoistBare(body);
    const shape = body.type === 'BlockStatement' ? asyncShape(body) : null;
    // `arguments` read by the method itself (not by a function inside it): the forward passes the call's arguments.
    argumentsParam = !shape && readsArguments(body);
    if (argumentsParam && rest) fail('arguments beside a rest parameter');
    if (shape) {
        // A compiled async method returns the source Promise of its C# async body.
        shape.before.forEach(item => statement(item, ''));
        lines.push({pad: '', code: 'return ' + compileAsync(shape).code + ';'});
        returns = 'value';
    } else statement(body, '');
    if (returns && returns !== 'void') {
        // A path that ends without return yields undefined: the method returns a value.
        const last = body.body ? body.body[body.body.length - 1] : body;
        if (!last || last.type !== 'ReturnStatement') { returns = 'value'; lines.push({pad: '', code: 'return ' + helper('Undefined') + ';'}); }
    }
    // A parameter the method never reads is passed through unchanged.
    for (const p of params) if (paramTypes.get(p) === null) paramTypes.set(p, 'value');
    const typed = params.map(p => ({name: paramCs.get(p), type: paramTypes.get(p)}));
    const extra = rest ? [{name: '__rest', type: 'rest'}] : argumentsParam ? [{name: '__arguments', type: 'arguments'}] : [];
    return {lines, returns: returns || 'void', params: [...typed, ...extra], uses};
}

// The loop TypeScript compiles a rest parameter to (see lower), or null: {array, index, others} declarators, the
// others declared without a value.
function restShape(loop, count) {
    if (!loop || loop.type !== 'ForStatement' || loop.init?.type !== 'VariableDeclaration' || loop.init.kind !== 'var') return null;
    const decls = loop.init.declarations;
    if (decls.some(d => d.id.type !== 'Identifier')) return null;
    const array = decls.find(d => d.init?.type === 'ArrayExpression' && !d.init.elements.length);
    const index = decls.find(d => d.init?.type === 'Literal' && d.init.value === count);
    if (!array || !index || decls.some(d => d !== array && d !== index && d.init)) return null;
    const named = (x, d) => x?.type === 'Identifier' && x.name === d.id.name;
    const args = x => x?.type === 'Identifier' && x.name === 'arguments' && !sourceBindings.resolve(x);
    const t = loop.test, u = loop.update;
    if (t?.type !== 'BinaryExpression' || t.operator !== '<' || !named(t.left, index) || t.right.type !== 'MemberExpression' ||
        t.right.computed || !args(t.right.object) || t.right.property.name !== 'length') return null;
    if (u?.type !== 'UpdateExpression' || u.operator !== '++' || !named(u.argument, index)) return null;
    let step = loop.body;
    if (step.type === 'BlockStatement') { if (step.body.length !== 1) return null; step = step.body[0]; }
    const a = step.type === 'ExpressionStatement' ? step.expression : null;
    if (a?.type !== 'AssignmentExpression' || a.operator !== '=' || a.left.type !== 'MemberExpression' || !a.left.computed ||
        !named(a.left.object, array) || a.right.type !== 'MemberExpression' || !a.right.computed || !args(a.right.object) ||
        !named(a.right.property, index)) return null;
    const slot = a.left.property;
    const slotOk = count === 0 ? named(slot, index) : slot.type === 'BinaryExpression' && slot.operator === '-' &&
        named(slot.left, index) && slot.right.type === 'Literal' && slot.right.value === count;
    return slotOk ? {array, index, others: decls.filter(d => d !== array && d !== index)} : null;
}

// Statement lines as C# text: declarations first, as JavaScript hoists them; a closure's lines indent with it.
function render(lines, pad) {
    const indent = (text, prefix) => text.split('\n').map(line => prefix + line).join('\n');
    const hoisted = lines.filter(l => l.hoist).map(l => indent(l.hoist, pad));
    const body = lines.filter(l => !l.hoist && l.code !== '').map(l => indent(l.code, pad + l.pad));
    return [...hoisted, ...body].join('\n');
}

// A compiled component constructor: `var t = null !== e && e.apply(this, arguments) || this; ...; return t`, where
// everything between only initializes the class's own fields. The host keeps the base call; the component's
// __construct makes the same writes when it attaches. spec: {fields: {name: {storage, serialized, initial}}, source:
// [names of fields the source object keeps]}.
function lowerConstructor(fn, spec) {
    let items = fn.body.body;
    if (fn.params.length) fail('constructor parameters');
    // `return null !== e && e.apply(this, arguments) || this;` alone writes no fields.
    if (items.length === 1 && items[0].type === 'ReturnStatement' && items[0].argument)
        items = [{type: 'VariableDeclaration', declarations: [{id: {type: 'Identifier', name: '__instance'}, init: items[0].argument}]},
                 {type: 'ReturnStatement', argument: {type: 'Identifier', name: '__instance'}}];
    const first = items[0], d = first?.type === 'VariableDeclaration' && first.declarations.length === 1 ? first.declarations[0] : null;
    const init = d?.init, self = d?.id?.type === 'Identifier' ? d.id.name : null;
    const base = init?.type === 'LogicalExpression' && init.operator === '||' && init.right.type === 'ThisExpression' ? init.left : null;
    const guard = base?.type === 'LogicalExpression' && base.operator === '&&' ? base : null;
    const ok = guard && guard.left.type === 'BinaryExpression' && guard.left.operator === '!==' && guard.left.left.type === 'Literal' &&
        guard.left.left.value === null && guard.left.right.type === 'Identifier' && guard.right.type === 'CallExpression' &&
        guard.right.callee.type === 'MemberExpression' && !guard.right.callee.computed && guard.right.callee.property.name === 'apply' &&
        guard.right.callee.object.type === 'Identifier' && guard.right.callee.object.name === guard.left.right.name &&
        guard.right.arguments.length === 2 && guard.right.arguments[0].type === 'ThisExpression' &&
        guard.right.arguments[1].type === 'Identifier' && guard.right.arguments[1].name === 'arguments';
    if (!self || !ok) fail('constructor shape');
    const last = items[items.length - 1];
    if (last?.type !== 'ReturnStatement' || !last.argument) fail('constructor return');
    const tail = last.argument.type === 'SequenceExpression' ? last.argument.expressions : [last.argument];
    if (tail[tail.length - 1].type !== 'Identifier' || tail[tail.length - 1].name !== self) fail('constructor return');
    const writes = [];
    for (const item of items.slice(1, -1)) {
        if (item.type !== 'ExpressionStatement') fail('constructor statement ' + item.type);
        writes.push(...(item.expression.type === 'SequenceExpression' ? item.expression.expressions : [item.expression]));
    }
    writes.push(...tail.slice(0, -1));
    const uses = {constants: [], services: [], values: false, data: [], labels: false, events: false};
    const S_ = name => { uses.values = true; return S + name; };
    const literal = n => {
        if (n.type === 'Literal' && !n.regex) return {value: n.value};
        if (n.type === 'UnaryExpression' && n.operator === '-' && n.argument.type === 'Literal' && typeof n.argument.value === 'number') return {value: -n.argument.value};
        if (n.type === 'UnaryExpression' && n.operator === '!' && n.argument.type === 'Literal') return {value: !n.argument.value};
        return null;
    };
    const cs = v => typeof v === 'number' ? number(v) : typeof v === 'boolean' ? String(v) : typeof v === 'string' ? JSON.stringify(v) : v === null ? 'null' : fail('constructor literal');
    // A source value made of literals, arrays and objects of them, or an empty Map, Set, WeakMap.
    function value(n) {
        const l = literal(n);
        if (l) return typeof l.value === 'string' || typeof l.value === 'number' || typeof l.value === 'boolean' ? '(object)' + cs(l.value) : cs(l.value);
        if (n.type === 'UnaryExpression' && n.operator === 'void' && n.argument.type === 'Literal') return S_('Undefined');
        if (n.type === 'ArrayExpression' && n.elements.every(e => e && e.type !== 'SpreadElement'))
            return S_('Array') + '(new object[] { ' + n.elements.map(value).join(', ') + ' })';
        if (n.type === 'ObjectExpression' && n.properties.every(p => p.type === 'Property' && p.kind === 'init' && !p.computed && !p.method &&
            (p.key.type === 'Identifier' || (p.key.type === 'Literal' && typeof p.key.value === 'string'))))
            return S_('Object') + '(new string[] { ' + n.properties.map(p => JSON.stringify(p.key.type === 'Identifier' ? p.key.name : p.key.value)).join(', ') +
                ' }, new object[] { ' + n.properties.map(p => value(p.value)).join(', ') + ' })';
        if (n.type === 'NewExpression' && n.callee.type === 'Identifier' && ['Map', 'Set', 'WeakMap', 'WeakSet'].includes(n.callee.name) &&
            !sourceBindings.resolve(n.callee) && !n.arguments.length)
            return S_('New') + '(' + S_('Global') + '(' + JSON.stringify(n.callee.name) + '), new object[] {  })';
        return fail('constructor value ' + n.type);
    }
    // A value that runs source code but needs nothing of the object being built (`new cc.Vec2(1, 2)`,
    // `cc.Color.WHITE`, a module constant): converted as an expression on its own, with no component, as a static
    // method's body is. It runs as the object is constructed, as in the source.
    function computed(n) {
        let found = false;
        (function walk(x) {
            if (found || !x || typeof x.type !== 'string') return;
            if (x.type === 'ThisExpression' || (x.type === 'Identifier' && (x.name === self || x.name === 'arguments'))) { found = true; return; }
            for (const key in x) {
                if (key === 'type' || key === 'start' || key === 'end') continue;
                const v = x[key];
                if (Array.isArray(v)) v.forEach(walk); else if (v && typeof v.type === 'string') walk(v);
            }
        })(n);
        if (found) fail('constructor computes a field the source object keeps');
        const saved = currentMethod;
        currentMethod = {...currentMethod, kind: 'static'};
        let lowered;
        try {
            lowered = lower({type: 'FunctionExpression', params: [], start: n.start, end: n.end,
                             body: {type: 'BlockStatement', body: [{type: 'ReturnStatement', argument: n, start: n.start, end: n.end}], start: n.start, end: n.end}},
                            {}, {}, {}, new Set());
        } finally { currentMethod = saved; }
        const own = lowered.lines.filter(l => !l.hoist && l.code !== '');
        if (lowered.lines.some(l => l.hoist) || own.length !== 1 || !/^return [\s\S]*;$/.test(own[0].code))
            fail('constructor computes a field the source object keeps');
        const code = own[0].code.slice('return '.length, -1);
        if (/\bthis\b|\bgameObject\b/.test(code.replace(/"(?:\\.|[^"\\])*"/g, '""'))) fail('constructor computes a field the source object keeps');
        for (const key of Object.keys(uses)) {
            if (Array.isArray(uses[key])) uses[key].push(...(lowered.uses[key] || []));
            else uses[key] = uses[key] || !!lowered.uses[key];
        }
        return lowered.returns === 'value' ? code : '(object)(' + code + ')';
    }
    const lines = [], sourceLines = [];
    for (const w of writes) {
        if (w.type !== 'AssignmentExpression' || w.operator !== '=' || w.left.type !== 'MemberExpression' || w.left.computed ||
            w.left.object.type !== 'Identifier' || w.left.object.name !== self) fail('constructor write');
        const name = w.left.property.name, field = Object.hasOwn(spec.fields, name) ? spec.fields[name] : null;
        // A field the source object keeps: written on it when the object is constructed, right after the base
        // constructor, attached or not (a prefab's template object is never attached, and its copies take its values).
        if (!field && (spec.source || []).includes(name)) {
            let code;
            try { code = value(w.right); } catch (error) { if (!(error instanceof Unresolved)) throw error; code = computed(w.right); }
            sourceLines.push({pad: '', code: S_('Set') + '(__source, ' + JSON.stringify(name) + ', ' + code + ', true);'});
            continue;
        }
        if (!field) fail('constructor writes ' + name + ', which the component does not own');
        const member = 'this.' + fieldCs(name);
        if (field.storage === 'object') { lines.push({pad: '', code: member + ' = ' + value(w.right) + ';'}); continue; }
        const l = literal(w.right);
        const kinds = {double: 'number', bool: 'boolean', string: 'string'};
        if (kinds[field.storage]) {
            if (!l || typeof l.value !== kinds[field.storage]) fail('constructor value for ' + name);
            // Deserialization replaces a serialized field later; the component's initializer must already be this value.
            if (field.serialized) { if (l.value !== field.initial) fail('serialized default of ' + name + ' differs'); continue; }
            lines.push({pad: '', code: member + ' = ' + cs(l.value) + ';'});
            continue;
        }
        // A reference starts unassigned on the component.
        if (!l || l.value !== null) fail('constructor value for ' + name);
        if (!field.serialized) lines.push({pad: '', code: member + ' = null;'});
    }
    return {lines, sourceLines, returns: 'void', params: [], uses};
}

function member(method, lowered) {
    return render(lowered.lines, '            ').replace(/\/\*<\/?(?:closure|async)>\*\//g, '');
}

const results = [];
(function visit(node, parent) {
    if (!node || typeof node.type !== 'string') return;
    if (/Function/.test(node.type) && wanted.has(byteAt[node.start])) {
        const m = wanted.get(byteAt[node.start]);
        // Generated drafts mark a prototype method at its assignment and any other function at itself.
        const marker = parent && parent.type === 'AssignmentExpression' && parent.right === node ? byteAt[parent.start] : byteAt[node.start];
        try {
            const forced = new Set(), widened = new Set();
            currentClass = m.key.split('.')[0];
            currentMethod = m;
            let lowered;
            if (m.kind === 'constructor') {
                const spec = (request.ctors || {})[m.key] || {fields: {}};
                try { lowered = lowerConstructor(node, spec); }
                catch (error) {
                    if (!(error instanceof Unresolved) || !/^constructor value/.test(error.leaf)) throw error;
                    // Values that run source code: the whole constructor through the method converter, at attach.
                    const widenedCtor = new Set();
                    for (;;) {
                        try {
                            lowered = lower(node, request.fields[m.key] || {}, (request.known || {})[m.key.split('.')[0]] || {},
                                            (request.refs || {})[m.key] || {}, new Set(), spec, widenedCtor);
                            break;
                        } catch (inner) {
                            if (!(inner instanceof Widen) || !inner.binding || widenedCtor.has(inner.binding)) throw inner instanceof Widen ? new Unresolved('local assigned another type') : inner;
                            widenedCtor.add(inner.binding);
                        }
                    }
                    if (lowered.returns !== 'void') fail('constructor returns a value');
                    // The method converter writes through the component's source object, which a template never has.
                    const body = member(m, lowered);
                    if ((spec.source || []).some(name => body.includes('SourceNodes.Current.Self(this), ' + JSON.stringify(name))))
                        fail('constructor computes a field the source object keeps');
                }
            } else for (;;) {
                try {
                    // A static method's own calls resolve among the class's statics.
                    const siblings = (request.known || {})[m.key.split('.')[0] + (m.kind === 'static' ? ':static' : '')] || {};
                    lowered = lower(node, request.fields[m.key] || {}, siblings, (request.refs || {})[m.key] || {}, forced, null, widened);
                    break;
                } catch (error) {
                    if (error instanceof Widen && error.binding && !widened.has(error.binding)) { widened.add(error.binding); continue; }
                    if (error instanceof Widen) throw new Unresolved('local assigned another type');
                    if (!(error instanceof Retry) || forced.has(error.param)) throw error;
                    forced.add(error.param);
                }
            }
            const body = member(m, lowered);
            // A plain class has no component, node or class identity: a body needing one stays in the host.
            if ((records.has(currentClass) || m.kind === 'static') && /\bgameObject\b|\bthis\b|Class\((?:undefined|null)|Method\((?:undefined|null)|BasePrototype\(/.test(body.replace(/"(?:\\.|[^"\\])*"/g, '""')))
                throw new Unresolved('component member in a plain class');
            const sourceBody = lowered.sourceLines && lowered.sourceLines.length ? render(lowered.sourceLines, '            ') : undefined;
            results.push({key: m.key, ok: true, marker, returns: lowered.returns, params: lowered.params, body, uses: lowered.uses,
                          ...(sourceBody ? {sourceBody} : {})});
        } catch (error) {
            // A retry no loop took (a constructor's body, or the same retry twice) leaves the member in the host.
            if (error instanceof Retry) { results.push({key: m.key, ok: false, unresolved: error.param === '#return' ? 'mixed return' : 'parameter ' + error.param + ' retried'}); }
            else if (!(error instanceof Unresolved)) throw error;
            else results.push({key: m.key, ok: false, unresolved: error.leaf});
        }
        wanted.delete(byteAt[node.start]);
    }
    for (const k in node) {
        if (k === 'type' || k === 'start' || k === 'end') continue;
        const v = node[k];
        if (Array.isArray(v)) v.forEach(c => visit(c, node)); else if (v && typeof v.type === 'string') visit(v, node);
    }
})(ast, null);
for (const m of wanted.values()) results.push({key: m.key, ok: false, unresolved: 'function not found at its source offset'});

// References to a class from code outside its own span: a member name, a string literal (other than the script's
// `cc._RF.push` registration) and, inside the class's module, its binding (other than its declaration and export).
// A class nothing outside reaches can leave the host: only the lifecycle calls it, by name, on its own instances.
// With the class rows, a member counts only where its receiver may be an instance of the class; a call whose receiver
// is proven one is a direct call instead, which the drafts make on the component itself (component-receivers.cjs).
if (request.scan && request.scan.length) {
    const members = new Map(), strings = new Map(), bindings = new Map();
    const add = (map, name, row) => (map.get(name) || map.set(name, []).get(name)).push(row);
    const receivers = request.rows ? require('./component-receivers.cjs')({ast, byteAt, source, bindings: sourceBindings, rows: request.rows}) : null;
    const classAt = new Map((request.rows || []).map(r => [r.start, r]));
    const typedCalls = new Map(receivers ? receivers.calls().map(c => [c.at, c]) : []);
    for (const row of request.scan) {
        row.counts = {};
        row.direct = [];
        // Where the first references are, for the class's work package.
        row.sites = [];
        for (const name of row.members) { row.counts[name] = 0; add(members, name, row); }
        for (const name of row.strings) { row.counts[name] = 0; add(strings, name, row); }
        if (row.binding) { row.counts[row.binding] = 0; add(bindings, row.binding, row); }
    }
    const outside = (row, at) => at < row.start || at >= row.end, SITES = 20;
    const registration = n => n && n.type === 'CallExpression' && n.callee.type === 'MemberExpression' &&
        !n.callee.computed && n.callee.property.name === 'push' && n.callee.object.type === 'MemberExpression' &&
        !n.callee.object.computed && n.callee.object.property.name === '_RF';
    // A TypeScript enum's reverse mapping, `E[E.Name = 3] = "Name"`: the string is the member's name in the enum's
    // table, data about a number, not a way to reach a class of the same name.
    const enumName = (n, p) => p && p.type === 'AssignmentExpression' && p.operator === '=' && p.right === n &&
        p.left.type === 'MemberExpression' && p.left.computed && p.left.property.type === 'AssignmentExpression' &&
        p.left.property.operator === '=' && p.left.property.left.type === 'MemberExpression' && !p.left.property.left.computed &&
        p.left.property.left.property.name === n.value && p.left.object.type === 'Identifier' &&
        p.left.property.left.object.type === 'Identifier' && p.left.property.left.object.name === p.left.object.name &&
        (p.left.property.right.type === 'Literal' && typeof p.left.property.right.value === 'number' ||
         p.left.property.right.type === 'UnaryExpression' && p.left.property.right.operator === '-' &&
         p.left.property.right.argument.type === 'Literal' && typeof p.left.property.right.argument.value === 'number');
    const exported = (n, p) => p && p.type === 'AssignmentExpression' && p.right === n && p.left.type === 'MemberExpression' &&
        ((!p.left.computed && p.left.property.name === 'default') ||
         (p.left.object.type === 'Identifier' && p.left.object.name === 'exports'));
    const stack = [[ast, null]];
    while (stack.length) {
        const [n, p] = stack.pop();
        if (!n || typeof n.type !== 'string') continue;
        const at = byteAt[n.start];
        if (n.type === 'MemberExpression' && !n.computed && members.has(n.property.name)) {
            for (const row of members.get(n.property.name)) {
                if (!outside(row, at)) continue;
                if (receivers && !receivers.reaches(n, classAt.get(row.start))) continue;
                const call = typedCalls.get(byteAt[n.property.start]);
                if (call && p && p.type === 'CallExpression' && p.callee === n && call.uuid === row.uuid) {
                    row.direct.push({at: call.at, name: call.name});
                    continue;
                }
                row.counts[n.property.name]++;
                if (row.sites.length < SITES) row.sites.push({name: n.property.name, at});
            }
        } else if (n.type === 'Literal' && typeof n.value === 'string' && strings.has(n.value) && !registration(p) && !enumName(n, p)) {
            for (const row of strings.get(n.value)) if (outside(row, at)) {
                row.counts[n.value]++;
                if (row.sites.length < SITES) row.sites.push({name: n.value, at});
            }
        } else if (n.type === 'Identifier' && bindings.has(n.name) && !(p && p.type === 'VariableDeclarator' && p.id === n) &&
                   !(p && p.type === 'MemberExpression' && p.property === n && !p.computed) &&
                   !(p && p.type === 'Property' && p.key === n && !p.computed) && !exported(n, p)) {
            for (const row of bindings.get(n.name))
                if (outside(row, at) && at >= row.frameBegin && at < row.frameEnd) {
                    row.counts[n.name]++;
                    if (row.sites.length < SITES) row.sites.push({name: n.name, at});
                }
        }
        for (const k in n) {
            if (k === 'type' || k === 'start' || k === 'end') continue;
            const v = n[k];
            if (Array.isArray(v)) v.forEach(c => stack.push([c, n])); else if (v && typeof v.type === 'string') stack.push([v, n]);
        }
    }
    results.push({key: '#references', counts: Object.fromEntries(request.scan.map(row => [row.cls, row.counts])),
                  direct: Object.fromEntries(request.scan.map(row => [row.cls, row.direct.sort((a, b) => a.at - b.at)])),
                  sites: Object.fromEntries(request.scan.map(row => [row.cls, row.sites.sort((a, b) => a.at - b.at)]))});
}
for (const row of results) process.stdout.write(JSON.stringify(row) + '\n');
