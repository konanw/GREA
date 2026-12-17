// Read Creator 3.x compiled modules (System.register bodies) as syntax. Never load or execute the program.
// stdin: {"modules": [path, ...]}. stdout: one JSON module per line with its imports, exports and classes.
// A class is the Babel class IIFE `function(base){function C(){...} inheritsLoose(C, base); ... return C}(Base)`
// (or the base-less `function(){function C(){...} ... return C}()`): its constructor fields, decorated fields,
// prototype methods, accessors (createClass) and statics are listed with their ESTree bodies.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');

const FUNCTIONS = new Set(['FunctionExpression', 'FunctionDeclaration', 'ArrowFunctionExpression']);

function walk(node, fn, parent) {
    if (!node || typeof node.type !== 'string') return;
    if (fn(node, parent) === false) return;
    for (const key in node) {
        if (key === 'type' || key === 'start' || key === 'end') continue;
        const value = node[key];
        if (Array.isArray(value)) { for (const child of value) if (child && typeof child.type === 'string') walk(child, fn, node); }
        else if (value && typeof value.type === 'string') walk(value, fn, node);
    }
}

function strip(node) {
    // ESTree without positions except start/end, so reports can cite source offsets.
    if (Array.isArray(node)) return node.map(strip);
    if (!node || typeof node !== 'object') return node;
    const out = {};
    for (const key in node) {
        if (key === 'loc' || key === 'range' || key === 'raw' && node.type === 'Literal' && typeof node.value !== 'string') continue;
        out[key] = strip(node[key]);
    }
    return out;
}

function member(node) {
    if (node?.type === 'Identifier') return node.name;
    if (node?.type === 'ThisExpression') return 'this';
    if (node?.type === 'MemberExpression' && !node.computed) {
        const base = member(node.object);
        return base ? base + '.' + node.property.name : null;
    }
    return null;
}

function literal(node) {
    return node?.type === 'Literal' ? node.value : undefined;
}

