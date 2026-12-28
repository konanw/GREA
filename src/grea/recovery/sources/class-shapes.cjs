// Read compiled class shapes as syntax. Never load or execute the source program.
// stdin: {"frames": [{"begin", "end", "script", "uuid"}]} or {} to read the frames from cc._RF.push/pop calls.
// argv[2]: source path. stdout: one JSON class per line.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = fs.readFileSync(process.argv[2], 'utf8');
const ast = acorn.parse(source, {ecmaVersion: 'latest', allowReturnOutsideFunction: true, allowHashBang: true});
const FUNCTIONS = new Set(['FunctionExpression', 'FunctionDeclaration', 'ArrowFunctionExpression']);
const MAX_ALIAS_DEPTH = 12;

function path(node) {
    if (node?.type === 'ThisExpression') return 'this';
    if (node?.type === 'Identifier') return node.name;
    if (node?.type === 'MemberExpression' && !node.computed) {
        const base = path(node.object);
        if (base) return base + '.' + node.property.name;
    }
    return null;
}

function children(node, fn) {
    for (const key in node) {
        if (key === 'type' || key === 'start' || key === 'end') continue;
        const value = node[key];
        if (Array.isArray(value)) { for (const child of value) if (child && typeof child.type === 'string') fn(child); }
        else if (value && typeof value.type === 'string') fn(value);
    }
}

// Byte offsets: frames come from the Python side as UTF-8 byte positions.
const byteOffsets = (() => {
    // Map UTF-16 index -> UTF-8 byte offset lazily through a cumulative table at line granularity.
    const table = new Uint32Array(source.length + 1);
    let bytes = 0;
    for (let i = 0; i < source.length; i++) {
        table[i] = bytes;
        const code = source.charCodeAt(i);
        if (code < 0x80) bytes += 1;
        else if (code < 0x800) bytes += 2;
        else if (code >= 0xd800 && code <= 0xdbff) { bytes += 4; table[++i] = bytes; }
        else bytes += 3;
    }
    table[source.length] = bytes;
    return table;
})();
const byte = index => byteOffsets[index];

// Scopes: each function records its own var/let/const/function/param bindings and its parent.
const scopes = [];
const scopeOf = new Map();
const classes = [];

function declare(scope, name, init, kind) {
    const rows = scope.bindings.get(name) || [];
    rows.push({init, kind});
    scope.bindings.set(name, rows);
}

function classShape(call) {
    let callee = call.callee;
    if (callee.type !== 'FunctionExpression' || callee.params.length > 1) return null;
    if (callee.params.length === 1 && callee.params[0].type !== 'Identifier') return null;
    const first = callee.body.body[0];
    if (first?.type !== 'FunctionDeclaration' || !first.id) return null;
    const ctor = first.id.name;
    let anchored = false;
    const scan = node => {
        if (anchored) return;
        if (node.type === 'MemberExpression' && path(node) === ctor + '.prototype') anchored = true;
        else if (node.type === 'ReturnStatement' && node.argument && path(node.argument) === ctor) anchored = true;
        else if (node.type === 'SequenceExpression' && path(node.expressions.at(-1)) === ctor) anchored = true;
        else if (!FUNCTIONS.has(node.type)) children(node, scan);
    };
    callee.body.body.slice(1).forEach(scan);
    return anchored ? {ctor, fn: callee, ctorNode: first} : null;
}

