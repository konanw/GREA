// Namespace exports of compiled classes, and the globals those namespaces are published as. Never loads or
// executes the source program. argv[2]: source path. stdout: one JSON object per line:
//   {"export": "<name>", "namespace": "<binding>", "namespaceStart": <byte>, "classStart": <byte of the class IIFE call>}
//   {"global": "<name>", "namespace": "<binding>", "namespaceStart": <byte>}
//   {"dispatch": "<document key>", "method": "decode", "classStart": <byte>, "functionStart": <byte>, "merge": <bool>,
//    "dispatcher": "<member>"|null, "namespace": "<binding>"|null, "namespaceStart": <byte>|null}
//   {"after": "<method>", "classStart": <byte>, "functionStart": <byte>}
// A dispatch is `for (var i in doc) "Key" === i && Table.decode(doc[i], merge)`: the function hands each member of a
// decoded document to the table its key names. Calls on tables after that loop (`Table.link()`) are listed as after.
// TypeScript writes a namespace as `!function(e){ ...; e.Name = v; }(ns || (ns = {}))` with `var v = function(){...}()`.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');

const source = fs.readFileSync(process.argv[2], 'utf8');
const ast = acorn.parse(source, {ecmaVersion: 'latest', allowReturnOutsideFunction: true, allowHashBang: true});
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
const bindings = require('./source-bindings.cjs')(ast, byteAt);
const FUNCTIONS = new Set(['FunctionExpression', 'ArrowFunctionExpression', 'FunctionDeclaration']);

// The namespace binding a function parameter stands for: `function(e){...}(ns || (ns = {}))`.
function namespaceOf(param) {
    if (param.kind !== 'parameter') return null;
    const fn = param.node, call = bindings.parent.get(fn);
    if (!call || call.type !== 'CallExpression' || call.callee !== fn || fn.params[0] !== param.id) return null;
    const arg = call.arguments[0];
    if (!arg || arg.type !== 'LogicalExpression' || arg.operator !== '||' || arg.left.type !== 'Identifier') return null;
    const right = arg.right;
    if (right.type !== 'AssignmentExpression' || right.left.type !== 'Identifier' || right.left.name !== arg.left.name ||
        right.right.type !== 'ObjectExpression' || right.right.properties.length) return null;
    return bindings.resolve(arg.left);
}
// The class IIFE call a binding is initialized with: `var v = function(){ function e(){} ...; return e; }()`.
function classCall(binding) {
    if (!binding || binding.kind !== 'var' || binding.node.type !== 'VariableDeclarator') return null;
    const init = binding.node.init;
    return init && init.type === 'CallExpression' && FUNCTIONS.has(init.callee.type) && !init.arguments.length ? init : null;
}

