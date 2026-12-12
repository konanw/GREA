// Independent syntax denominator. Never load or execute a source module.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const byteOffsets = require('./source-offsets.cjs');

const source = fs.readFileSync(0, 'utf8');
let tree;
try {
    tree = acorn.parse(source, {ecmaVersion: 'latest', sourceType: 'script', allowReturnOutsideFunction: true});
} catch (scriptError) {
    tree = acorn.parse(source, {ecmaVersion: 'latest', sourceType: 'module'});
}
const bytes = byteOffsets(source);
const functions = new Set(['FunctionExpression', 'ArrowFunctionExpression', 'FunctionDeclaration']);
const calls = new Set(['CallExpression', 'NewExpression', 'TaggedTemplateExpression', 'ImportExpression']);
const dynamicApis = new Set(['instantiate', 'addComponent', 'getComponent', 'load', 'loadRes', 'loadBundle', 'loadRemote', 'emit', 'on', 'once', 'off', 'eval', 'Function']);

function visit(node, owner, parent) {
    if (!node || !node.type) return;
    const start = bytes[node.start], end = bytes[node.end];
    if (functions.has(node.type)) {
        const label = parent?.type === 'Property' || parent?.type === 'MethodDefinition' ? parent.key :
            parent?.type === 'AssignmentExpression' ? parent.left.property : null;
        const name = node.id?.name || label?.name || (typeof label?.value === 'string' ? label.value : null);
        process.stdout.write(JSON.stringify({kind:'method', start, end, owner, name, syntax:node.type,
            parentForm:parent?.type}) + '\n');
        owner = start;
    } else if (calls.has(node.type)) {
        const target = node.callee || node.tag || node.source;
        const key = target.type === 'MemberExpression' ?
            (target.computed ? target.property.type === 'Literal' && target.property.value : target.property.name) : target.name;
        const name = typeof key === 'string' ? key : null;
        const direct = functions.has(target.type) ? bytes[target.start] : null;
        process.stdout.write(JSON.stringify({kind:'call', start, end, owner, form:node.type, name, calleeForm:target.type, computed:target.computed === true,
            calleeBytes:[bytes[target.start], bytes[target.end]], direct, dynamicApi:dynamicApis.has(name) ? name : null}) + '\n');
    }
    for (const child of Object.values(node)) {
        if (Array.isArray(child)) child.forEach(item => visit(item, owner, node));
        else if (child && typeof child === 'object') visit(child, owner, node);
    }
}
visit(tree, null);
