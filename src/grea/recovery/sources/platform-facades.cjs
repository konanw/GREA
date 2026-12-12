// Platform SDK facades and direct platform calls of a source program. Never loads or executes it.
// argv[2]: source path. stdout: one JSON object per line:
//   {"facade": "<binding>"|null, "start": <byte>, "end": <byte>, "sdk": "<global>", "guard": "<function>"|null,
//    "modules": [{"name": "<module>", "start": <byte>, "methods": [{"name", "start", "end", "guarded", "sdk": [<members>]}]}]}
//   {"direct": "<global>", "member": "<name>", "at": <byte>}
// A facade groups platform operations in modules (`user`, `ad`, `share`, ...): an object literal of module objects, or
// a constructor assigning them (`this.user = {...}`). Its methods reach one global the program never declares (the
// SDK). A guarded method starts by calling one function with its own name, as `log("user.login", ...)`.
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
// Globals every program uses; none of them is a platform SDK.
const COMMON = new Set(['window', 'document', 'console', 'Math', 'JSON', 'Promise', 'Object', 'Array', 'String', 'Number',
    'Boolean', 'Date', 'RegExp', 'Error', 'Symbol', 'Map', 'Set', 'WeakMap', 'Reflect', 'localStorage', 'sessionStorage',
    'navigator', 'location', 'globalThis', 'self', 'global', 'cc', 'sp', 'dragonBones', 'CC_DEV', 'CC_EDITOR', 'module',
    'exports', 'require', 'performance', 'Intl', 'URL', 'history', 'screen', 'arguments', 'undefined']);
const PLATFORMS = new Set(['wx', 'tt', 'qq', 'qg', 'swan', 'ks', 'jsb']);
const MIN_MODULES = 5, MIN_SDK_MODULES = 3;

const keyName = p => !p.computed && p.key && (p.key.type === 'Identifier' ? p.key.name : p.key.type === 'Literal' && typeof p.key.value === 'string' ? p.key.value : null);
const isFunction = n => n && (n.type === 'FunctionExpression' || n.type === 'ArrowFunctionExpression');

function walk(node, visit, skipFunctions) {
    const stack = [node];
    while (stack.length) {
        const n = stack.pop();
        if (!n || typeof n.type !== 'string') continue;
        if (n !== node && skipFunctions && FUNCTIONS.has(n.type)) continue;
        visit(n);
        for (const key in n) {
            if (key === 'type' || key === 'start' || key === 'end') continue;
            const value = n[key];
            if (Array.isArray(value)) value.forEach(v => stack.push(v)); else if (value && typeof value.type === 'string') stack.push(value);
        }
    }
}

// Undeclared globals a function reads members of, with the members: {name: Set(members)}.
function globalsOf(fn) {
    const out = new Map();
    walk(fn, n => {
        if (n.type !== 'MemberExpression' || n.object.type !== 'Identifier' || COMMON.has(n.object.name) || bindings.resolve(n.object)) return;
        if (!out.has(n.object.name)) out.set(n.object.name, new Set());
        if (!n.computed && n.property.type === 'Identifier') out.get(n.object.name).add(n.property.name);
    });
    return out;
}

// The function a guarded method calls first with its own "module.method" name.
function guardOf(fn, name) {
    if (fn.body.type !== 'BlockStatement' || !fn.body.body.length) return null;
    const first = fn.body.body[0];
    let expression = first.type === 'ExpressionStatement' ? first.expression : first.type === 'ReturnStatement' ? first.argument :
        first.type === 'IfStatement' ? first.test : null;
    if (expression && expression.type === 'SequenceExpression') expression = expression.expressions[0];
    if (!expression || expression.type !== 'CallExpression' || expression.callee.type !== 'Identifier') return null;
    const arg = expression.arguments[0];
    return arg && arg.type === 'Literal' && arg.value === name ? expression.callee.name : null;
}

// A module's methods: its function members, and one level of grouped ones (`ad.video.show` as "video.show").
function moduleOf(name, object) {
    const methods = [];
    for (const p of object.properties) {
        const method = keyName(p);
        if (!method || !p.value) continue;
        if (isFunction(p.value)) methods.push({name: method, node: p.value});
        else if (p.value.type === 'ObjectExpression')
            for (const q of p.value.properties) {
                const inner = keyName(q);
                if (inner && isFunction(q.value)) methods.push({name: method + '.' + inner, node: q.value});
            }
    }
    return methods.length >= 2 ? {name, node: object, methods} : null;
}

