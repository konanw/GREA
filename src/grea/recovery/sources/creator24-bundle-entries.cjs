// Preserve the exact define(...) call for independently published mini-game bundle scripts.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const source = new TextDecoder('utf-8', {fatal:true,ignoreBOM:true}).decode(fs.readFileSync(0));
const offsets = require('./source-offsets.cjs')(source);
const ast = acorn.parse(source,{ecmaVersion:'latest',allowReturnOutsideFunction:true});
const {freeNames} = require('./cocos-engine-scope.cjs');
const globals = new Set(('undefined NaN Infinity Math Number Object Array String Boolean Error TypeError RangeError '
    + 'JSON Promise Symbol Set Map Date RegExp console window globalThis cc sp dragonBones __require').split(' '));
const children = node => Object.values(node).flatMap(value => Array.isArray(value) ? value : [value])
    .filter(value => value && typeof value.type === 'string');
const entries = [];
for (const statement of ast.body) {
    const call = statement.expression;
    if (call?.type !== 'CallExpression' || call.callee.name !== 'define' || call.arguments.length !== 2) continue;
    const [key, factory] = call.arguments;
    if (typeof key.value !== 'string' || !key.value.endsWith('/index.js') || factory.type !== 'FunctionExpression') continue;
    if ([...freeNames(factory,children)].some(name => !globals.has(name))) continue;
    entries.push({id:key.value,start:offsets[call.start],end:offsets[call.end]});
}
process.stdout.write(JSON.stringify(entries));
