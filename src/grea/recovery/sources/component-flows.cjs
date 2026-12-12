// Describe only complete source bodies. Unsupported descendants keep the whole callback on its original path.
'use strict';
const comparisons = new Set(['===', '!==', '==', '!=', '<', '>', '<=', '>=']);
const arithmetic = new Set(['+', '-', '*', '/', '%', '**', '&', '|', '^', '<<', '>>', '>>>']);
const priority = new Set([
    'branch_effects_and_exits',
    'callee_capture_and_effects',
    'forwarded_call_result_and_receiver'
]);

function property(node) {
    if (node.type !== 'MemberExpression' || node.optional) return null;
    if (!node.computed && node.property.type === 'Identifier') return node.property.name;
    if (node.computed && node.property.type === 'Literal' && typeof node.property.value === 'string')
        return node.property.value;
    return null;
}

function describe(fn, literal, bytes) {
    if (
        fn.async ||
        fn.generator ||
        fn.type === 'ArrowFunctionExpression' ||
        fn.params.some((p) => p.type !== 'Identifier') ||
        new Set(fn.params.map((p) => p.name)).size !== fn.params.length
    )
        return null;
    const bindings = new Map(fn.params.map((p) => [p.name, bytes[p.start]]));
    const locals = new Set(),
        mutable = new Set(),
        constants = new Set(),
        closures = new Set();
    function value(node) {
        if (node.type === 'FunctionExpression' && !node.async && !node.generator) {
            closures.add(bytes[node.start]);
            return ['closure', bytes[node.start]];
        }
        const fixed = literal(node);
        if (fixed) return ['literal', fixed.value];
        if (node.type === 'Literal' && typeof node.value === 'number' && Number.isFinite(node.value))
            return ['number', node.value];
        if (node.type === 'UnaryExpression' && node.operator === 'void' && node.argument.type === 'Literal')
            return ['undefined'];
        if (node.type === 'UnaryExpression' && ['+', '-', '~', 'typeof'].includes(node.operator)) {
            // typeof on an unbound identifier has a special no-throw lookup.
            if (
                node.operator === 'typeof' &&
                node.argument.type === 'Identifier' &&
                !fn.params.some((p) => p.name === node.argument.name) &&
                !locals.has(node.argument.name)
            )
                throw unsupported;
            return ['unary', node.operator, value(node.argument)];
        }
        if (node.type === 'BinaryExpression' && arithmetic.has(node.operator))
            return ['binary', node.operator, value(node.left), value(node.right)];
        if (node.type === 'ArrayExpression') {
            if (node.elements.some((e) => !e || e.type === 'SpreadElement')) throw unsupported;
            return ['array', node.elements.map(value)];
        }
        if (node.type === 'ObjectExpression') {
            const keys = [],
                items = [];
            for (const p of node.properties) {
                if (p.type !== 'Property' || p.computed || p.kind !== 'init' || p.method) throw unsupported;
                const k = p.key.type === 'Identifier' ? p.key.name : p.key.value;
                if (typeof k !== 'string' || k === '__proto__') throw unsupported;
                keys.push(k);
                items.push(value(p.value));
            }
            return ['record', keys, items];
        }
        if (node.type === 'AssignmentExpression' && node.operator === '=' && node.left.type === 'Identifier') {
            mutable.add(node.left.name);
            return ['assign', node.left.name, value(node.right)];
        }
        if (node.type === 'NewExpression' && !node.arguments.some((a) => a.type === 'SpreadElement'))
            return ['construct', value(node.callee), node.arguments.map(value)];
        if (node.type === 'Literal' && node.value === null) return ['null'];
        if (node.type === 'ThisExpression') return ['self'];
        if (node.type === 'Identifier' && !['arguments', 'eval', 'super'].includes(node.name))
            return ['name', node.name];
        const key = property(node);
        if (key !== null) return ['read', value(node.object), key];
        if (node.type === 'MemberExpression' && node.computed && !node.optional)
            return ['index', value(node.object), value(node.property)];
        if (
            node.type === 'CallExpression' &&
            !node.optional &&
            !node.arguments.some((p) => p.type === 'SpreadElement')
        ) {
            const method = property(node.callee);
            if (method !== null) return ['invoke', value(node.callee.object), method, node.arguments.map(value)];
            if (node.callee.type === 'Identifier') return ['apply', value(node.callee), node.arguments.map(value)];
            if (node.callee.type === 'FunctionExpression')
                return ['apply', value(node.callee), node.arguments.map(value)];
        }
        if (node.type === 'BinaryExpression' && comparisons.has(node.operator))
            return ['compare', node.operator, value(node.left), value(node.right)];
        if (node.type === 'UnaryExpression' && node.operator === '!') return ['not', value(node.argument)];
        if (node.type === 'LogicalExpression' && ['&&', '||'].includes(node.operator))
            return ['logical', node.operator, value(node.left), value(node.right)];
        if (node.type === 'ConditionalExpression')
            return ['choose', value(node.test), value(node.consequent), value(node.alternate)];
        throw unsupported;
    }
    function effects(node) {
        if (node.type === 'SequenceExpression') return node.expressions.flatMap(effects);
        if (node.type === 'LogicalExpression' && ['&&', '||'].includes(node.operator)) {
            let test = value(node.left);
            return [['if', node.operator === '&&' ? test : ['not', test], effects(node.right), []]];
        }
        if (node.type === 'ConditionalExpression')
            return [['if', value(node.test), effects(node.consequent), effects(node.alternate)]];
        if (node.type === 'AssignmentExpression' && node.operator === '=' && property(node.left) !== null)
            return [['write', value(node.left.object), property(node.left), value(node.right)]];
        if (node.type === 'AssignmentExpression' && node.operator === '=' && node.left.type === 'Identifier')
            return [['assignLocal', value(node)]];
        if (node.type === 'CallExpression') return [['effect', value(node)]];
        throw unsupported;
    }
    function returns(node) {
        if (!node) return [['exit']];
        if (node.type === 'SequenceExpression')
            return [...node.expressions.slice(0, -1).flatMap(effects), ...returns(node.expressions.at(-1))];
        if (node.type === 'ConditionalExpression')
            return [['if', value(node.test), returns(node.consequent), returns(node.alternate)]];
        return [['return', value(node)]];
    }
    function stmt(node) {
        switch (node.type) {
            case 'BlockStatement':
                if (node !== fn.body && node.body.some((s) => s.type === 'VariableDeclaration' && s.kind !== 'var'))
                    throw unsupported;
                return node.body.flatMap(stmt);
            case 'EmptyStatement':
                return [];
            case 'VariableDeclaration':
                return node.declarations.map((declaration) => {
                    if (
                        declaration.id.type !== 'Identifier' ||
                        locals.has(declaration.id.name) ||
                        fn.params.some((p) => p.name === declaration.id.name)
                    )
                        throw unsupported;
                    locals.add(declaration.id.name);
                    bindings.set(declaration.id.name, bytes[declaration.id.start]);
                    if (node.kind === 'const') constants.add(declaration.id.name);
                    return ['local', declaration.id.name, declaration.init ? value(declaration.init) : ['undefined']];
                });
            case 'ExpressionStatement':
                return effects(node.expression);
            case 'IfStatement':
                return [['if', value(node.test), stmt(node.consequent), node.alternate ? stmt(node.alternate) : []]];
            case 'ReturnStatement':
                return returns(node.argument);
            default:
                throw unsupported;
        }
    }
    const unsupported = Symbol();
    try {
        const steps = stmt(fn.body);
        const params = fn.params.map((p) => p.name);
        if ([...mutable].some((k) => constants.has(k) || (!locals.has(k) && !params.includes(k)))) return null;
        const flow = { params, locals: [...locals], mutable: [...mutable], steps };
        if (closures.size) {
            flow.closures = [...closures];
            flow.closureOwnerBindings = Object.fromEntries(bindings);
        }
        return flow;
    } catch (error) {
        if (error === unsupported) return null;
        throw error;
    }
}
module.exports = { priority, describe };