function walk(node, scope) {
    if (FUNCTIONS.has(node.type)) {
        const inner = {id: scopes.length, parent: scope, bindings: new Map(), node};
        scopes.push(inner);
        scopeOf.set(node, inner);
        if (node.type === 'FunctionDeclaration' && node.id) declare(scope, node.id.name, node, 'function');
        if (node.type === 'FunctionExpression' && node.id) declare(inner, node.id.name, node, 'function');
        for (const param of node.params) if (param.type === 'Identifier') declare(inner, param.name, null, 'param');
        if (node.body.type === 'BlockStatement') node.body.body.forEach(child => walk(child, inner));
        else walk(node.body, inner);
        return;
    }
    if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier') declare(scope, node.id.name, node.init, 'var');
    if (node.type === 'AssignmentExpression' && node.operator === '=' && node.left.type === 'Identifier') {
        declare(scope, node.left.name, node.right, 'assign');
    }
    if (node.type === 'CallExpression') {
        const shape = classShape(node);
        if (shape) classes.push({call: node, scope, ...shape});
    }
    children(node, child => walk(child, scope));
}
const root = {id: 0, parent: null, bindings: new Map(), node: ast};
scopes.push(root);
ast.body.forEach(child => walk(child, root));

function lookup(scope, name) {
    for (let s = scope; s; s = s.parent) {
        const rows = s.bindings.get(name);
        if (rows) return rows;
    }
    return null;
}

// Follow `var a = b` identifier aliases to the single initializer of the final binding.
function bindingInit(name, scope) {
    for (let depth = 0; depth <= MAX_ALIAS_DEPTH; depth++) {
        const inits = (lookup(scope, name) || []).map(r => r.init).filter(Boolean);
        if (inits.length !== 1) return null;
        // `base = (decorator.property, function (e) {...}(cc.Component))`: the last expression is the value.
        const init = inits[0].type === 'SequenceExpression' ? inits[0].expressions.at(-1) : inits[0];
        if (init.type !== 'Identifier') return init;
        name = init.name;
    }
    return null;
}

// Resolve an expression to a stable dotted name through single-assignment aliases.
function resolve(node, scope, depth = 0) {
    const name = path(node);
    if (!name || depth > MAX_ALIAS_DEPTH) return name;
    const [head, ...rest] = name.split('.');
    if (head === 'this') return name;
    const rows = lookup(scope, head);
    if (!rows || rows.length !== 1 || rows[0].kind === 'param' || !rows[0].init) return name;
    const init = rows[0].init;
    const target = path(init) ? resolve(init, scope, depth + 1) : null;
    return target ? [target, ...rest].join('.') : name;
}

function literalKind(node, scope) {
    if (!node) return {kind: 'undefined'};
    switch (node.type) {
        case 'Literal':
            if (node.regex) return {kind: 'regexp'};
            if (node.value === null) return {kind: 'null'};
            if (typeof node.value === 'number') return {kind: 'number', value: node.value};
            if (typeof node.value === 'string') return {kind: 'string', value: node.value};
            if (typeof node.value === 'boolean') return {kind: 'bool', value: node.value};
            return {kind: 'expression'};
        case 'TemplateLiteral': return {kind: 'string'};
        case 'Identifier': return node.name === 'undefined' ? {kind: 'undefined'} : {kind: 'binding', detail: resolve(node, scope)};
        case 'UnaryExpression':
            if (node.operator === 'void') return {kind: 'undefined'};
            if (node.operator === '!') {
                const operand = node.argument;
                return operand.type === 'Literal' && typeof operand.value === 'number' ? {kind: 'bool', value: !operand.value} : {kind: 'bool'};
            }
            if ((node.operator === '-' || node.operator === '+') && node.argument.type === 'Literal' && typeof node.argument.value === 'number') {
                return {kind: 'number', value: node.operator === '-' ? -node.argument.value : node.argument.value};
            }
            if (node.operator === '-' || node.operator === '+') return {kind: 'number'};
            if (node.operator === 'typeof') return {kind: 'string'};
            return {kind: 'expression'};
        case 'ArrayExpression': {
            const kinds = [...new Set(node.elements.map(e => literalKind(e, scope).kind))];
            return {kind: 'array', detail: kinds.length === 1 ? kinds[0] : kinds.length ? 'mixed' : 'empty'};
        }
        case 'ObjectExpression': return {kind: 'object', detail: node.properties.length ? 'members' : 'empty'};
        case 'NewExpression': return {kind: 'new', detail: resolve(node.callee, scope) || 'expression'};
        case 'CallExpression': return {kind: 'call', detail: resolve(node.callee, scope) || 'expression'};
        case 'FunctionExpression': case 'ArrowFunctionExpression': return {kind: 'function'};
        case 'BinaryExpression':
            if (['-', '*', '/', '%', '**', '|', '&', '^', '<<', '>>', '>>>'].includes(node.operator)) return {kind: 'number'};
            if (['==', '===', '!=', '!==', '<', '<=', '>', '>=', 'instanceof', 'in'].includes(node.operator)) return {kind: 'bool'};
            return {kind: 'expression'};
        default: return {kind: 'expression'};
    }
}