// Methods on the prototype of a constructor container (`C.prototype.pay = function`), as the facade's own module "".
function prototypeModule(fn) {
    if (fn.type !== 'FunctionDeclaration' || !fn.id) return null;
    const block = bindings.parent.get(fn);
    if (!block || !Array.isArray(block.body)) return null;
    const methods = [];
    walk(block, n => {
        if (n.type !== 'AssignmentExpression' || n.operator !== '=' || !isFunction(n.right) || n.left.type !== 'MemberExpression' ||
            n.left.computed) return;
        const owner = n.left.object;
        if (owner.type === 'MemberExpression' && !owner.computed && owner.property.name === 'prototype' && owner.object.type === 'Identifier' &&
            owner.object.name === fn.id.name && bindings.resolve(owner.object) === bindings.resolve(fn.id))
            methods.push({name: n.left.property.name, node: n.right});
    }, true);
    return methods.length ? {name: '', node: fn, methods} : null;
}

// Module objects a container holds: properties of an object literal, or `this.k = {...}` in a function body.
function modulesOf(node) {
    const modules = [];
    if (node.type === 'ObjectExpression') {
        for (const p of node.properties) {
            const name = keyName(p);
            const module = name && p.value && p.value.type === 'ObjectExpression' && moduleOf(name, p.value);
            if (module) modules.push(module);
        }
    } else if (FUNCTIONS.has(node.type) && node.body.type === 'BlockStatement') {
        walk(node.body, n => {
            if (n.type !== 'AssignmentExpression' || n.operator !== '=' || n.left.type !== 'MemberExpression' || n.left.computed ||
                n.left.object.type !== 'ThisExpression' || n.right.type !== 'ObjectExpression') return;
            const module = moduleOf(n.left.property.name, n.right);
            if (module) modules.push(module);
        }, true);
    }
    return modules;
}

// The name the facade is bound to: the nearest `name = ...` or `var name = ...` through wrappers.
const WRAPPERS = new Set(['CallExpression', 'NewExpression', 'FunctionExpression', 'FunctionDeclaration', 'BlockStatement',
    'ReturnStatement', 'SequenceExpression', 'ParenthesizedExpression', 'ExpressionStatement']);
function bindingOf(node) {
    let current = node;
    for (let hops = 0; hops < 8; hops++) {
        const up = bindings.parent.get(current);
        if (!up) return null;
        if (up.type === 'AssignmentExpression' && up.right === current && up.left.type === 'Identifier') return up.left.name;
        if (up.type === 'VariableDeclarator' && up.init === current && up.id.type === 'Identifier') return up.id.name;
        if (!WRAPPERS.has(up.type)) return null;
        current = up;
    }
    return null;
}

const facades = [];
walk(ast, node => {
    if (node.type === 'MemberExpression' && node.object.type === 'Identifier' && PLATFORMS.has(node.object.name) &&
        !node.computed && node.property.type === 'Identifier' && !bindings.resolve(node.object))
        process.stdout.write(JSON.stringify({direct: node.object.name, member: node.property.name, at: byteAt[node.start]}) + '\n');
    if (node.type !== 'ObjectExpression' && !FUNCTIONS.has(node.type)) return;
    const modules = modulesOf(node);
    if (modules.length < MIN_MODULES) return;
    const own = prototypeModule(node);
    if (own) modules.push(own);
    // The SDK: the undeclared global the most modules reach.
    const reach = new Map(), found = [];
    for (const module of modules) {
        const seen = new Set();
        for (const method of module.methods) {
            method.globals = globalsOf(method.node);
            for (const name of method.globals.keys()) seen.add(name);
        }
        for (const name of seen) reach.set(name, (reach.get(name) || 0) + 1);
    }
    const ranked = [...reach.entries()].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
    if (!ranked.length || ranked[0][1] < MIN_SDK_MODULES) return;
    const sdk = ranked[0][0];
    const guards = new Map();
    const rows = modules.map(module => ({name: module.name, start: byteAt[module.node.start], methods: module.methods.map(method => {
        const guard = guardOf(method.node, module.name ? module.name + '.' + method.name : method.name);
        if (guard) guards.set(guard, (guards.get(guard) || 0) + 1);
        return {name: method.name, start: byteAt[method.node.start], end: byteAt[method.node.end], guarded: !!guard,
                sdk: [...(method.globals.get(sdk) || [])].sort()};
    })}));
    const guard = [...guards.entries()].sort((a, b) => b[1] - a[1])[0];
    facades.push({facade: bindingOf(node), start: byteAt[node.start], end: byteAt[node.end], sdk, guard: guard ? guard[0] : null, modules: rows});
});
// A container inside another one (a module object holding objects of its own) is reported with the outer one only.
for (const facade of facades)
    if (!facades.some(other => other !== facade && other.start <= facade.start && facade.end <= other.end && other.modules.length >= facade.modules.length))
        process.stdout.write(JSON.stringify(facade) + '\n');