function scan(file) {
    const text = fs.readFileSync(file, 'utf8');
    const ast = acorn.parse('(' + text + ')', {ecmaVersion: 'latest', allowReturnOutsideFunction: true});
    const offset = 1;
    const result = {file, uuid: null, moduleName: null, imports: {}, exports: [], classes: [], functions: [], gaps: []};
    const root = ast.body[0]?.expression;
    if (!root || !FUNCTIONS.has(root.type)) { result.gaps.push('not a module function'); return result; }
    const exportParam = root.params[0]?.name;
    // setters: [function(t){a=t.X, b=t.Y}, ...] -> local -> {setter, name}
    walk(root, (node) => {
        if (node.type === 'Property' && !node.computed && (node.key.name === 'setters' || node.key.value === 'setters') &&
            node.value.type === 'ArrayExpression') {
            node.value.elements.forEach((setter, index) => {
                if (!setter || !FUNCTIONS.has(setter.type)) return;
                const param = setter.params[0]?.name;
                walk(setter.body, (n) => {
                    if (n.type === 'AssignmentExpression' && n.left.type === 'Identifier' &&
                        n.right.type === 'MemberExpression' && !n.right.computed && n.right.object.name === param) {
                        result.imports[n.left.name] = {setter: index, name: n.right.property.name};
                    }
                });
            });
            return false;
        }
    });
    // _RF.push({}, uuid, name) identifies the source class/script.
    walk(root, (node) => {
        if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression' && !node.callee.computed &&
            node.callee.property.name === 'push' && member(node.callee.object)?.endsWith('_RF') && node.arguments.length >= 3) {
            result.uuid = literal(node.arguments[1]) ?? null;
            result.moduleName = literal(node.arguments[2]) ?? null;
        }
    });
    const helper = (name) => Object.keys(result.imports).find((local) => result.imports[local].name === name);
    const inherits = helper('inheritsLoose');
    const defineProperty = helper('defineProperty');
    const initializerDefine = helper('initializerDefineProperty');
    const decorated = helper('applyDecoratedDescriptor');
    const createClass = helper('createClass');
    // Decorator variables: x = property({type: T, ...}) / x = property(T).
    const decorators = {};
    walk(root, (node) => {
        if (node.type === 'AssignmentExpression' && node.left.type === 'Identifier' && node.right.type === 'CallExpression') {
            const arg = node.right.arguments[0];
            const callee = node.right.callee;
            if (arg?.type === 'ObjectExpression') {
                const options = {};
                for (const p of arg.properties) {
                    if (p.type !== 'Property' || p.computed) continue;
                    const key = p.key.name ?? p.key.value;
                    options[key] = p.value.type === 'Identifier' ? {identifier: p.value.name} :
                        p.value.type === 'Literal' ? {literal: p.value.value} :
                        p.value.type === 'ArrayExpression' ? {array: p.value.elements.map((e) => e?.type === 'Identifier' ? e.name : member(e))} :
                        p.value.type === 'CallExpression' ? {call: member(p.value.callee), args: p.value.arguments.map(member)} :
                        {expression: member(p.value)};
                }
                decorators[node.left.name] = {callee: member(callee), options};
            } else if (arg && (arg.type === 'Identifier' || arg.type === 'MemberExpression')) {
                decorators[node.left.name] = {callee: member(callee), options: {type: {identifier: member(arg)}}};
            } else if (arg?.type === 'Literal' && typeof arg.value === 'string') {
                decorators[node.left.name] = {callee: member(callee), options: {name: {literal: arg.value}}};
            }
        }
    });
    // applyDecoratedDescriptor(C.prototype, "name", [decorators], {initializer}) -> decorated field.
    const decoratedFields = [];
    walk(root, (node) => {
        if (node.type === 'CallExpression' && node.callee.type === 'Identifier' && node.callee.name === decorated) {
            const [, key, list, descriptor] = node.arguments;
            const names = list?.type === 'ArrayExpression' ? list.elements.map((e) => e?.name) : [];
            let initializer = null, accessor = false;
            if (descriptor?.type === 'ObjectExpression') {
                const init = descriptor.properties.find((p) => p.key?.name === 'initializer');
                if (init && FUNCTIONS.has(init.value.type)) {
                    const body = init.value.body;
                    initializer = body.type === 'BlockStatement' ?
                        (body.body.length === 1 && body.body[0].type === 'ReturnStatement' ? strip(body.body[0].argument) : strip(body)) :
                        strip(body);
                }
            } else accessor = true;
            decoratedFields.push({name: literal(key), decorators: names.map((n) => decorators[n] || {unknown: n}),
                                  initializer, accessor, start: node.start - offset});
        }
    });
    // ccclass names: x = ccclass("Name").
    const ccclassNames = Object.values(decorators).filter((d) => d.callee && d.options.name).map((d) => d.options.name.literal);
    walk(root, (node) => {
        // Exports: t("Name", value).
        if (node.type === 'CallExpression' && node.callee.type === 'Identifier' && node.callee.name === exportParam &&
            node.arguments.length === 2 && typeof literal(node.arguments[0]) === 'string') {
            const value = node.arguments[1];
            result.exports.push({name: literal(node.arguments[0]), kind: FUNCTIONS.has(value.type) ? 'function' :
                value.type === 'Literal' ? 'literal' : value.type === 'ObjectExpression' ? 'object' : 'value',
                start: value.start - offset, end: value.end - offset});
            if (FUNCTIONS.has(value.type)) {
                result.functions.push({name: literal(node.arguments[0]), params: value.params.map(strip), body: strip(value.body),
                                       start: value.start - offset});
            }
        }
        if (node.type === 'CallExpression' && FUNCTIONS.has(node.callee.type) && node.callee.body.type === 'BlockStatement') {
            const fn = node.callee;
            const ctor = fn.body.body.find((s) => s.type === 'FunctionDeclaration');
            if (!ctor) return;
            const baseParam = fn.params[0]?.name ?? null;
            const inheritsCall = baseParam && fn.body.body.some((s) => {
                let found = false;
                walk(s, (n) => {
                    if (n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === inherits &&
                        n.arguments[0]?.name === ctor.id.name) found = true;
                });
                return found;
            });
            const last = fn.body.body[fn.body.body.length - 1];
            const returnsCtor = last?.type === 'ReturnStatement' && (() => {
                const arg = last.argument;
                const tail = arg?.type === 'SequenceExpression' ? arg.expressions[arg.expressions.length - 1] : arg;
                return tail?.type === 'Identifier' && tail.name === ctor.id.name;
            })();
            if (!returnsCtor || (baseParam && !inheritsCall) || node.arguments.length > 1) return;
            result.classes.push(classShape(fn, ctor, node.arguments[0], {defineProperty, initializerDefine, createClass, offset},
                                           decoratedFields));
            return false;
        }
    });
    // ccclass("Name") calls, through any local alias of `_decorator.ccclass`.
    const ccclassLocals = new Set();
    walk(root, (node) => {
        const init = node.type === 'VariableDeclarator' ? node.init : node.type === 'AssignmentExpression' ? node.right : null;
        const id = node.type === 'VariableDeclarator' ? node.id : node.type === 'AssignmentExpression' ? node.left : null;
        if (id?.type === 'Identifier' && member(init)?.endsWith('.ccclass')) ccclassLocals.add(id.name);
    });
    walk(root, (node) => {
        if (node.type === 'CallExpression' && node.callee.type === 'Identifier' && ccclassLocals.has(node.callee.name) &&
            typeof literal(node.arguments[0]) === 'string') ccclassNames.push(literal(node.arguments[0]));
    });
    for (const cls of result.classes) {
        const owner = result.exports.find((e) => e.start <= cls.start && cls.end <= e.end);
        cls.exportName = owner ? owner.name : null;
        const names = [...new Set(ccclassNames)];
        cls.ccclass = names.length === 1 && result.classes.length === 1 ? names[0] :
            owner && names.includes(owner.name) ? owner.name : null;
        cls.aliases = [];
    }
    // Aliases of a class value (`a = b = function(t){...}(Base)`) carry statics written by defineProperty(a, "K", v).
    const byStart = new Map(result.classes.map((c) => [c.start, c]));
    walk(root, (node) => {
        if (node.type !== 'AssignmentExpression' || node.left.type !== 'Identifier') return;
        let right = node.right;
        while (right?.type === 'AssignmentExpression') right = right.right;
        const cls = right?.type === 'CallExpression' && FUNCTIONS.has(right.callee.type) ? byStart.get(right.callee.start - offset) : null;
        if (cls && !cls.aliases.includes(node.left.name)) cls.aliases.push(node.left.name);
    });
    walk(root, (node) => {
        if (node.type === 'CallExpression' && node.callee.type === 'Identifier' && node.callee.name === defineProperty &&
            node.arguments[0]?.type === 'Identifier' && typeof literal(node.arguments[1]) === 'string') {
            const cls = result.classes.find((c) => c.aliases.includes(node.arguments[0].name));
            if (cls) cls.statics.push({name: literal(node.arguments[1]), value: strip(node.arguments[2])});
        }
    });
    result.namespaces = namespaces(root, exportParam);
    return result;
}

