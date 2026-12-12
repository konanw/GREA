'use strict';
// Only parse the supplied text. Offsets in the output refer to its original UTF-8 bytes.
const fs = require('node:fs');
const crypto = require('node:crypto');
const acorn = require('../sources/acorn.cjs');
const job = JSON.parse(fs.readFileSync(0, 'utf8'));
const raw = Buffer.from(job.source, 'base64');
const source = new TextDecoder('utf-8', {fatal:true, ignoreBOM:true}).decode(raw);
const hosts = new Set(job.hostObjects), network = new Set(job.serviceCalls);
const tree = acorn.parse(source, {ecmaVersion:'latest', sourceType:job.sourceType});
const globalScope = {parent:null, bindings:new Set()};
const stack = [[tree, null, globalScope, globalScope]], rows = [];
const receiverNames = new Set([...hosts,...network].map(name => name.split('.')[0]));
function bind(scope, pattern) {
    if (!pattern) return;
    if (pattern.type === 'Identifier' && receiverNames.has(pattern.name)) scope.bindings.add(pattern.name);
    else if (pattern.type === 'RestElement') bind(scope, pattern.argument);
    else if (pattern.type === 'AssignmentPattern') bind(scope, pattern.left);
    else if (pattern.type === 'ObjectPattern') for (const p of pattern.properties) bind(scope,p.value || p.argument);
    else if (pattern.type === 'ArrayPattern') for (const child of pattern.elements) bind(scope,child);
}
function shadowed(scope,name) {
    for (;scope;scope=scope.parent) if (scope.bindings.has(name)) return true;
    return false;
}
function pathOf(node) {
    const parts = [];
    while (node && node.type === 'MemberExpression') {
        const key = node.computed ? node.property.type === 'Literal' && node.property.value : node.property.name;
        if (typeof key !== 'string' || !key || key.includes('.')) return '';
        parts.unshift(key);
        node = node.object;
    }
    return node && node.type === 'Identifier' ? [node.name, ...parts].join('.') : '';
}
function literalUrl(node) {
    if (node && node.type === 'ObjectExpression') {
        // A spread or later dynamic property can override an earlier literal.
        const last = [...node.properties].reverse().find(p => p.type === 'SpreadElement' || p.computed ||
            (p.key.name || p.key.value) === 'url');
        node = last && last.type === 'Property' && !last.computed && last.kind === 'init' && last.value;
    }
    return node && node.type === 'Literal' && typeof node.value === 'string' ? node.value : null;
}
let count = 0;
while (stack.length) {
    let [node, parent, scope, fn] = stack.pop();
    if (node.type === 'WithStatement') continue;
    if (node.type === 'FunctionDeclaration' || node.type === 'ClassDeclaration') bind(scope,node.id);
    if (['FunctionDeclaration','FunctionExpression','ArrowFunctionExpression'].includes(node.type)) {
        scope = fn = {parent:scope, bindings:new Set()}; bind(scope,node.id);
        for (const param of node.params) bind(scope,param);
    } else if (['BlockStatement','ForOfStatement','ForInStatement','ForStatement','SwitchStatement',
                'CatchClause','ClassExpression','ClassDeclaration','StaticBlock'].includes(node.type)) {
        scope = {parent:scope, bindings:new Set()};
        if (node.type === 'CatchClause') bind(scope,node.param);
        if (node.type.startsWith('Class')) bind(scope,node.id);
        if (node.type === 'StaticBlock') fn = scope;
    }
    if (node.type === 'VariableDeclaration') for (const d of node.declarations) bind(node.kind === 'var' ? fn : scope,d.id);
    if (node.type === 'ImportDeclaration') for (const spec of node.specifiers) bind(scope,spec.local);
    if (++count > 3000000) throw Error('AST node limit');
    const call = node.type === 'CallExpression' || node.type === 'NewExpression';
    const part = parent && ((parent.type === 'MemberExpression' && parent.object === node) || parent.callee === node);
    const name = call ? pathOf(node.callee) : node.type === 'MemberExpression' && !part ? pathOf(node) : '';
    if (name && (network.has(name) || [...hosts].some(h => name.startsWith(h + '.')))) {
        const service = call && network.has(name);
        const kind = service ? 'external-service-call' : call ? 'platform-call' :
            parent && parent.type === 'AssignmentExpression' && parent.left === node ? 'platform-write' : 'platform-reference';
        rows.push({scope, symbol:name, kind, start:node.start, end:node.end,
            ...(service ? {literalTarget:literalUrl(node.arguments[0])} : {})});
        if (rows.length > 50000) throw Error('Call site limit');
    }
    for (const value of Object.values(node)) {
        if (Array.isArray(value)) { for (const child of value) if (child && child.type) stack.push([child,node,scope,fn]); }
        else if (value && value.type) stack.push([value,node,scope,fn]);
    }
}
const sites = rows.filter(r => !shadowed(r.scope,r.symbol.split('.')[0]));
const positions = [...new Set(sites.flatMap(r => [r.start,r.end]))].sort((a,b) => a-b);
const bytes = new Map(); let last = 0, offset = 0;
for (const i of positions) {
    offset += Buffer.byteLength(source.slice(last,i)); bytes.set(i,offset); last = i;
}
for (const r of sites) {
    delete r.scope;
    r.start = bytes.get(r.start); r.end = bytes.get(r.end);
    r.sha256 = crypto.createHash('sha256').update(raw.subarray(r.start,r.end)).digest('hex');
}
process.stdout.write(JSON.stringify(sites.sort((a,b) => a.start-b.start || b.end-a.end)));
