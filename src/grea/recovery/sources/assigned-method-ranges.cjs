'use strict';

// Input is a recovered factory expression. Parse the source without loading the module.
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const byteOffsets = require('./source-offsets.cjs');
const {source, selectors} = JSON.parse(fs.readFileSync(0, 'utf8'));
const wanted = new Map(selectors.map(({member}) => [member, []]));
const expression = acorn.parseExpressionAt(source, 0, {ecmaVersion:'latest'});
const offsets = byteOffsets(source);
const pending = [expression];

while (pending.length) {
    const node = pending.pop();
    if (node.type === 'AssignmentExpression' && node.operator === '=' &&
        node.left.type === 'MemberExpression' && node.right.type === 'FunctionExpression') {
        const key = node.left.computed ? node.left.property.value : node.left.property.name;
        if (wanted.has(key)) wanted.get(key).push([offsets[node.right.start], offsets[node.right.end]]);
    }
    for (const value of Object.values(node)) {
        if (Array.isArray(value)) {
            for (const child of value) if (child?.type) pending.push(child);
        } else if (value?.type) {
            pending.push(value);
        }
    }
}

const ranges = selectors.map(({name, member, parameters}) => {
    // Parsing in module mode rejects reserved words and duplicate strict-mode parameters.
    acorn.parse('function ' + name + '(' + parameters.join(',') + ') {}', {ecmaVersion:'latest', sourceType:'module'});
    const matches = wanted.get(member);
    if (matches.length !== 1) throw Error('Expected one function assignment for ' + member + ', found ' + matches.length);
    return matches[0];
});
process.stdout.write(JSON.stringify(ranges));
