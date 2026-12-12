// Functions a module function holds directly, among its own statements: `function f(){...}`, `var f = function(){...}`,
// the function members of an object literal it stores (`var M = {get: function(){...}}`, named M_get), and the functions
// a TypeScript namespace block assigns (`!function(e){ e.load = function(){...} }(ns || (ns = {}))`, named ns_load).
// Never loads or executes the source. argv[2]: source path; stdin: {"modules": [<byte start of each module function>]}.
// stdout: one JSON object per module with such functions:
//   {"module": <byte start>, "end": <byte end>, "functions": [{"name", "start", "end"}]}
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');

const source = fs.readFileSync(process.argv[2], 'utf8');
const request = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');
const wanted = new Set(request.modules || []);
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

// `!function(e){ ...; e.f = function(){...}; ... }(ns || (ns = {}))`: the functions the block assigns on its namespace.
function namespaceBlock(expression) {
    const call = expression.type === 'UnaryExpression' ? expression.argument : expression;
    if (!call || call.type !== 'CallExpression' || !/Function/.test(call.callee.type) || call.callee.params.length !== 1) return null;
    const param = call.callee.params[0], arg = call.arguments[0];
    if (param.type !== 'Identifier' || !arg || arg.type !== 'LogicalExpression' || arg.operator !== '||' || arg.left.type !== 'Identifier' ||
        arg.right.type !== 'AssignmentExpression' || arg.right.left.type !== 'Identifier' || arg.right.left.name !== arg.left.name) return null;
    const found = [];
    const visit = x => {
        if (x.type === 'SequenceExpression') return x.expressions.forEach(visit);
        if (x.type === 'AssignmentExpression' && x.operator === '=' && x.left.type === 'MemberExpression' && !x.left.computed &&
            x.left.object.type === 'Identifier' && x.left.object.name === param.name && x.right.type === 'FunctionExpression')
            found.push({name: arg.left.name + '_' + x.left.property.name, start: byteAt[x.right.start], end: byteAt[x.right.end]});
    };
    for (const statement of call.callee.body.body) if (statement.type === 'ExpressionStatement') visit(statement.expression);
    return found;
}

const stack = [ast];
while (stack.length) {
    const node = stack.pop();
    if (!node || typeof node.type !== 'string') continue;
    if (/Function/.test(node.type) && wanted.has(byteAt[node.start]) && node.body.type === 'BlockStatement') {
        const functions = [];
        for (const item of node.body.body) {
            if (item.type === 'FunctionDeclaration' && item.id)
                functions.push({name: item.id.name, start: byteAt[item.start], end: byteAt[item.end]});
            if (item.type === 'VariableDeclaration')
                for (const d of item.declarations) {
                    if (d.id.type !== 'Identifier' || !d.init) continue;
                    if (d.init.type === 'FunctionExpression')
                        functions.push({name: d.id.name, start: byteAt[d.init.start], end: byteAt[d.init.end]});
                    if (d.init.type === 'ObjectExpression')
                        for (const p of d.init.properties) {
                            const key = p.type === 'Property' && !p.computed && p.kind === 'init' && p.key.type === 'Identifier' ? p.key.name : null;
                            if (key && p.value.type === 'FunctionExpression')
                                functions.push({name: d.id.name + '_' + key, start: byteAt[p.value.start], end: byteAt[p.value.end]});
                        }
                }
            const block = item.type === 'ExpressionStatement' ? namespaceBlock(item.expression) : null;
            if (block) functions.push(...block);
        }
        if (functions.length) process.stdout.write(JSON.stringify({module: byteAt[node.start], end: byteAt[node.end], functions}) + '\n');
    }
    for (const key in node) {
        if (key === 'type' || key === 'start' || key === 'end') continue;
        const value = node[key];
        if (Array.isArray(value)) value.forEach(v => stack.push(v)); else if (value && typeof value.type === 'string') stack.push(value);
    }
}
