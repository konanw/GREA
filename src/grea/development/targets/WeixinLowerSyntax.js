// Rewrites the newer syntax that WeChat refuses when a package is uploaded, and nothing else. It uses the Babel that comes with Unity.
// The package's settings tell the DevTools to leave the engine script alone, because converting all of it would slow the engine down.
// Usage: node WeixinLowerSyntax.js <node_modules of Unity's Emscripten> <file> <ECMAScript year>
const fs = require('fs'), path = require('path');
const [modules, file, year] = process.argv.slice(2);
const load = name => require(path.join(modules, name));
const NEWER = ['optional-chaining', 'nullish-coalescing-operator', 'logical-assignment-operators', 'numeric-separator',
  'class-static-block', 'class-properties'];

const made = load('@babel/core').transformSync(fs.readFileSync(file, 'utf8'), {
  configFile: false, babelrc: false, compact: true, comments: false, sourceType: 'unambiguous',
  assumptions: { noDocumentAll: true, setPublicClassFields: true },
  plugins: NEWER.map(name => load('@babel/plugin-transform-' + name)),
}).code;
try {
  load('acorn').parse(made, { ecmaVersion: Number(year), sourceType: 'module' });
} catch (problem) {
  console.error(`${problem.message}: ${made.slice(Math.max(0, problem.pos - 80), problem.pos + 40)}`);
  process.exit(1);
}
fs.writeFileSync(file, made);
