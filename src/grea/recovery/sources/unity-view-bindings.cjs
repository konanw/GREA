// Read a registration's decorator metadata as syntax. Never load the source program.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));

function path(node) {
    if (node?.type === 'ThisExpression') return 'this';
    if (node?.type === 'Identifier') return node.name;
    if (node?.type === 'MemberExpression' && !node.computed) {
        const base = path(node.object);
        if (base) return base + '.' + node.property.name;
    }
    return null;
}

function visit(node, fn) {
    if (!node || typeof node !== 'object' || !node.type) return;
    if (fn(node) === false) return;
    for (const value of Object.values(node)) {
        if (Array.isArray(value)) value.forEach(child => visit(child, fn));
        else visit(value, fn);
    }
}

function propertyType(node) {
    if (node?.type === 'ObjectExpression') {
        const types = node.properties.filter(p => !p.computed && p.key?.name === 'type');
        if (types.length !== 1) return null;
        node = types[0].value;
    }
    if (node?.type === 'ArrayExpression' && node.elements.length === 1) {
        const element = path(node.elements[0]);
        return element && element + '[]';
    }
    return path(node);
}

function analyze(region) {
    const ast = acorn.parse(region.source, {ecmaVersion: 'latest', allowReturnOutsideFunction: true});
    const aliases = new Map();
    const writes = new Map();
    // Only module-scope aliases count. A factory-local alias can shadow them.
    visit(ast, node => {
        if (['FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'].includes(node.type)) return false;
        let key, value;
        if (node.type === 'VariableDeclarator') { key = path(node.id); value = node.init; }
        if (node.type === 'AssignmentExpression') { key = path(node.left); value = node.right; }
        if (key && value) {
            writes.set(key, (writes.get(key) || 0) + 1);
            const name = path(value);
            if (name) {
                const [first, ...rest] = name.split('.');
                aliases.set(key, [aliases.get(first) || first, ...rest].join('.'));
            }
        }
    });
    const factories = [];
    visit(ast, node => {
        if (node.type !== 'CallExpression' || node.callee.type !== 'FunctionExpression') return;
        const body = node.callee.body;
        const shadow = new Set(node.callee.params.map(path));
        const calls = [], methods = [];
        visit(body, n => {
            if (n.type === 'FunctionDeclaration') {shadow.add(path(n.id)); return false;}
            if (n.type === 'FunctionExpression' || n.type === 'ArrowFunctionExpression') return false;
            if (n.type === 'VariableDeclarator') shadow.add(path(n.id));
            if (n.type === 'CallExpression' && n.arguments[0]?.type === 'ArrayExpression') calls.push(n);
            if (n.type === 'AssignmentExpression' && n.operator === '=' && n.right.type === 'FunctionExpression') methods.push(n);
        });
        function alias(n) {
            const id = path(n);
            return !shadow.has(id) && writes.get(id) === 1 ? aliases.get(id) : null;
        }
        const owners = new Set(calls.filter(call => call.arguments.length === 2 &&
            call.arguments[0].elements.some(e => alias(e) === 'cc._decorator.ccclass'))
            .map(call => path(call.arguments[1])).filter(Boolean));
        if (owners.size !== 1) return;
        const owner = [...owners][0], fields = [], behaviors = [];
        for (const call of calls) {
            const [items, target, key] = call.arguments;
            if (path(target) !== owner + '.prototype' || typeof key?.value !== 'string') continue;
            const props = items.elements.filter(e => e?.type === 'CallExpression' && alias(e.callee) === 'cc._decorator.property');
            if (props.length === 1 && props[0].arguments.length === 1) {
                fields.push({name:key.value, type:propertyType(props[0].arguments[0])});
            }
        }
        for (const method of methods) {
            if (method.left.computed || path(method.left.object) !== owner + '.prototype') continue;
            const fn = method.right;
            if (fn.async || fn.generator || fn.params.length || fn.body.body.length !== 1) continue;
            const stmt = fn.body.body[0], op = stmt.expression;
            if (stmt.type === 'ExpressionStatement' && op?.type === 'AssignmentExpression' && op.operator === '=') {
                let value = op.right.value;
                if (op.right.type === 'UnaryExpression' && op.right.operator === '!' && op.right.argument.type === 'Literal') value = !op.right.argument.value;
                if (typeof value === 'boolean') behaviors.push({name:method.left.property.name, write:path(op.left), value});
            } else if (stmt.type === 'ReturnStatement') {
                const read = path(stmt.argument);
                if (read) behaviors.push({name:method.left.property.name, read});
            }
        }
        factories.push({fields,behaviors});
    });
    return factories.length === 1 ? factories[0] : {fields:[],behaviors:[]};
}

const output = input.map(region => {
    try { return {id:region.id, ...analyze(region)}; }
    catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
        return {id:region.id, fields:[], behaviors:[], parseError:error.message};
    }
});
process.stdout.write(JSON.stringify(output));
