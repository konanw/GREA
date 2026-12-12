// Inspect an Emscripten-style loader as syntax. Never evaluate the loader.
'use strict';
const fs = require('node:fs');
const acorn = require('./sources/acorn.cjs');

const source = fs.readFileSync(0, 'utf8');
const memoryExport = process.argv[2];
const root = acorn.parse(source, {ecmaVersion: 'latest', sourceType: 'script', allowHashBang: true});
const facts = [];
const writeSites = new Map();
const widths = new Map([
    ['Int8Array',1], ['Uint8Array',1], ['Uint8ClampedArray',1], ['Int16Array',2], ['Uint16Array',2],
    ['Int32Array',4], ['Uint32Array',4], ['Float32Array',4], ['Float64Array',8],
    ['BigInt64Array',8], ['BigUint64Array',8],
]);
const mutators = new Set(['set','fill','copyWithin','reverse','sort']);

function* nodes(root) {
    const pending = [root];
    while (pending.length) {
        const node = pending.pop();
        yield node;
        for (const value of Object.values(node)) {
            if (Array.isArray(value)) {
                for (const child of value) {
                    if (child?.type) pending.push(child);
                }
            } else if (value?.type) {
                pending.push(value);
            }
        }
    }
}

function id(node, name) {
    return node?.type === 'Identifier' && (name === undefined || node.name === name);
}

function member(node, key) {
    return node?.type === 'MemberExpression' && !node.computed && id(node.property, key);
}

function property(node) {
    if (node.type !== 'Property' || node.computed || node.kind !== 'init') return undefined;
    return id(node.key) ? node.key.name : typeof node.key.value === 'string' ? node.key.value : undefined;
}

function variables(scope) {
    return scope.body.filter(s => s.type === 'VariableDeclaration').flatMap(s => s.declarations);
}

function findCopy(fn) {
    if (fn.async || fn.generator || fn.params.length !== 3 || !fn.params.every(p => id(p))) return;
    const [dest, src, len] = fn.params.map(p => p.name);
    const [statement] = fn.body.body;
    if (fn.body.body.length !== 1 || statement.type !== 'ExpressionStatement') return;
    const call = statement.expression;
    if (call.type !== 'CallExpression' || call.optional || !member(call.callee,'copyWithin') ||
        !id(call.callee.object) || call.callee.optional || call.arguments.length !== 3) return;
    const [d,s,end] = call.arguments;
    if (!id(d,dest) || !id(s,src) || end.type !== 'BinaryExpression' ||
        end.operator !== '+' || !id(end.left,src) || !id(end.right,len)) return;
    if (new Set([dest,src,len,call.callee.object.name]).size !== 4) return;
    return call.callee.object.name;
}

function viewInitializer(fns, scopeNodes, heap) {
    const writes = scopeNodes.filter(n => n.type === 'AssignmentExpression' && id(n.left,heap));
    if (writes.length !== 1 || writes[0].operator !== '=') return;
    const expression = writes[0].right;
    if (expression.type !== 'NewExpression' || !id(expression.callee,'Uint8Array') || expression.arguments.length !== 1) return;
    const candidates = fns.filter(f => f.params.length === 1 && id(f.params[0]) &&
        id(expression.arguments[0],f.params[0].name) && f.start < writes[0].start && writes[0].end < f.end);
    if (candidates.length !== 1) return;
    const name = candidates[0].id.name;
    const install = scopeNodes.filter(n => {
        if (n.type !== 'CallExpression' || !id(n.callee,name) || n.arguments.length !== 1 ||
            !member(n.arguments[0],'buffer')) return false;
        let memory = n.arguments[0].object;
        if (memory.type === 'AssignmentExpression' && memory.operator === '=') memory = memory.right;
        return member(memory,memoryExport);
    });
    if (install.length === 1) return {write:writes[0], install:install[0], initializer:candidates[0]};
}

function sourceSpan(node) {
    return {offset:Buffer.byteLength(source.slice(0,node.start)), bytes:Buffer.byteLength(source.slice(node.start,node.end))};
}

function access(node) {
    if (id(node)) return node.name;
    if (node?.type !== 'MemberExpression' || node.optional) return;
    const owner = access(node.object);
    const key = node.computed ? node.property.value : node.property.name;
    if (owner && typeof key === 'string') return owner + '.' + key;
}

function unsignedLiteral(node) {
    const value = node?.type === 'Literal' ? node.value : undefined;
    return Number.isSafeInteger(value) && value >= 0 && value < 2**32 ? value : null;
}