function propertyType(node, scope) {
    if (!node) return null;
    if (node.type === 'ObjectExpression') {
        const types = node.properties.filter(p => !p.computed && (p.key?.name || p.key?.value) === 'type');
        if (types.length !== 1) return {declared: null, options: true};
        node = types[0].value;
    }
    if (node.type === 'ArrayExpression' && node.elements.length === 1) {
        const element = propertyType(node.elements[0], scope);
        return element?.declared ? {declared: element.declared + '[]'} : {declared: 'array'};
    }
    const name = resolve(node, scope);
    return name ? {declared: name} : {declared: null};
}

function memberUse(method, scope, aliases) {
    const uses = [];
    const local = new Set(aliases);
    const visit = (node, thisBound) => {
        if (FUNCTIONS.has(node.type)) {
            const keepsThis = node.type === 'ArrowFunctionExpression';
            const body = node.body;
            if (body.type === 'BlockStatement') body.body.forEach(child => visit(child, thisBound && keepsThis));
            else visit(body, thisBound && keepsThis);
            return;
        }
        if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier' && node.init?.type === 'ThisExpression' && thisBound) {
            local.add(node.id.name);
        }
        const own = n => n?.type === 'MemberExpression' && !n.computed &&
            ((n.object.type === 'ThisExpression' && thisBound) || (n.object.type === 'Identifier' && local.has(n.object.name)));
        if (node.type === 'AssignmentExpression' && own(node.left)) {
            uses.push({member: node.left.property.name, use: 'write',
                       // `+=` concatenates when either side is a string: a number only with a number added.
                       value: node.operator === '=' ? literalKind(node.right, scope)
                           : node.operator !== '+=' || literalKind(node.right, scope).kind === 'number' ? {kind: 'number'} : {kind: 'expression'}});
            visit(node.right, thisBound);
            return;
        }
        if (node.type === 'UpdateExpression' && own(node.argument)) {
            uses.push({member: node.argument.property.name, use: 'write', value: {kind: 'number'}});
            return;
        }
        if (node.type === 'CallExpression' && own(node.callee)) {
            uses.push({member: node.callee.property.name, use: 'call'});
            node.arguments.forEach(arg => visit(arg, thisBound));
            return;
        }
        if (own(node)) { uses.push({member: node.property.name, use: 'read'}); return; }
        // An async body passes `this` to its helpers (`__awaiter(this, ..., function () {...})`, `__generator(this,
        // function (t) {...})`), which call the function with it: its `this` is the instance.
        if (node.type === 'CallExpression' && thisBound && node.arguments[0]?.type === 'ThisExpression') {
            visit(node.callee, thisBound);
            for (const arg of node.arguments) {
                if (arg.type === 'FunctionExpression' && arg === node.arguments[node.arguments.length - 1]) {
                    if (arg.body.type === 'BlockStatement') arg.body.body.forEach(child => visit(child, true));
                } else visit(arg, thisBound);
            }
            return;
        }
        children(node, child => visit(child, thisBound));
    };
    if (method.body.type === 'BlockStatement') method.body.body.forEach(child => visit(child, true));
    else visit(method.body, true);
    return uses;
}

const byCall = new Map(classes.map(c => [c.call, c]));

