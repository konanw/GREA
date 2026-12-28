// Preserve the exact define(...) call for independently published mini-game bundle scripts.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const source = new TextDecoder('utf-8', {fatal:true,ignoreBOM:true}).decode(fs.readFileSync(0));
const offsets = require('./source-offsets.cjs')(source);
const ast = acorn.parse(source,{ecmaVersion:'latest',allowReturnOutsideFunction:true});
const {freeNames} = require('./cocos-engine-scope.cjs');
// A factory may use any global of the platform (wx, GameGlobal), but nothing that this file itself declares around it.
const captured = new Set();
const children = node => Object.values(node).flatMap(value => Array.isArray(value) ? value : [value])
    .filter(value => value && typeof value.type === 'string');
const entries = [];
for (const statement of ast.body) {
    if (statement.type === 'VariableDeclaration') for (const item of statement.declarations) captured.add(item.id.name);
    if (statement.type === 'FunctionDeclaration') captured.add(statement.id.name);
}
captured.delete('global'); // The mini-game wrapper's own name for the global object.
for (const statement of ast.body) {
    const call = statement.expression;
    if (call?.type !== 'CallExpression' || call.callee.name !== 'define' || call.arguments.length !== 2) continue;
    const [key, factory] = call.arguments;
    // A bundle published as a mini-game subpackage has its script in the subpackage's own game.js.
    if (typeof key.value !== 'string' || !/\/(?:index|game)\.js$/.test(key.value) || factory.type !== 'FunctionExpression') continue;
    if ([...freeNames(factory,children)].some(name => captured.has(name))) continue;
    entries.push({id:key.value,start:offsets[call.start],end:offsets[call.end]});
}
process.stdout.write(JSON.stringify(entries));
