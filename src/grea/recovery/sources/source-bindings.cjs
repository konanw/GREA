// Lexical bindings of a parsed source program: resolve a reference to its declaration, and recognize constant
// namespaces (TypeScript enums and namespaces of literals). Static only; nothing is executed.
'use strict';

const FUNCTIONS = new Set(['FunctionExpression', 'FunctionDeclaration', 'ArrowFunctionExpression']);

module.exports = function bindings(ast, byteAt) {
    const parent = new WeakMap(), scopeOf = new WeakMap(), byName = new Map();

    function scope(kind, outer) { return {kind, outer, names: new Map()}; }
    function declare(target, id, kind, node) {
        if (!target.names.has(id.name))
            target.names.set(id.name, {name: id.name, start: byteAt[id.start], kind, id, node, scope: target, constant: undefined});
    }
    function patternIds(pattern, out) {
        if (!pattern) return out;
        if (pattern.type === 'Identifier') out.push(pattern);
        else if (pattern.type === 'ObjectPattern') pattern.properties.forEach(p => patternIds(p.value || p.argument, out));
        else if (pattern.type === 'ArrayPattern') pattern.elements.forEach(e => patternIds(e, out));
        else if (pattern.type === 'AssignmentPattern') patternIds(pattern.left, out);
        else if (pattern.type === 'RestElement') patternIds(pattern.argument, out);
        return out;
    }
    // var and function declarations belong to the enclosing function; nested functions keep their own.
    function hoist(node, target) {
        if (!node || typeof node.type !== 'string') return;
        if (node.type === 'VariableDeclaration' && node.kind === 'var')
            node.declarations.forEach(d => patternIds(d.id, []).forEach(id => declare(target, id, 'var', d)));
        if (node.type === 'FunctionDeclaration') { if (node.id) declare(target, node.id, 'function', node); return; }
        if (FUNCTIONS.has(node.type)) return;
        for (const key in node) {
            if (key === 'type' || key === 'start' || key === 'end') continue;
            const value = node[key];
            if (Array.isArray(value)) value.forEach(v => hoist(v, target)); else if (value && typeof value.type === 'string') hoist(value, target);
        }
    }
    function lexical(statements, target) {
        for (const s of statements || []) {
            if (s.type === 'VariableDeclaration' && s.kind !== 'var')
                s.declarations.forEach(d => patternIds(d.id, []).forEach(id => declare(target, id, s.kind, d)));
            if (s.type === 'ClassDeclaration' && s.id) declare(target, s.id, 'class', s);
        }
    }
    function reference(node, up) {
        if (!up) return true;
        if (up.type === 'MemberExpression' && up.property === node && !up.computed) return false;
        if ((up.type === 'Property' || up.type === 'MethodDefinition' || up.type === 'PropertyDefinition') && up.key === node && !up.computed && !up.shorthand) return false;
        if (up.type === 'LabeledStatement' || up.type === 'BreakStatement' || up.type === 'ContinueStatement') return false;
        return true;
    }
    // Iterative walk: a minified bundle nests far deeper than the call stack allows.
    const stack = [[ast, null, null]];
    while (stack.length) {
        const [node, up, outer] = stack.pop();
        if (!node || typeof node.type !== 'string') continue;
        if (up) parent.set(node, up);
        let inner = outer;
        if (node.type === 'Program') {
            inner = scope('function', null); hoist({type: 'Block', body: node.body}, inner); lexical(node.body, inner);
        } else if (FUNCTIONS.has(node.type)) {
            inner = scope('function', outer);
            // The function a function scope belongs to (its byte start identifies it).
            inner.start = byteAt[node.start];
            if (node.type === 'FunctionExpression' && node.id) declare(inner, node.id, 'function-name', node);
            node.params.forEach(p => patternIds(p, []).forEach(id => declare(inner, id, 'parameter', node)));
            if (node.body.type === 'BlockStatement') { hoist({type: 'Block', body: node.body.body}, inner); lexical(node.body.body, inner); scopeOf.set(node.body, inner); }
        } else if (node.type === 'BlockStatement' && !scopeOf.has(node)) {
            inner = scope('block', outer); lexical(node.body, inner);
        } else if (node.type === 'CatchClause') {
            inner = scope('block', outer); patternIds(node.param, []).forEach(id => declare(inner, id, 'catch', node));
        } else if ((node.type === 'ForStatement' || node.type === 'ForInStatement' || node.type === 'ForOfStatement')) {
            const init = node.init || node.left;
            if (init && init.type === 'VariableDeclaration' && init.kind !== 'var') {
                inner = scope('block', outer); init.declarations.forEach(d => patternIds(d.id, []).forEach(id => declare(inner, id, init.kind, d)));
            }
        }
        if (inner !== outer || node.type === 'Program') scopeOf.set(node, inner);
        if (node.type === 'Identifier' && reference(node, up)) {
            if (!byName.has(node.name)) byName.set(node.name, []);
            byName.get(node.name).push(node);
        }
        const children = [];
        for (const key in node) {
            if (key === 'type' || key === 'start' || key === 'end') continue;
            const value = node[key];
            if (Array.isArray(value)) value.forEach(v => children.push(v)); else if (value && typeof value.type === 'string') children.push(value);
        }
        for (let i = children.length - 1; i >= 0; i--) stack.push([children[i], node, inner]);
    }

    function resolve(identifier) {
        let node = identifier, found = null;
        while (node && !found) { node = parent.get(node); if (node && scopeOf.has(node)) found = scopeOf.get(node); }
        for (let s = found; s; s = s.outer) if (s.names.has(identifier.name)) return s.names.get(identifier.name);
        return null;
    }
    function references(binding) { return (byName.get(binding.name) || []).filter(id => resolve(id) === binding); }

    function literal(node) {
        if (node.type === 'Literal' && ['string', 'number', 'boolean'].includes(typeof node.value)) return {value: node.value};
        if (node.type === 'UnaryExpression' && node.operator === '-' && node.argument.type === 'Literal' && typeof node.argument.value === 'number')
            return {value: -node.argument.value};
        return null;
    }
    const isSelf = (node, name) => node && node.type === 'Identifier' && node.name === name;
    // `ns || (ns = {})` for the identifier or member `target`.
    function namespaceArgument(node, matches) {
        return node && node.type === 'LogicalExpression' && node.operator === '||' && matches(node.left) &&
            node.right.type === 'AssignmentExpression' && node.right.operator === '=' && matches(node.right.left) &&
            node.right.right.type === 'ObjectExpression' && node.right.right.properties.length === 0;
    }
    let why = null;
    const reject = reason => { why = reason; return false; };
    // Evaluate one namespace body into `into`. TypeScript writes `function(p){ p.K = 1; p[p.L = 2] = "L";
    // !function(q){...}(p.N || (p.N = {})); }`; minifiers also alias nested namespaces through locals:
    // `var t; (t = p.N || (p.N = {})).K = "v", t.L = "w"`.
    function evaluate(fn, into) {
        if (!fn || fn.type !== 'FunctionExpression' || fn.params.length !== 1 || fn.params[0].type !== 'Identifier') return reject('namespace body is not a one-parameter function');
        const objects = new Map([[fn.params[0].name, into]]);
        const keyOf = n => !n.computed ? n.property.name : (n.property.type === 'Literal' && typeof n.property.value === 'string' ? n.property.value : null);
        // The namespace object an expression denotes: the parameter, an alias, `p.N`, or `(a = p.N || (p.N = {}))`.
        function target(n) {
            if (n.type === 'Identifier') return objects.get(n.name) || null;
            if (n.type === 'MemberExpression') {
                const owner = target(n.object), key = keyOf(n);
                if (!owner || !key) return null;
                if (owner[key] === undefined) return null;
                return typeof owner[key] === 'object' ? owner[key] : null;
            }
            if (n.type === 'LogicalExpression' && n.operator === '||' && n.left.type === 'MemberExpression' &&
                n.right.type === 'AssignmentExpression' && n.right.operator === '=' && n.right.left.type === 'MemberExpression' &&
                n.right.right.type === 'ObjectExpression' && n.right.right.properties.length === 0) {
                const owner = target(n.left.object), key = keyOf(n.left);
                if (!owner || !key || target(n.right.left.object) !== owner || keyOf(n.right.left) !== key) return null;
                if (owner[key] === undefined) owner[key] = {};
                return typeof owner[key] === 'object' ? owner[key] : null;
            }
            if (n.type === 'AssignmentExpression' && n.operator === '=' && n.left.type === 'Identifier' && objects.has(n.left.name)) {
                const value = target(n.right);
                if (value) objects.set(n.left.name, value);
                return value;
            }
            return null;
        }
        const expressions = [];
        for (const s of fn.body.body) {
            if (s.type === 'VariableDeclaration' && s.declarations.every(d => d.id.type === 'Identifier' && !d.init)) {
                s.declarations.forEach(d => objects.set(d.id.name, null));
                continue;
            }
            if (s.type !== 'ExpressionStatement') return reject('namespace statement ' + s.type);
            const e = s.expression.type === 'UnaryExpression' && s.expression.operator === '!' ? s.expression.argument : s.expression;
            if (e.type === 'SequenceExpression') expressions.push(...e.expressions); else expressions.push(e);
        }
        for (const raw of expressions) {
            const e = raw.type === 'UnaryExpression' && raw.operator === '!' ? raw.argument : raw;
            if (e.type === 'AssignmentExpression' && e.operator === '=') {
                if (e.left.type === 'Identifier' && objects.has(e.left.name) && target(e) !== null) continue;
                if (e.left.type === 'MemberExpression') {
                    const value = literal(e.right);
                    // TypeScript numeric enum: o[o.K = 1] = "K"
                    if (e.left.computed && e.left.property.type === 'AssignmentExpression' && e.left.property.left.type === 'MemberExpression') {
                        const owner = target(e.left.object), inner = e.left.property, key = keyOf(inner.left), number = literal(inner.right);
                        if (owner && owner === target(inner.left.object) && key && number && e.right.type === 'Literal' && e.right.value === key) {
                            owner[key] = number.value; continue;
                        }
                        return reject('namespace enum member at ' + byteAt[e.start]);
                    }
                    const owner = target(e.left.object), key = keyOf(e.left);
                    if (owner && key && value) { owner[key] = value.value; continue; }
                }
                return reject('namespace assignment ' + e.right.type + ' at ' + byteAt[e.start]);
            }
            if (e.type === 'CallExpression' && e.arguments.length === 1) {
                const nested = target(e.arguments[0]);
                if (nested && evaluate(e.callee, nested)) continue;
                if (nested) return false;
            }
            return reject('namespace expression ' + e.type + ' at ' + byteAt[e.start]);
        }
        return true;
    }
    // A binding written only by namespace bodies and otherwise read through member chains holds constants.
    function constant(binding) {
        if (binding.constant !== undefined) return binding.constant;
        binding.constant = null;
        why = null;
        if (binding.kind !== 'var') return null;
        const value = {}, bodies = [];
        for (const id of references(binding)) {
            if (id === binding.id) {
                const d = binding.node;
                if (d.type !== 'VariableDeclarator' || d.init) { binding.why = 'declared with a value'; return null; }
                continue;
            }
            const up = parent.get(id);
            if (up.type === 'AssignmentExpression' && up.left === id) {
                const logic = parent.get(up);
                if (!(logic && namespaceArgument(logic, n => isSelf(n, binding.name)))) { binding.why = 'assigned at ' + byteAt[up.start]; return null; }
                continue;
            }
            if (up.type === 'LogicalExpression' && up.left === id && namespaceArgument(up, n => isSelf(n, binding.name))) {
                const call = parent.get(up);
                if (!call || call.type !== 'CallExpression' || call.arguments[0] !== up || call.arguments.length !== 1) return null;
                bodies.push(call.callee);
                continue;
            }
            // A read: a member chain that is not written, deleted, updated or called.
            let top = id;
            while (parent.get(top)?.type === 'MemberExpression' && parent.get(top).object === top) top = parent.get(top);
            if (top === id) { binding.why = 'used as a value at ' + byteAt[id.start] + ' in ' + up.type; return null; }
            const over = parent.get(top);
            if ((over.type === 'AssignmentExpression' && over.left === top) || over.type === 'UpdateExpression' ||
                (over.type === 'UnaryExpression' && over.operator === 'delete') || (over.type === 'CallExpression' && over.callee === top))
                { binding.why = 'written or called at ' + byteAt[top.start]; return null; }
        }
        if (!bodies.length) { binding.why = 'no namespace body'; return null; }
        for (const body of bodies) if (!evaluate(body, value)) { binding.why = why; return null; }
        binding.constant = value;
        return value;
    }
    // The scope a function's own parameters and declarations live in.
    const functionScope = fn => scopeOf.get(fn.body) || scopeOf.get(fn) || null;
    return {resolve, constant, parent, functionScope};
};