// Scripts published as one table of modules, `{name: [function(require, module, exports) {...}, {request: name}]}`:
// `var base = require("./Base")` and `base.default` name a class that another module of the table exports.
const moduleOf = new Map();
(function find(node) {
    if (node.type === 'ObjectExpression') for (const entry of node.properties) {
        const pair = entry.value?.type === 'ArrayExpression' && entry.value.elements.length === 2 ? entry.value.elements : null;
        if (pair && pair[0]?.type === 'FunctionExpression' && pair[1]?.type === 'ObjectExpression')
            moduleOf.set(pair[0], {table: node, deps: pair[1]});
    }
    children(node, find);
})(ast);
const property = (object, name) => object.properties.find(p => (p.key?.name ?? String(p.key?.value)) === name)?.value;

function exportedClass(node, scope) {
    if (node?.type !== 'MemberExpression' || node.computed || node.object.type !== 'Identifier') return null;
    const call = bindingInit(node.object.name, scope);
    if (call?.type !== 'CallExpression' || call.callee.type !== 'Identifier' || typeof call.arguments[0]?.value !== 'string') return null;
    for (const [fn, module] of moduleOf) {
        if (call.start < fn.start || call.end > fn.end || fn.params[0]?.name !== call.callee.name) continue;
        const key = property(module.deps, call.arguments[0].value)?.value;
        const target = key == null ? null : property(module.table, String(key))?.elements?.[0];
        if (!moduleOf.has(target)) return null;
        const names = [target.params[2]?.name + '.' + node.property.name, target.params[1]?.name + '.exports.' + node.property.name];
        const found = [];
        const visit = item => {
            if (item.type === 'AssignmentExpression' && names.includes(path(item.left))) found.push(item.right);
            if (!FUNCTIONS.has(item.type)) children(item, visit);
        };
        children(target.body, visit);
        // `exports.default = void 0` comes first in some builds; two real values leave the export undecided.
        const values = found.filter(value => value.type === 'Identifier');
        return values.length === 1 ? bindingInit(values[0].name, scopeOf.get(target)) : null;
    }
    return null;
}

