// Calls whose receiver the source proves an instance of a registered component class (component-receivers.cjs).
// argv[2]: source path. stdin: {"rows": [class rows from class-shapes.cjs]}. stdout: one JSON array of
// {"at": byte offset of the called member's name, "uuid", "script", "name"}. Never loads or executes the source.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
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
const receivers = require('./component-receivers.cjs')({ast, byteAt, source, bindings, rows: request.rows || []});
process.stdout.write(JSON.stringify(receivers.calls()));