// TypeScript enums and namespaces of literals: function(e){e.K="v", e[e.N=0]="N", e.Sub=Local}(X||(X=t("Name",{})))
// and exported object literals t("Name", {K: literal}). Returns exportName -> {member: {literal} | {nested}}.
function namespaces(root, exportParam) {
    // Minified locals repeat across scopes, so each namespace is keyed by the IIFE that fills it.
    const blocks = [], exported = {};
    const exportOf = (node) => node?.type === 'CallExpression' && node.callee.type === 'Identifier' &&
        node.callee.name === exportParam && typeof literal(node.arguments[0]) === 'string' ? literal(node.arguments[0]) : null;
    walk(root, (node) => {
        if (node.type === 'CallExpression' && FUNCTIONS.has(node.callee.type) && node.callee.params.length === 1 &&
            node.arguments.length === 1 && node.callee.body.type === 'BlockStatement') {
            const arg = node.arguments[0];
            if (arg.type !== 'LogicalExpression' || arg.operator !== '||' || arg.left.type !== 'Identifier') return;
            const assigned = arg.right.type === 'AssignmentExpression' ? arg.right.right : null;
            const name = exportOf(assigned);
            if (!(name || assigned?.type === 'ObjectExpression')) return;
            const block = {local: arg.left.name, start: node.start, end: node.end, members: {}, nested: {}};
            const param = node.callee.params[0].name;
            walk(node.callee.body, (n) => {
                // A nested function (a nested namespace IIFE included) fills its own block, whatever its parameter is called.
                if (FUNCTIONS.has(n.type)) return false;
                if (n.type !== 'AssignmentExpression' || n.left.type !== 'MemberExpression' || n.left.object.name !== param) return;
                if (!n.left.computed && n.right.type === 'Literal') block.members[n.left.property.name] = {literal: n.right.value};
                else if (!n.left.computed && n.right.type === 'Identifier') block.nested[n.left.property.name] = {local: n.right.name, at: n.start};
                else if (!n.left.computed && n.right.type === 'UnaryExpression' && n.right.operator === '-' && n.right.argument.type === 'Literal')
                    block.members[n.left.property.name] = {literal: -n.right.argument.value};
                else if (n.left.computed && n.left.property.type === 'AssignmentExpression' && n.left.property.left.type === 'MemberExpression' &&
                         n.left.property.right.type === 'Literal') block.members[n.left.property.left.property.name] = {literal: n.left.property.right.value};
            });
            blocks.push(block);
            if (name) exported[name] = block;
            return;
        }
        const name = exportOf(node);
        if (name && node.arguments[1]?.type === 'ObjectExpression') {
            const members = {};
            for (const p of node.arguments[1].properties) {
                if (p.type === 'Property' && !p.computed && p.value.type === 'Literal') members[p.key.name ?? p.key.value] = {literal: p.value.value};
            }
            if (Object.keys(members).length) exported[name] = {members, nested: {}, start: node.start, end: node.end};
        }
    });
    const resolve = (block, depth) => {
        const out = Object.assign({}, block.members);
        if (depth > 8) return out;
        for (const [key, ref] of Object.entries(block.nested)) {
            // The nearest namespace block inside this one, before the assignment, with that local.
            const inner = blocks.filter((b) => b !== block && b.local === ref.local && b.start > block.start && b.end < ref.at)
                .sort((a, b) => b.start - a.start)[0];
            if (inner) out[key] = {members: resolve(inner, depth + 1)};
        }
        return out;
    };
    const result = {};
    for (const [name, block] of Object.entries(exported)) {
        const members = resolve(block, 0);
        if (Object.keys(members).length) result[name] = members;
    }
    return result;
}