// Creator 2.4 wraps each script module in cc._RF.push(module, "uuid", "Name") ... cc._RF.pop().
function sourceFrames() {
    const marks = [];
    const visit = node => {
        if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression' && !node.callee.computed) {
            const owner = path(node.callee.object), name = node.callee.property.name;
            if (owner === 'cc._RF' && name === 'push' && typeof node.arguments[1]?.value === 'string' &&
                typeof node.arguments[2]?.value === 'string') {
                marks.push({offset: byte(node.start), push: true, uuid: node.arguments[1].value, script: node.arguments[2].value});
            } else if (owner === 'cc._RF' && name === 'pop' && node.arguments.length === 0) {
                marks.push({offset: byte(node.start), push: false});
            }
        }
        children(node, visit);
    };
    visit(ast);
    marks.sort((a, b) => a.offset - b.offset);
    const result = [], stack = [];
    for (const mark of marks) {
        if (mark.push) stack.push(mark);
        else if (stack.length) {
            const begin = stack.pop();
            result.push({begin: begin.offset, end: mark.offset, script: begin.script, uuid: begin.uuid});
        }
    }
    return result;
}
const frames = (request.frames || sourceFrames()).slice().sort((a, b) => a.begin - b.begin);
if (!request.frames) process.stdout.write(JSON.stringify({frames}) + '\n');
function frameOf(offset) {
    let lo = 0, hi = frames.length - 1, found = null;
    while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (frames[mid].begin <= offset) { found = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return found !== null && offset < frames[found].end ? frames[found] : null;
}

for (const cls of classes) {
    const {ctor, fn, ctorNode, call, scope} = cls;
    const inner = scopeOf.get(fn);
    const start = byte(call.start);
    const frame = frameOf(start);
    const fields = [], decorated = [], methods = [], statics = [], decorators = [], accessors = [];
    let registered = false, className = null;

    // Constructor: `var t = null !== e && e.apply(this, arguments) || this` names the instance.
    const selfNames = new Set();
    const ctorScope = scopeOf.get(ctorNode);
    const ctorWalk = (node, thisBound) => {
        if (FUNCTIONS.has(node.type)) return;
        if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier' && node.init) {
            let found = false;
            const probe = n => { if (n.type === 'ThisExpression') found = true; else if (!FUNCTIONS.has(n.type)) children(n, probe); };
            probe(node.init);
            if (found) selfNames.add(node.id.name);
        }
        if (node.type === 'AssignmentExpression' && node.left.type === 'MemberExpression' && !node.left.computed) {
            const object = node.left.object;
            if ((object.type === 'ThisExpression' && thisBound) || (object.type === 'Identifier' && selfNames.has(object.name))) {
                fields.push({name: node.left.property.name, init: literalKind(node.right, ctorScope)});
            }
        }
        children(node, child => ctorWalk(child, thisBound));
    };
    ctorNode.body.body.forEach(child => ctorWalk(child, true));

    const ctorUses = memberUse(ctorNode, ctorScope, selfNames).filter(u => u.use !== 'write');
    const uses = [...ctorUses];
    const visitBody = node => {
        if (node === ctorNode) return;
        if (node.type === 'AssignmentExpression' && node.operator === '=' && node.left.type === 'MemberExpression' && !node.left.computed) {
            const target = path(node.left.object);
            const name = node.left.property.name;
            if (target === ctor + '.prototype') {
                if (FUNCTIONS.has(node.right.type)) {
                    methods.push({name, kind: 'method', start: byte(node.right.start), end: byte(node.right.end)});
                    uses.push(...memberUse(node.right, scopeOf.get(node.right), []).map(u => ({...u, method: name})));
                } else {
                    statics.push({name, kind: 'prototype_value', value: literalKind(node.right, inner)});
                }
                return;
            }
            if (target === ctor && !FUNCTIONS.has(node.right.type)) {
                statics.push({name, kind: 'static_value', value: literalKind(node.right, inner)});
                visitBody(node.right);
                return;
            }
            if (target === ctor) {
                statics.push({name, kind: 'static_method', start: byte(node.right.start), end: byte(node.right.end)});
                return;
            }
        }
        // Class decorators: `ctor = decorate([ccclass, ...], ctor)`; minifiers often drop the assignment.
        const decoration = node.type === 'AssignmentExpression' && node.left.type === 'Identifier' && node.left.name === ctor
            ? node.right : node;
        if (decoration.type === 'CallExpression' && decoration.arguments.length === 2 &&
            decoration.arguments[0].type === 'ArrayExpression' && path(decoration.arguments[1]) === ctor) {
            for (const item of decoration.arguments[0].elements) {
                const head = item?.type === 'CallExpression' ? item.callee : item;
                const name = resolve(head, inner);
                decorators.push(name);
                if (name && /(^|\.)ccclass$/.test(name)) {
                    registered = true;
                    if (item.type === 'CallExpression' && typeof item.arguments[0]?.value === 'string') className = item.arguments[0].value;
                }
            }
            return;
        }
        if (node.type === 'CallExpression' && node.arguments.length >= 3 && node.arguments[0].type === 'ArrayExpression' &&
            typeof node.arguments[2]?.value === 'string') {
            const target = path(node.arguments[1]);
            if (target === ctor + '.prototype' || target === ctor) {
                // TypeScript passes a method's descriptor as `null`, a property's as `void 0`.
                const method = node.arguments[3]?.type === 'Literal' && node.arguments[3].value === null;
                const row = {name: node.arguments[2].value, static: target === ctor, decorators: [], type: null, ...(method ? {method: true} : {})};
                for (const item of node.arguments[0].elements) {
                    const head = item?.type === 'CallExpression' ? item.callee : item;
                    const name = resolve(head, inner);
                    row.decorators.push(name);
                    if (name && /(^|\.)property$/.test(name)) {
                        const declared = item.type === 'CallExpression' ? propertyType(item.arguments[0], inner) : {declared: null};
                        row.type = declared?.declared || null;
                    }
                }
                decorated.push(row);
                return;
            }
        }
        // An accessor on the class itself (`Object.defineProperty(C, "isLost", {get})`): listed apart from statics, so
        // the rules for which classes leave the host stay as they were.
        if (node.type === 'CallExpression' && resolve(node.callee, inner) === 'Object.defineProperty' &&
            path(node.arguments[0]) === ctor && typeof node.arguments[1]?.value === 'string' &&
            node.arguments[2]?.type === 'ObjectExpression') {
            for (const prop of node.arguments[2].properties) {
                const key = prop.key?.name || prop.key?.value;
                if ((key === 'get' || key === 'set') && FUNCTIONS.has(prop.value?.type))
                    accessors.push({name: node.arguments[1].value, kind: 'static_' + key, start: byte(prop.value.start), end: byte(prop.value.end)});
            }
            return;
        }
        if (node.type === 'CallExpression' && resolve(node.callee, inner) === 'Object.defineProperty' &&
            path(node.arguments[0]) === ctor + '.prototype' && typeof node.arguments[1]?.value === 'string' &&
            node.arguments[2]?.type === 'ObjectExpression') {
            for (const prop of node.arguments[2].properties) {
                const key = prop.key?.name || prop.key?.value;
                if ((key === 'get' || key === 'set') && FUNCTIONS.has(prop.value?.type)) {
                    methods.push({name: node.arguments[1].value, kind: key, start: byte(prop.value.start), end: byte(prop.value.end)});
                    uses.push(...memberUse(prop.value, scopeOf.get(prop.value), [])
                        .map(u => ({...u, method: node.arguments[1].value + ':' + key})));
                }
            }
            return;
        }
        if (FUNCTIONS.has(node.type)) return;
        children(node, visitBody);
    };
    fn.body.body.slice(1).forEach(visitBody);

    // Base: the IIFE argument. A local binding initialized by another class IIFE names that class.
    let base = null;
    if (fn.params.length === 1) {
        const argument = call.arguments[0];
        const expression = resolve(argument, scope);
        base = {expression, kind: 'unresolved'};
        if (expression && /^(cc|sp|dragonBones)\./.test(expression)) base = {expression, kind: 'engine'};
        else if (argument?.type === 'Identifier') {
            const target = byCall.get(bindingInit(argument.name, scope));
            if (target) base = {expression, kind: 'class', classStart: byte(target.call.start)};
        } else if (argument?.type === 'CallExpression' && byCall.get(argument)) {
            // The base written in place: `function(e){...}(function(){ function e(){} ...; return e }())`.
            base = {expression, kind: 'class', classStart: byte(argument.start)};
        } else {
            const target = byCall.get(exportedClass(argument, scope));
            if (target) base = {expression, kind: 'class', classStart: byte(target.call.start)};
        }
    }
    let binding = null;
    for (const [name, rows] of scope.bindings) {
        if (rows.length === 1 && rows[0].init === call) { binding = name; break; }
    }
    const members = Object.create(null);
    for (const use of uses) {
        const row = members[use.member] ||= {read: 0, write: 0, call: 0, writeKinds: [], methods: []};
        row[use.use] += 1;
        if (use.use === 'write' && use.value) row.writeKinds.push(use.value.detail ? use.value.kind + ':' + use.value.detail : use.value.kind);
        if (use.method && !row.methods.includes(use.method)) row.methods.push(use.method);
    }
    for (const row of Object.values(members)) row.writeKinds = [...new Set(row.writeKinds)].sort();
    process.stdout.write(JSON.stringify({
        start, end: byte(call.end), binding, frame: frame && {script: frame.script, uuid: frame.uuid, begin: frame.begin},
        registered, className, decorators, base, fields, decorated, methods, statics, accessors, members,
        constructor: {start: byte(ctorNode.start), end: byte(ctorNode.end)},
    }) + '\n');
}
