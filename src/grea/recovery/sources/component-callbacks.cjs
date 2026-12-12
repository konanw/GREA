// Inventory source functions without executing their bodies. Use byte positions for identity.
'use strict';
const fs = require('node:fs');
const acorn = require('./acorn.cjs');
const text = fs.readFileSync(0, 'utf8');
const bytes = require('./source-offsets.cjs')(text);
const tree = acorn.parse(text, { ecmaVersion: 'latest', sourceType: 'script', allowReturnOutsideFunction: true });
const functions = new Set(['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression']);
const events = new Set([
    'on',
    'off',
    'once',
    'addEventListener',
    'removeEventListener',
    'then',
    'catch',
    'finally',
    'setTimeout',
    'setInterval',
    'schedule',
    'scheduleOnce',
    'forEach',
    'map',
    'filter',
    'sort',
    'reduce',
    'find'
]);
const lifecycle = new Set([
    '__preload',
    'onLoad',
    'start',
    'onEnable',
    'onDisable',
    'onDestroy',
    'update',
    'lateUpdate'
]);
const flows = require('./component-flows.cjs');
const originalFunctions = new Map();
const strictFunctions = new Set();
const literalUses = new Map();
function literalUse(fn, parent) {
    if (parent?.type === 'CallExpression' || parent?.type === 'NewExpression') {
        if (parent.callee === fn) return {kind: parent.type === 'NewExpression' ? 'immediate_construct' : 'immediate_call'};
        return {kind: 'original_callee_argument', argument: parent.arguments.indexOf(fn),
            callee: member(parent.callee) || parent.callee.name || null};
    }
    return {kind: 'function_value', expression: parent?.type};
}
const rows = [],
    registrations = [];