function classShape(fn, ctor, baseNode, helpers, decoratedFields) {
    const name = ctor.id.name;
    const shape = {local: name, base: baseNode ? member(baseNode) : null, fields: [], methods: [], statics: [],
                   inheritedWrites: [], start: fn.start - helpers.offset, end: fn.end - helpers.offset, gaps: []};
    // Constructor: defineProperty(assertThisInitialized(self), "f", v), initializerDefineProperty(..., "f", desc, ...),
    // self._f = v for inherited fields.
    let self = null;
    const ctorParams = ctor.params.map((p) => p.name);
    walk(ctor.body, (node) => {
        if (node.type === 'CallExpression' && node.callee.type === 'Identifier') {
            const [target, key, value] = node.arguments;
            if (node.callee.name === helpers.defineProperty && typeof literal(key) === 'string') {
                shape.fields.push({name: literal(key), kind: 'plain', initializer: value ? strip(value) : null});
                return false;
            }
            if (node.callee.name === helpers.initializerDefine && typeof literal(key) === 'string') {
                const field = decoratedFields.find((f) => f.name === literal(key));
                shape.fields.push({name: literal(key), kind: 'decorated', initializer: field ? field.initializer : null,
                                   decorators: field ? field.decorators : []});
                return false;
            }
        }
        if (node.type === 'AssignmentExpression' && node.left.type === 'MemberExpression' && !node.left.computed &&
            node.left.object.type === 'Identifier' && node.left.object.name !== name && !ctorParams.includes(node.left.object.name)) {
            self = self ?? node.left.object.name;
            if (node.left.object.name === self) shape.inheritedWrites.push({name: node.left.property.name, value: strip(node.right)});
        }
    });
    shape.constructorParams = ctor.params.map(strip);
    shape.constructorBody = strip(ctor.body);
    // Prototype alias: var p = C.prototype.
    const protos = new Set();
    for (const statement of fn.body.body) {
        if (statement.type !== 'VariableDeclaration') continue;
        for (const d of statement.declarations) {
            if (member(d.init) === name + '.prototype') protos.add(d.id.name);
        }
    }
    const method = (target, key, value, kind) => {
        shape.methods.push({name: key, kind, params: value.params.map(strip), body: strip(value.body),
                            start: value.start - helpers.offset, end: value.end - helpers.offset,
                            async: !!value.async, generator: !!value.generator});
    };
    walk(fn.body, (node) => {
        if (node === ctor) return false;
        if (node.type === 'AssignmentExpression' && node.left.type === 'MemberExpression' && !node.left.computed) {
            const owner = member(node.left.object);
            const key = node.left.property.name;
            if ((protos.has(owner) || owner === name + '.prototype') && FUNCTIONS.has(node.right.type)) {
                method(owner, key, node.right, 'method');
                return false;
            }
            if (owner === name && FUNCTIONS.has(node.right.type)) {
                method(owner, key, node.right, 'static');
                return false;
            }
            if (owner === name) {
                shape.statics.push({name: key, value: strip(node.right)});
                return false;
            }
        }
        if (node.type === 'CallExpression' && node.callee.type === 'Identifier' && node.callee.name === helpers.createClass &&
            node.arguments[0]?.name === name) {
            node.arguments.slice(1).forEach((list, index) => {
                if (list?.type !== 'ArrayExpression') return;
                for (const entry of list.elements) {
                    if (entry?.type !== 'ObjectExpression') continue;
                    const key = literal(entry.properties.find((p) => p.key?.name === 'key')?.value);
                    for (const p of entry.properties) {
                        const kind = p.key?.name;
                        if ((kind === 'get' || kind === 'set') && FUNCTIONS.has(p.value.type)) {
                            method(name, key, p.value, (index === 1 ? 'static-' : '') + kind);
                        }
                    }
                }
            });
            return false;
        }
    });
    return shape;
}

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
for (const file of request.modules) {
    let row;
    try { row = scan(file); }
    catch (error) { row = {file, error: String(error && error.message || error)}; }
    process.stdout.write(JSON.stringify(row) + '\n');
}
