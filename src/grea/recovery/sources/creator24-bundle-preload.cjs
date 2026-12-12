// Some published adapters load MAIN in their first group. Project the group only
// when the same array is subsequently passed to assetManager.loadBundle.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const ast = acorn.parse(fs.readFileSync(0, 'utf8'), {ecmaVersion: 'latest', allowReturnOutsideFunction: true});
const builtins = {INTERNAL: 'internal', MAIN: 'main', RESOURCES: 'resources', START_SCENE: 'start-scene'};
function member(node) {
    if (node?.type === 'Identifier') return node.name;
    if (node?.type === 'MemberExpression' && !node.computed) return member(node.object) + '.' + node.property.name;
    return '';
}
function children(node) {
    return Object.values(node).flatMap(value => Array.isArray(value) ? value : [value])
        .filter(value => value && typeof value.type === 'string');
}
function usesGroup(node, name) {
    if (node.type === 'CallExpression' && member(node.callee) === 'cc.assetManager.loadBundle') {
        const argument = node.arguments[0];
        return argument?.type === 'MemberExpression' && argument.computed && argument.object.name === name;
    }
    return children(node).some(child => usesGroup(child, name));
}
const plans = [];
function group(statements) {
    const namespaces = new Set(['cc.AssetManager.BuiltinBundleName']);
    const values = new Map(), groups = new Map();
    function bundle(node) {
        if (node?.type === 'MemberExpression' && namespaces.has(member(node.object))) return builtins[node.property.name];
        return values.get(member(node));
    }
    for (const statement of statements) {
        for (const {id, init} of statement.declarations || []) {
            if (namespaces.has(member(init))) namespaces.add(id.name);
            else if (bundle(init)) values.set(id.name, bundle(init));
            else if (init?.type === 'ArrayExpression') {
                const names = init.elements.map(bundle);
                if (names.includes('main') && names.includes('internal') && names.every(Boolean)) {
                    groups.set(id.name, names.map(name => ({name})));
                }
            }
        }
        const guard = statement.expression;
        if (guard?.type === 'LogicalExpression' && guard.operator === '&&' && guard.right.type === 'CallExpression') {
            const call = guard.right, flag = guard.left.property?.name, name = bundle(call.arguments[0]);
            const plan = groups.get(call.callee.object?.name);
            if (plan && call.callee.property?.name === 'push') {
                if (name && ['hasResourcesBundle', 'hasStartSceneBundle'].includes(flag)) plan.push({name, flag});
                else groups.delete(call.callee.object.name);
            }
        }
    }
    for (const [name, plan] of groups) {
        if (statements.some(statement => statement.type === 'ForStatement' && usesGroup(statement, name))) plans.push(plan);
    }
}
function visit(node) {
    if (node.type === 'BlockStatement' || node.type === 'Program') group(node.body);
    children(node).forEach(visit);
}
visit(ast);
process.stdout.write(JSON.stringify(plans));
