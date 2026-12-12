// Static receiver types of member expressions, for calls between source component classes. Static only; nothing is
// executed. A receiver is typed only when the source itself proves it:
//   - `this` in a prototype method or constructor of a scanned class (through arrow functions and the callbacks of
//     TypeScript's async helpers, which run with the caller's `this`) is an instance of that class or a subclass;
//   - `x.getComponent(C)` (addComponent, getComponentInChildren, getComponentInParent) with C a class binding is a C
//     component or null; with an engine member (`cc.Sprite`) it is an engine component;
//   - `this.f` of a field the class decorates with a component type and never writes is that component or null;
//   - a local whose every assignment has one type has that type; null and undefined only make it nullish;
//   - functions, `this.m` of a prototype method and `X.prototype` are not component instances.
// Everything else is unknown. Class rows come from class-shapes.cjs (byte spans, binding, methods, decorated fields).
'use strict';

const FUNCTIONS = new Set(['FunctionExpression', 'FunctionDeclaration', 'ArrowFunctionExpression']);
const GETTERS = new Set(['getComponent', 'addComponent', 'getComponentInChildren', 'getComponentInParent']);

module.exports = function componentReceivers({ast, byteAt, source, bindings, rows}) {
    const parent = bindings.parent;
    const functionRow = new Map(), instanceMethods = new Map(), staticFunctions = new Set(), byBinding = new Map();
    for (const row of rows) {
        for (const m of row.methods || []) functionRow.set(m.start, row);
        if (row.constructor && typeof row.constructor.start === 'number') functionRow.set(row.constructor.start, row);
        instanceMethods.set(row, new Set((row.methods || []).filter(m => m.kind === 'method').map(m => m.name)));
        for (const s of row.statics || []) if (typeof s.start === 'number') staticFunctions.add(s.start);
        if (row.binding) byBinding.set(row.binding, byBinding.has(row.binding) ? null : row);
    }
    const sorted = [...rows].sort((a, b) => a.start - b.start), rowAt = new Map(rows.map(r => [r.start, r]));
    // The class row a byte span holds (the class wrapper function inside a declaration's initializer).
    function rowWithin(start, end) {
        let lo = 0, hi = sorted.length;
        while (lo < hi) { const mid = (lo + hi) >> 1; if (sorted[mid].start < start) lo = mid + 1; else hi = mid; }
        return lo < sorted.length && sorted[lo].end <= end ? sorted[lo] : null;
    }
    // A class and the source classes it extends.
    function chain(row) {
        const out = [];
        for (let r = row; r && out.length < 32 && !out.includes(r); r = r.base && r.base.kind === 'class' ? rowAt.get(r.base.classStart) : null)
            out.push(r);
        return out;
    }
    // Every write of each binding: the assigned value, or null when the binding is written in another way.
    const writes = new Map();
    const write = (id, value) => {
        const b = bindings.resolve(id);
        if (b) (writes.get(b) || writes.set(b, []).get(b)).push(value);
    };
    const ids = (pattern, out = []) => {
        if (!pattern) return out;
        if (pattern.type === 'Identifier') out.push(pattern);
        else if (pattern.type === 'ObjectPattern') pattern.properties.forEach(p => ids(p.value || p.argument, out));
        else if (pattern.type === 'ArrayPattern') pattern.elements.forEach(e => ids(e, out));
        else if (pattern.type === 'AssignmentPattern') ids(pattern.left, out);
        else if (pattern.type === 'RestElement') ids(pattern.argument, out);
        return out;
    };
    const stack = [ast];
    while (stack.length) {
        const n = stack.pop();
        if (!n || typeof n.type !== 'string') continue;
        if (n.type === 'AssignmentExpression') {
            if (n.left.type === 'Identifier') write(n.left, n.operator === '=' ? n.right : null);
            else ids(n.left).forEach(id => write(id, null));
        } else if (n.type === 'VariableDeclarator') {
            if (n.id.type === 'Identifier') { if (n.init) write(n.id, n.init); }
            else ids(n.id).forEach(id => write(id, null));
        } else if (n.type === 'UpdateExpression' && n.argument.type === 'Identifier') write(n.argument, null);
        else if ((n.type === 'ForInStatement' || n.type === 'ForOfStatement')) {
            const left = n.left.type === 'VariableDeclaration' ? n.left.declarations[0].id : n.left;
            ids(left).forEach(id => write(id, null));
        }
        for (const k in n) {
            if (k === 'type' || k === 'start' || k === 'end') continue;
            const v = n[k];
            if (Array.isArray(v)) v.forEach(c => stack.push(c)); else if (v && typeof v.type === 'string') stack.push(v);
        }
    }
    // The class a binding holds: its only write is a class wrapper.
    function bindingRow(b) {
        if (!b || b.kind === 'parameter' || b.kind === 'catch') return null;
        const values = writes.get(b) || [];
        if (values.length !== 1 || !values[0]) return null;
        return rowWithin(byteAt[values[0].start], byteAt[values[0].end]);
    }
    // TypeScript's __awaiter and __generator, recognized by shape, call their callback with the caller's `this`.
    function helperFunction(b) {
        if (!b) return null;
        let node = b.kind === 'function' ? b.node : b.node && b.node.type === 'VariableDeclarator' ? b.node.init : null;
        if (node && node.type === 'LogicalExpression') node = node.right;
        return node && FUNCTIONS.has(node.type) ? node : null;
    }
    const helpers = new Map();
    function asyncHelper(callee) {
        if (!callee || callee.type !== 'Identifier') return false;
        const b = bindings.resolve(callee);
        if (!b) return false;
        if (!helpers.has(b)) {
            const fn = helperFunction(b), t = fn ? source.slice(fn.start, fn.end).replace(/\s+/g, '') : '';
            helpers.set(b, (/Promise\)\)/.test(t) && /\.next\(/.test(t) && /\.throw\(/.test(t)) ||
                           (/label:0/.test(t) && /sent:/.test(t) && /trys:/.test(t)));
        }
        return helpers.get(b);
    }
    // The class whose instance `this` is at a node; 'static' inside a static method; null when unknown.
    function thisOwner(node) {
        for (let p = parent.get(node); p; p = parent.get(p)) {
            if (!FUNCTIONS.has(p.type) || p.type === 'ArrowFunctionExpression') continue;
            const up = parent.get(p);
            if (up && up.type === 'CallExpression' && up.arguments.includes(p) && up.arguments[0] &&
                up.arguments[0].type === 'ThisExpression' && asyncHelper(up.callee)) continue;
            const at = byteAt[p.start];
            if (staticFunctions.has(at)) return 'static';
            return functionRow.get(at) || null;
        }
        return null;
    }
    const UNKNOWN = {kind: 'unknown'}, NULLISH = {kind: 'nullish'};
    const nullish = e => (e.type === 'Literal' && e.value === null) ||
        (e.type === 'UnaryExpression' && e.operator === 'void') || (e.type === 'Identifier' && e.name === 'undefined' && !bindings.resolve(e));
    // Two possible values: the type both share, nullish taking the other's type.
    function either(a, b) {
        if (a.kind === 'unknown' || b.kind === 'unknown') return UNKNOWN;
        if (a.kind === 'nullish') return b;
        if (b.kind === 'nullish') return a;
        if (a.kind === b.kind && a.row === b.row) return a;
        if (a.kind !== 'row' && b.kind !== 'row') return {kind: 'other'};
        return UNKNOWN;
    }
    const baseParameter = id => {
        const b = id && id.type === 'Identifier' ? bindings.resolve(id) : null;
        return !!(b && b.kind === 'parameter' && FUNCTIONS.has(b.node.type) && b.node.params[0] === b.id && rowAt.has(byteAt[b.node.start]));
    };
    function superCall(e) {
        if (e.type === 'LogicalExpression' && e.operator === '&&') e = e.right;
        return e.type === 'CallExpression' && e.callee.type === 'MemberExpression' && !e.callee.computed &&
            ['apply', 'call'].includes(e.callee.property.name) && baseParameter(e.callee.object) &&
            e.arguments[0] && e.arguments[0].type === 'ThisExpression';
    }
    const memo = new Map();
    function type(e, seen = new Set()) {
        if (!e) return UNKNOWN;
        if (memo.has(e)) return memo.get(e);
        if (seen.has(e) || seen.size > 64) return UNKNOWN;
        seen.add(e);
        const t = typeOf(e, seen);
        seen.delete(e);
        if (!seen.size) memo.set(e, t);
        return t;
    }
    function typeOf(e, seen) {
        if (nullish(e)) return NULLISH;
        switch (e.type) {
            case 'ThisExpression': {
                const owner = thisOwner(e);
                return owner === 'static' ? {kind: 'other'} : owner ? {kind: 'row', row: owner} : UNKNOWN;
            }
            case 'ParenthesizedExpression': return type(e.expression, seen);
            case 'SequenceExpression': return type(e.expressions[e.expressions.length - 1], seen);
            case 'AssignmentExpression': return e.operator === '=' ? type(e.right, seen) : UNKNOWN;
            case 'ConditionalExpression': return either(type(e.consequent, seen), type(e.alternate, seen));
            case 'LogicalExpression':
                // TypeScript's super call in a constructor: `null !== e && e.apply(this, arguments) || this`, with e the
                // class wrapper's base parameter, is the instance the constructor builds.
                if (e.operator === '||' && e.right.type === 'ThisExpression' && superCall(e.left)) return type(e.right, seen);
                // `a && b` is b or a falsy a; a member of a falsy value throws before any class is reached.
                return e.operator === '&&' ? either(NULLISH, type(e.right, seen)) : either(type(e.left, seen), type(e.right, seen));
            case 'FunctionExpression': case 'ArrowFunctionExpression': case 'Literal': case 'TemplateLiteral':
            case 'ArrayExpression': case 'ObjectExpression': case 'BinaryExpression': case 'UpdateExpression':
                return {kind: 'other'};
            case 'UnaryExpression': return {kind: 'other'};
            case 'Identifier': {
                const b = bindings.resolve(e);
                if (!b) return UNKNOWN;
                if (b.kind === 'function') return {kind: 'other'};
                if (b.kind === 'parameter' || b.kind === 'catch') return UNKNOWN;
                const values = writes.get(b) || [];
                if (!values.length || values.includes(null)) return UNKNOWN;
                return values.map(v => type(v, seen)).reduce(either, NULLISH);
            }
            case 'CallExpression': {
                const c = e.callee;
                if (c.type === 'MemberExpression' && !c.computed && GETTERS.has(c.property.name) && e.arguments.length >= 1) {
                    const a = e.arguments[0];
                    if (a.type === 'MemberExpression') return {kind: 'other'};
                    if (a.type === 'Identifier') {
                        const row = bindingRow(bindings.resolve(a));
                        return row ? {kind: 'row', row} : UNKNOWN;
                    }
                }
                return UNKNOWN;
            }
            case 'MemberExpression': {
                if (e.computed) return UNKNOWN;
                const name = e.property.name;
                if (name === 'prototype') {
                    // A class binding's prototype, or the base prototype through a class wrapper's parameter.
                    if (e.object.type !== 'Identifier') return UNKNOWN;
                    if (baseParameter(e.object)) return {kind: 'prototype', row: 'base'};
                    const b = bindings.resolve(e.object);
                    // Inside a class wrapper its constructor declaration names the class.
                    const ctor = b && b.kind === 'function' ? functionRow.get(byteAt[b.node.start]) : null;
                    const row = ctor && ctor.constructor && ctor.constructor.start === byteAt[b.node.start] ? ctor : bindingRow(b);
                    return row ? {kind: 'prototype', row} : UNKNOWN;
                }
                if (e.object.type !== 'ThisExpression') return UNKNOWN;
                const owner = thisOwner(e.object);
                if (!owner || owner === 'static') return UNKNOWN;
                if (chain(owner).some(row => instanceMethods.get(row).has(name))) return {kind: 'other'};
                const rowsUp = chain(owner);
                const field = rowsUp.map(r => (r.decorated || []).find(f => f.name === name && !f.static)).find(Boolean);
                if (!field || typeof field.type !== 'string' || rowsUp.some(r => ((r.members || {})[name] || {}).write)) return UNKNOWN;
                if (/^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)+$/.test(field.type)) return {kind: 'other'};
                const row = /^[A-Za-z_$][\w$]*$/.test(field.type) ? byBinding.get(field.type) : null;
                return row ? {kind: 'row', row} : UNKNOWN;
            }
        }
        return UNKNOWN;
    }
    // Whether a member expression can reach a member of `row`'s instances. `row` extends no source class and no
    // class extends it, so an instance of any other class is never one of its instances.
    function reaches(member, row) {
        const t = type(member.object);
        if (t.kind === 'row') return t.row === row;
        if (t.kind === 'prototype') return t.row === row;
        return t.kind === 'unknown';
    }
    // Calls `r.m(...)` from outside a registered class whose receiver is proven an instance of it, m being one of its
    // prototype methods. Calls inside the class's own span need none: they convert with the class or stay with it.
    function calls() {
        const out = [], todo = [ast];
        while (todo.length) {
            const n = todo.pop();
            if (!n || typeof n.type !== 'string') continue;
            if (n.type === 'CallExpression' && n.callee.type === 'MemberExpression' && !n.callee.computed && !n.optional &&
                n.callee.property.type === 'Identifier') {
                const at = byteAt[n.callee.property.start], t = type(n.callee.object), name = n.callee.property.name;
                if (t.kind === 'row' && t.row.frame && instanceMethods.get(t.row).has(name) && (at < t.row.start || at >= t.row.end))
                    out.push({at, uuid: t.row.frame.uuid, script: t.row.frame.script, name});
            }
            for (const k in n) {
                if (k === 'type' || k === 'start' || k === 'end') continue;
                const v = n[k];
                if (Array.isArray(v)) v.forEach(c => todo.push(c)); else if (v && typeof v.type === 'string') todo.push(v);
            }
        }
        return out.sort((a, b) => a.at - b.at);
    }
    return {type, reaches, calls};
};