function aliases(initializer, scopeNodes) {
    const result = new Map();
    for (const node of nodes(initializer.body)) {
        if (node.type !== 'AssignmentExpression' || node.operator !== '=') continue;
        let value = node.right;
        while (value.type === 'AssignmentExpression' && value.operator === '=') value = value.right;
        if (value.type !== 'NewExpression' || !id(value.callee) || value.arguments.length !== 1 ||
            !id(value.arguments[0],initializer.params[0].name)) continue;
        const key = access(node.left);
        const width = widths.get(value.callee.name);
        if (!key || !width) continue;
        const writes = scopeNodes.filter(n => n.type === 'AssignmentExpression' && access(n.left) === key);
        if (writes.length === 1) result.set(key,width);
    }
    return result;
}

function directWrites(scopeNodes, views) {
    for (const node of scopeNodes) {
        const target = node.type === 'AssignmentExpression' ? node.left :
            node.type === 'UpdateExpression' ? node.argument : node.type === 'CallExpression' ? node.callee : null;
        if (target?.type !== 'MemberExpression') continue;
        const view = access(target.object);
        const width = views.get(view);
        if (!width) continue;
        let operation, destination, length;
        if (node.type === 'CallExpression') {
            operation = target.computed ? target.property.value : target.property.name;
            if (!mutators.has(operation)) continue;
            destination = ['reverse','sort'].includes(operation) ? 0 : null;
            length = null;
            if (operation === 'set' && !node.arguments.some(a => a.type === 'SpreadElement')) {
                destination = node.arguments.length < 2 ? 0 : unsignedLiteral(node.arguments[1]);
                const values = node.arguments[0];
                if (values?.type === 'ArrayExpression' && !values.elements.some(e => e?.type === 'SpreadElement')) {
                    length = values.elements.length;
                }
            }
        } else {
            if (!target.computed) continue;
            operation = 'indexed-write';
            destination = unsignedLiteral(target.property);
            length = 1;
        }
        writeSites.set(node.start,{view, operation, destination:destination === null ? null : destination*width,
            length:length === null ? null : length*width, source:sourceSpan(node)});
    }
}

for (const scope of nodes(root)) {
    if (scope.type !== 'Program' && scope.type !== 'BlockStatement') continue;
    const fns = scope.body.filter(n => n.type === 'FunctionDeclaration' && id(n.id));
    const copies = fns.map(fn => [fn,findCopy(fn)]).filter(([,heap]) => heap);
    if (!copies.length) continue;
    const scopeNodes = [...nodes(scope)];
    for (const [copy,heap] of copies) {
        const view = viewInitializer(fns,scopeNodes,heap);
        if (!view) continue;
        directWrites(scopeNodes,aliases(view.initializer,scopeNodes));
        for (const lib of variables(scope)) {
            if (!id(lib.id) || lib.init?.type !== 'ObjectExpression') continue;
            const props = lib.init.properties;
            if (props.some(p => !property(p)) || new Set(props.map(property)).size !== props.length) continue;
            const bind = props.filter(p => id(p.value,copy.id.name));
            if (bind.length !== 1) continue;
            for (const loader of fns) {
                for (const declaration of variables(loader.body)) {
                    if (!id(declaration.id) || declaration.init?.type !== 'ObjectExpression') continue;
                    const properties = declaration.init.properties;
                    if (properties.some(p => !property(p)) || new Set(properties.map(property)).size !== properties.length) continue;
                    const ns = properties.filter(p => id(p.value,lib.id.name));
                    if (ns.length !== 1) continue;
                    const wire = [...nodes(loader.body)].find(n => n.type === 'CallExpression' && (
                        member(n.callee,'instantiate') && id(n.callee.object,'WebAssembly') && id(n.arguments[1],declaration.id.name)
                        || member(n.callee,'instantiateWasm') && id(n.arguments[0],declaration.id.name)));
                    if (!wire) continue;
                    facts.push({module:property(ns[0]),name:property(bind[0]),
                        operation:'uint8-copy-within',copy:sourceSpan(copy),view:sourceSpan(view.write),
                        memoryExport:sourceSpan(view.install),binding:sourceSpan(bind[0]),instantiation:sourceSpan(wire)});
                }
            }
        }
    }
}
if (writeSites.size > 4096) throw new Error('Too many direct view write sites');
process.stdout.write(JSON.stringify({bindings:facts,writeSites:[...writeSites.entries()].sort(([a],[b]) => a-b).map(([,site]) => site)}));