const last = node => node && node.type === 'SequenceExpression' ? node.expressions[node.expressions.length - 1] : node;
const sequence = node => node.type === 'SequenceExpression' ? node.expressions : [node];
function loopBinding(loop) {
    const left = loop.left;
    if (left.type === 'VariableDeclaration' && left.declarations.length === 1 && left.declarations[0].id.type === 'Identifier')
        return bindings.resolve(left.declarations[0].id);
    return left.type === 'Identifier' ? bindings.resolve(left) : null;
}
// `"Key" === i && Table.method(doc[i], ...)` inside a for-in loop over doc.
function dispatchOf(node, key, doc, merge) {
    if (node.type !== 'LogicalExpression' || node.operator !== '&&') return null;
    const test = node.left, call = node.right;
    if (test.type !== 'BinaryExpression' || !['===', '=='].includes(test.operator)) return null;
    const [literal, name] = test.left.type === 'Literal' ? [test.left, test.right] : [test.right, test.left];
    if (literal.type !== 'Literal' || typeof literal.value !== 'string' || name.type !== 'Identifier' || bindings.resolve(name) !== key) return null;
    if (call.type !== 'CallExpression' || call.callee.type !== 'MemberExpression' || call.callee.computed) return null;
    const owner = call.callee.object, arg = call.arguments[0];
    if (owner.type !== 'Identifier' || !arg || arg.type !== 'MemberExpression' || !arg.computed) return null;
    if (arg.object.type !== 'Identifier' || bindings.resolve(arg.object) !== doc || arg.property.type !== 'Identifier' ||
        bindings.resolve(arg.property) !== key) return null;
    const table = classCall(bindings.resolve(owner));
    if (!table) return null;
    const second = call.arguments[1];
    return {dispatch: literal.value, method: call.callee.property.name, classStart: byteAt[table.start],
            merge: !!(second && second.type === 'Identifier' && merge && bindings.resolve(second) === merge)};
}
function dispatches(fn) {
    if (!FUNCTIONS.has(fn.type) || fn.body.type !== 'BlockStatement') return;
    const body = fn.body.body;
    const index = body.findIndex(s => s.type === 'ForInStatement');
    if (index < 0) return;
    const loop = body[index], source = last(loop.right);
    const doc = source && source.type === 'Identifier' ? bindings.resolve(source) : null;
    const key = loopBinding(loop);
    if (!doc || doc.kind !== 'parameter' || doc.node !== fn || !key) return;
    const merge = fn.params[1] && fn.params[1].type === 'Identifier' ? bindings.resolve(fn.params[1]) : null;
    const statements = loop.body.type === 'BlockStatement' ? loop.body.body : [loop.body];
    const found = [];
    for (const statement of statements) {
        if (statement.type !== 'ExpressionStatement') return;
        for (const part of sequence(statement.expression)) {
            const entry = dispatchOf(part, key, doc, merge);
            if (!entry) return;
            found.push(entry);
        }
    }
    if (!found.length) return;
    const functionStart = byteAt[fn.start];
    // The member the function is published as: `ns.decodeConfig = function (doc, merge) {...}`.
    const assigned = bindings.parent.get(fn);
    let dispatcher = null, ns = null;
    if (assigned && assigned.type === 'AssignmentExpression' && assigned.right === fn && assigned.left.type === 'MemberExpression' &&
        !assigned.left.computed) {
        dispatcher = assigned.left.property.name;
        const owner = assigned.left.object;
        const param = owner.type === 'Identifier' ? bindings.resolve(owner) : null;
        ns = param && namespaceOf(param);
    }
    for (const entry of found)
        process.stdout.write(JSON.stringify(Object.assign(entry, {functionStart, dispatcher, namespace: ns ? ns.name : null,
            namespaceStart: ns ? ns.start : null})) + '\n');
    for (const statement of body.slice(index + 1)) {
        if (statement.type !== 'ExpressionStatement') continue;
        for (const part of sequence(statement.expression)) {
            if (part.type !== 'CallExpression' || part.callee.type !== 'MemberExpression' || part.callee.computed ||
                part.callee.object.type !== 'Identifier') continue;
            const table = classCall(bindings.resolve(part.callee.object));
            if (table) process.stdout.write(JSON.stringify({after: part.callee.property.name, classStart: byteAt[table.start], functionStart}) + '\n');
        }
    }
}

const stack = [ast];
while (stack.length) {
    const node = stack.pop();
    if (!node || typeof node.type !== 'string') continue;
    dispatches(node);
    if (node.type === 'AssignmentExpression' && node.operator === '=' && node.left.type === 'MemberExpression' && !node.left.computed) {
        const owner = node.left.object, value = node.right;
        if (owner.type === 'Identifier' && value.type === 'Identifier') {
            const param = bindings.resolve(owner);
            const ns = param && namespaceOf(param);
            const call = ns && classCall(bindings.resolve(value));
            if (call) process.stdout.write(JSON.stringify({export: node.left.property.name, namespace: ns.name,
                namespaceStart: ns.start, classStart: byteAt[call.start]}) + '\n');
            // `window.config = ns` publishes the namespace as a global.
            const target = bindings.resolve(value);
            if (['window', 'globalThis', 'self'].includes(owner.name) && !bindings.resolve(owner) && target && target.kind === 'var')
                process.stdout.write(JSON.stringify({global: node.left.property.name, namespace: target.name, namespaceStart: target.start}) + '\n');
        }
    }
    for (const key in node) {
        if (key === 'type' || key === 'start' || key === 'end') continue;
        const value = node[key];
        if (Array.isArray(value)) value.forEach(v => stack.push(v)); else if (value && typeof value.type === 'string') stack.push(value);
    }
}