function member(n) {
    return n?.type === 'MemberExpression' && !n.computed && n.property.type === 'Identifier' ? n.property.name : null;
}
function selfMember(n) {
    return n?.object?.type === 'ThisExpression' && member(n);
}
function literal(n) {
    if (!n) return null;
    let value = n.value;
    if (n.type === 'UnaryExpression' && n.argument.type === 'Literal' && typeof n.argument.value === 'number') {
        if (n.operator === '!') value = !n.argument.value;
        else if (n.operator === '-') value = -n.argument.value;
        else return null;
    } else if (n.type !== 'Literal') return null;
    if (
        typeof value === 'boolean' ||
        typeof value === 'string' ||
        (Number.isInteger(value) && value >= -2147483648 && value <= 2147483647 && !Object.is(value, -0))
    )
        return { value };
    return null;
}
function condition(n) {
    if (selfMember(n)) return { op: 'read', key: member(n) };
    if (n.type === 'UnaryExpression' && n.operator === '!') {
        const value = condition(n.argument);
        return value && { op: 'not', value };
    }
    if (n.type === 'LogicalExpression' && ['&&', '||'].includes(n.operator)) {
        const left = condition(n.left),
            right = condition(n.right);
        return left && right && { op: n.operator, left, right };
    }
    return null;
}
function action(n) {
    if (n.type === 'CallExpression' && !n.optional && selfMember(n.callee)) {
        const args = n.arguments.map(literal);
        return args.length <= 3 && args.every(Boolean)
            ? [{ op: 'call', key: member(n.callee), args: args.map((a) => a.value) }]
            : null;
    }
    if (n.type === 'AssignmentExpression' && n.operator === '=' && selfMember(n.left)) {
        const v = literal(n.right);
        return v && [{ op: 'write', key: member(n.left), value: v.value }];
    }
    if (n.type === 'SequenceExpression') return combine(n.expressions, action);
    if (n.type === 'LogicalExpression' && ['&&', '||'].includes(n.operator)) {
        const cond = condition(n.left),
            body = action(n.right);
        return (
            cond &&
            body && [{ op: 'if', cond: n.operator === '&&' ? cond : { op: 'not', value: cond }, body, otherwise: [] }]
        );
    }
    return null;
}
function combine(seq, fn) {
    const result = [];
    for (const node of seq) {
        const part = fn(node);
        if (!part) return null;
        result.push(...part);
    }
    return result;
}
function statements(n) {
    if (n.type === 'BlockStatement') return combine(n.body, statements);
    if (n.type === 'EmptyStatement') return [];
    if (n.type === 'ExpressionStatement' && !n.directive) return action(n.expression);
    if (n.type === 'ReturnStatement' && !n.argument) return [{ op: 'exit' }];
    if (n.type === 'IfStatement') {
        const cond = condition(n.test),
            body = statements(n.consequent),
            otherwise = n.alternate ? statements(n.alternate) : [];
        return cond && body && otherwise && [{ op: 'if', cond, body, otherwise }];
    }
    return null;
}
function requiredContract(n) {
    const items = n.body.type === 'BlockStatement' ? n.body.body : [];
    const only = items.length === 1 ? items[0] : null;
    const ret = only?.type === 'ReturnStatement' ? only.argument : null;
    const expr = only?.type === 'ExpressionStatement' ? only.expression : null;
    if (n.async || n.generator) return 'async_or_generator_order';
    if (n.params.some((p) => p.type !== 'Identifier')) return 'default_rest_or_destructured_arguments';
    if (ret) {
        if (selfMember(ret)) return 'receiver_field_result_type';
        if (ret.type === 'MemberExpression') return ret.computed ? 'keyed_lookup_result' : 'nested_or_captured_field';
        if (ret.type === 'CallExpression') return 'forwarded_call_result_and_receiver';
        if (ret.type === 'BinaryExpression') return 'binary_operands_and_coercion';
        if (ret.type === 'LogicalExpression' || ret.type === 'ConditionalExpression')
            return 'branch_operand_result_types';
        if (ret.type === 'ObjectExpression' || ret.type === 'ArrayExpression') return 'constructed_result_shape';
        if (ret.type === 'Identifier') return 'argument_or_captured_value';
    }
    if (expr?.type === 'AssignmentExpression') {
        if (selfMember(expr.left)) return 'receiver_write_value_domain';
        return 'external_write_target_and_order';
    }
    if (expr?.type === 'CallExpression')
        return selfMember(expr.callee) ? 'receiver_call_arguments' : 'external_callee_and_receiver';
    if (
        items.some((s) =>
            ['ForStatement', 'WhileStatement', 'ForOfStatement', 'ForInStatement', 'DoWhileStatement'].includes(s.type)
        )
    )
        return 'iteration_and_mutation_order';
    if (items.some((s) => s.type === 'TryStatement')) return 'exception_and_finally_order';
    if (items.some((s) => s.type === 'SwitchStatement')) return 'state_or_selector_branches';
    return null;
}
function visit(n, parent, owner, strict) {
    if (!n?.type) return;
    if (n.type === 'ClassBody') strict = true;
    const directives = n.type === 'Program' ? n.body : functions.has(n.type) ? n.body?.body : null;
    if (!strict && Array.isArray(directives)) strict = directives.some(s => s.directive === 'use strict');
    if (functions.has(n.type)) {
        if (strict) strictFunctions.add(bytes[n.start]);
        if (n.type === 'FunctionExpression') literalUses.set(bytes[n.start], literalUse(n, parent));
        const key = parent?.type === 'AssignmentExpression' ? parent.left.property : parent?.key;
        const name = n.id?.name || key?.name || (typeof key?.value === 'string' ? key.value : null);
        const passed = parent?.type === 'CallExpression' && parent.arguments.includes(n);
        const hook = passed ? member(parent.callee) || parent.callee.name : null;
        const role = lifecycle.has(name)
            ? 'lifecycle'
            : events.has(hook)
              ? 'callback_' + hook
              : passed
                ? 'callback_argument'
                : name
                  ? 'named_method'
                  : 'nested_function';
        let body = null;
        if (
            n.type !== 'ArrowFunctionExpression' &&
            !n.generator &&
            !n.async &&
            n.params.every((p) => p.type === 'Identifier') &&
            n.body.type === 'BlockStatement'
        ) {
            const single = n.body.body.length === 1 && n.body.body[0];
            const value = single?.type === 'ReturnStatement' && literal(single.argument);
            if (value) body = [{ op: 'return', value: value.value }];
            else body = statements(n.body);
        }
        owner = {
            start: bytes[n.start],
            end: bytes[n.end],
            name,
            role,
            body,
            contract: body === null ? requiredContract(n) : null,
            features: new Set()
        };
        rows.push(owner);
        if (body === null) originalFunctions.set(owner.start, n);
    }
    if (owner) {
        const f = owner.features;
        if (n.type === 'CallExpression') {
            const m = member(n.callee);
            if (
                m &&
                n.callee.object?.object?.name === 'cc' &&
                member(n.callee.object) === '_RF' &&
                ['push', 'pop'].includes(m)
            ) {
                f.add('script_registration');
                registrations.push({
                    op: m,
                    start: bytes[n.start],
                    owner: owner.start,
                    uuid: n.arguments[1]?.value,
                    name: n.arguments[2]?.value,
                    argc: n.arguments.length
                });
            } else if (events.has(m)) f.add('event_or_collection');
            else if (/^(?:require|define)$/.test(n.callee.name || '')) f.add('module_dependency');
            else f.add('calls');
        }
        if (n.type === 'AssignmentExpression' || n.type === 'UpdateExpression') f.add('writes');
        if (n.type === 'MemberExpression') f.add(n.computed ? 'indexed_access' : 'member_access');
        if (['AwaitExpression', 'YieldExpression'].includes(n.type) || n.async || n.generator) f.add('async');
        if (
            [
                'IfStatement',
                'ConditionalExpression',
                'SwitchStatement',
                'TryStatement',
                'LogicalExpression',
                'WhileStatement',
                'ForStatement'
            ].includes(n.type)
        )
            f.add('control_flow');
        if (n.type === 'NewExpression') f.add('construction');
    }
    for (const value of Object.values(n)) {
        if (Array.isArray(value)) value.forEach((c) => visit(c, n, owner, strict));
        else if (value?.type) visit(value, n, owner, strict);
    }
}
visit(tree, null, null, false);
for (const row of rows) {
    row.features = [...row.features].sort();
    const f = row.features,
        b = row.body;
    row.pattern = b
        ? b.length === 0
            ? 'empty'
            : b[0].op === 'return'
              ? 'literal_return'
              : 'receiver_actions'
        : [
              'script_registration',
              'async',
              'event_or_collection',
              'module_dependency',
              'construction',
              'control_flow',
              'calls',
              'writes',
              'indexed_access',
              'member_access'
          ].find((s) => f.includes(s)) || 'other_expression';
    if (row.body === null && !row.contract)
        row.contract = {
            script_registration: 'factory_initialization_order',
            async: 'suspension_and_resume',
            event_or_collection: 'callback_identity_and_effects',
            module_dependency: 'module_exports_and_cache',
            construction: 'constructor_and_prototype',
            control_flow: 'branch_effects_and_exits',
            calls: 'callee_capture_and_effects',
            writes: 'write_target_and_value',
            indexed_access: 'computed_key_and_result',
            member_access: 'member_value_domain',
            other_expression: 'expression_result_and_side_effects'
        }[row.pattern];
    if (flows.priority.has(row.contract)) {
        row.flow = flows.describe(originalFunctions.get(row.start), literal, bytes);
        if (row.flow) row.flow.strict = strictFunctions.has(row.start);
    }
}
// A callback literal may have a simpler contract than its enclosing operation.
const byStart = new Map(rows.map((r) => [r.start, r]));
const needed = new Set(rows.flatMap((r) => r.flow?.closures || []));
for (const start of needed) {
    const child = byStart.get(start);
    if (!child || child.body !== null || flows.priority.has(child.contract) ||
        child.features.includes('script_registration') || child.features.includes('module_dependency')) continue;
    child.flow = flows.describe(originalFunctions.get(start), literal, bytes);
    if (child.flow) {
        child.flow.strict = strictFunctions.has(start);
        child.flow.callbackLiteral = true;
        for (const nested of child.flow.closures || []) needed.add(nested);
    }
}
for (const row of rows) {
    if (row.flow?.closures)
        row.flow.closureUses = Object.fromEntries(row.flow.closures.map((start) => [start, literalUses.get(start)]));
}
process.stdout.write(JSON.stringify({ rows, registrations }));
