// Names the source gives classes it does not name itself: a minified class is a binding, and the program stores it
// under a property name (`exports.Name = C`, `X.Name = C`, `{Name: C}`) or a variable (`var Name = C`).
// argv[2]: source path. stdin: {"rows": [{start, end, binding}]}. stdout: {"<row start>": {"<name>": count}}.
// Static only; nothing is executed.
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
const parent = bindings.parent;
// The declaration of each row's binding: the declarator whose initializer holds the class wrapper.
const rows = request.rows || [];
const wanted = new Map();
const names = {};
const stack = [ast];
while (stack.length) {
    const n = stack.pop();
    if (!n || typeof n.type !== 'string') continue;
    if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.init) {
        const start = byteAt[n.init.start], end = byteAt[n.init.end];
        for (const row of rows) if (row.binding === n.id.name && row.start >= start && row.end <= end) {
            const b = bindings.resolve(n.id);
            if (b) wanted.set(b, row.start);
        }
    }
    for (const k in n) {
        if (k === 'type' || k === 'start' || k === 'end') continue;
        const v = n[k];
        if (Array.isArray(v)) v.forEach(c => stack.push(c)); else if (v && typeof v.type === 'string') stack.push(v);
    }
}
const add = (start, name) => {
    if (!/^[A-Z][A-Za-z0-9_]*$/.test(name)) return;
    const counts = names[start] || (names[start] = {});
    counts[name] = (counts[name] || 0) + 1;
};
const walk = [ast];
while (walk.length) {
    const n = walk.pop();
    if (!n || typeof n.type !== 'string') continue;
    if (n.type === 'Identifier') {
        const b = wanted.size ? bindings.resolve(n) : null;
        const start = b ? wanted.get(b) : undefined;
        if (start !== undefined && b.id !== n) {
            const up = parent.get(n);
            if (up && up.type === 'Property' && up.value === n && !up.computed && up.key.type === 'Identifier') add(start, up.key.name);
            else if (up && up.type === 'AssignmentExpression' && up.right === n && up.left.type === 'MemberExpression' && !up.left.computed)
                add(start, up.left.property.name);
            else if (up && up.type === 'VariableDeclarator' && up.init === n && up.id.type === 'Identifier') add(start, up.id.name);
        }
    }
    for (const k in n) {
        if (k === 'type' || k === 'start' || k === 'end') continue;
        const v = n[k];
        if (Array.isArray(v)) v.forEach(c => walk.push(c)); else if (v && typeof v.type === 'string') walk.push(v);
    }
}
process.stdout.write(JSON.stringify(names));
