// Inspect original JS without executing it. Offsets are UTF-8 source bytes.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const offsets = require('./source-offsets.cjs');
const text = fs.readFileSync(0, 'utf8');
const bytes = offsets(text);
const tree = acorn.parse(text, {ecmaVersion:'latest', sourceType:'script', allowReturnOutsideFunction:true});
const decisions = [], bodies = [], predicates = [];
function literal(node) {
    if (node?.type === 'Literal') {
        if (typeof node.value === 'string' || typeof node.value === 'boolean' || Number.isSafeInteger(node.value))
            return node.value;
    }
    if (node?.type === 'UnaryExpression' && node.argument.type === 'Literal') {
        if (node.operator === '!' && typeof node.argument.value === 'number') return !node.argument.value;
        if (node.operator === '-' && Number.isSafeInteger(node.argument.value) && node.argument.value !== 0)
            return -node.argument.value;
    }
    return null;
}
function simpleRead(n) {
    if (n?.type === 'Identifier') return n.name;
    if (n?.type === 'ThisExpression') return 'self';
    if (n?.type === 'MemberExpression' && !n.computed && simpleRead(n.object)) return n.property.name;
    return null;
}
function visit(n, owner, parent, enclosingName, propertyName) {
    if (!n?.type) return;
    if (n.type === 'CallExpression' && n.callee.property?.name === 'defineProperty' &&
        typeof n.arguments[1]?.value === 'string') propertyName = n.arguments[1].value;
    if (['FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'].includes(n.type)) {
        owner = bytes[n.start];
        const key = parent?.type === 'AssignmentExpression' ? parent.left.property : parent?.key;
        enclosingName = n.id?.name || key?.name || key?.value || enclosingName;
        if (enclosingName === 'get' && propertyName) enclosingName = 'get_' + propertyName;
        propertyName = null;
        const stmt = n.body?.body;
        const expr = stmt?.length === 1 && stmt[0].type === 'ReturnStatement' && stmt[0].argument;
        if (!n.async && !n.generator && expr?.type === 'BinaryExpression' && ['===', '!=='].includes(expr.operator)) {
            for (const side of ['left', 'right']) {
                const value = literal(expr[side]);
                const field = simpleRead(side === 'left' ? expr.right : expr.left);
                if (value !== null && field) predicates.push({owner, name:enclosingName, field, value, side, op:expr.operator});
            }
        }
        if (!n.params.length && !n.async && !n.generator && stmt?.length === 1 && stmt[0].type === 'ReturnStatement') {
            const value = literal(stmt[0].argument);
            if (value !== null) bodies.push({owner, name:enclosingName, value});
        }
    }
    if (n.type === 'SwitchStatement') {
        const values = n.cases.filter(c=>c.test).map(c=>literal(c.test));
        if (values.length && values.every(v=>v!==null && typeof v === typeof values[0]) && new Set(values).size === values.length)
            decisions.push({owner, start:bytes[n.start], end:bytes[n.end], name:enclosingName, values,
                selector:n.discriminant.type==='MemberExpression' && !n.discriminant.computed ? n.discriminant.property.name : null});
    }
    for(const child of Object.values(n)) {
        if(Array.isArray(child)) child.forEach(c=>visit(c,owner,n,enclosingName,propertyName));
        else if(child?.type) visit(child,owner,n,enclosingName,propertyName);
    }
}
visit(tree,null,null,null);
process.stdout.write(JSON.stringify({decisions,bodies,predicates}));
