// Classes the program constructs with `new`: such an instance has no node, so a component cannot hold its fields.
// argv[2]: source path. stdin: {"rows": [{start, end, binding, script}]} (byte offsets of each class wrapper).
// stdout: {"<row start>": <byte offset of the first new>}. Static only; nothing is executed.
//
// A row's class is named by its wrapper's class function, the variable the wrapper's result is stored in, and any
// variable only ever assigned one of those (or a decorator call on one). `new X.Script(...)` with the row's script
// name as the member also counts: modules reach each other's classes through their exports.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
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
const rows = request.rows || [];
const byStart = new Map(rows.map(r => [r.start, r]));
const byScript = new Map();
for (const r of rows) if (r.script) byScript.set(r.script, byScript.has(r.script) ? null : r.start);

const nodes = [];
{
    const stack = [ast];
    while (stack.length) {
        const n = stack.pop();
        if (!n || typeof n.type !== 'string') continue;
        nodes.push(n);
        for (const k in n) {
            if (k === 'type' || k === 'start' || k === 'end') continue;
            const v = n[k];
            if (Array.isArray(v)) v.forEach(c => stack.push(c)); else if (v && typeof v.type === 'string') stack.push(v);
        }
    }
}
// The bindings that are each row's class.
const classOf = new Map();
const mark = (binding, start) => { if (binding && !classOf.has(binding)) { classOf.set(binding, start); return true; } return false; };
for (const n of nodes) {
    if (!/Function/.test(n.type) || n.type === 'ArrowFunctionExpression' || n.body?.type !== 'BlockStatement') continue;
    const row = byStart.get(byteAt[n.start]);
    if (!row) continue;
    const declared = n.body.body.find(s => s.type === 'FunctionDeclaration' && s.id);
    if (declared) mark(bindings.resolve(declared.id), row.start);
}
for (const n of nodes) {
    if (n.type !== 'VariableDeclarator' || n.id.type !== 'Identifier' || !n.init) continue;
    const start = byteAt[n.init.start], end = byteAt[n.init.end];
    for (const row of rows) if (row.binding === n.id.name && row.start >= start && row.end <= end) mark(bindings.resolve(n.id), row.start);
}
// A variable every write of which gives it a class (`o = i`, `a = i = n([...], i)`) is that class.
const writes = new Map();
const valueClass = v => {
    if (v?.type === 'Identifier') return classOf.get(bindings.resolve(v));
    if (v?.type === 'AssignmentExpression' && v.operator === '=') return valueClass(v.right);
    if (v?.type === 'CallExpression' && v.arguments.length) return valueClass(v.arguments[v.arguments.length - 1]);
    return undefined;
};
for (const n of nodes) {
    let id = null, value;
    if (n.type === 'AssignmentExpression' && n.operator === '=' && n.left.type === 'Identifier') { id = n.left; value = n.right; }
    else if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.init) { id = n.id; value = n.init; }
    else if ((n.type === 'AssignmentExpression' && n.left.type === 'Identifier') || (n.type === 'UpdateExpression' && n.argument.type === 'Identifier')) {
        const b = bindings.resolve(n.left || n.argument);
        if (b) (writes.get(b) || writes.set(b, []).get(b)).push(null);
        continue;
    }
    if (!id) continue;
    const b = bindings.resolve(id);
    if (b) (writes.get(b) || writes.set(b, []).get(b)).push(value);
}
for (let changed = true; changed; ) {
    changed = false;
    for (const [b, values] of writes) {
        if (classOf.has(b) || b.kind === 'parameter' || !values.length) continue;
        const starts = new Set(values.map(valueClass));
        if (starts.size === 1 && !starts.has(undefined)) changed = mark(b, [...starts][0]) || changed;
    }
}
const found = {};
for (const n of nodes) {
    if (n.type !== 'NewExpression') continue;
    let start;
    if (n.callee.type === 'Identifier') start = classOf.get(bindings.resolve(n.callee));
    else if (n.callee.type === 'MemberExpression' && !n.callee.computed && n.callee.property.type === 'Identifier')
        start = byScript.get(n.callee.property.name) ?? undefined;
    if (start === undefined || start === null) continue;
    const at = byteAt[n.start];
    if (!(start in found) || at < found[start]) found[start] = at;
}
process.stdout.write(JSON.stringify(found));
