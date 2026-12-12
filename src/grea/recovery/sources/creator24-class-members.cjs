// Relate local constructor/prototype definitions to every unambiguous published
// class and singleton. The normal member linker still checks closures and writers.
'use strict';
module.exports = function classMembers(factory, {path, assignments, declarations, writes, site}) {
    const classes = new Map();
    const last = n => n?.type === 'AssignmentExpression' && n.operator === '=' ? last(n.right) : n;
    function nameOf(prop) {
        if (prop.type !== 'Property' || prop.computed || prop.kind !== 'init') return null;
        const key = prop.key.name ?? prop.key.value;
        return typeof key === 'string' && /^[A-Za-z_$][\w$]*$/.test(key) ? key : null;
    }
    function owner(ctor, receiver, evidence) {
        if (!ctor || writes.has(ctor)) return;
        if (!classes.has(ctor)) classes.set(ctor, new Map());
        classes.get(ctor).set(receiver, evidence);
    }
    for (const a of assignments) {
        const dest = path(a.left), value = last(a.right);
        if (!dest?.startsWith('cc.') || !value) continue;
        if (value.type === 'NewExpression') owner(path(value.callee), dest, a);
        else if (value.type === 'Identifier') owner(value.name, dest + '.prototype', a);
        else if (value.type === 'FunctionExpression' || path(value.callee) === 'cc.Class')
            owner(dest, dest + '.prototype', a);
    }
    function config(obj, receivers) {
        if (obj?.type === 'Identifier') obj = declarations.get(obj.name);
        if (obj?.type !== 'ObjectExpression') return;
        for (const prop of obj.properties) {
            const name = nameOf(prop);
            if (name === 'statics' && prop.value.type === 'ObjectExpression') {
                for (const [receiver, published] of receivers) {
                    if (!receiver.endsWith('.prototype')) continue;
                    for (const field of prop.value.properties) {
                        const key = nameOf(field);
                        if (key) site(receiver.slice(0, -10)+'.'+key, field.value, field, [published]);
                    }
                }
            } else if (name && !['ctor','constructor','extends','editor','mixins','properties','name','statics'].includes(name)
                       && prop.value.type === 'FunctionExpression') {
                for (const [receiver, published] of receivers) site(receiver+'.'+name, prop.value, prop, [published]);
            }
        }
    }
    const protos = new Map();
    for (const [ctor, receivers] of classes) {
        protos.set(ctor+'.prototype', receivers);
        const init = declarations.get(ctor) ?? last(assignments.find(a => path(a.left) === ctor)?.right);
        if (path(init?.callee) === 'cc.Class') config(init.arguments[0], receivers);
    }
    for (const [id, init] of declarations) {
        const receivers = protos.get(path(init));
        if (receivers && !writes.has(id)) protos.set(id, receivers);
    }
    function project(prototype, obj, member) {
        for (const [receiver, published] of protos.get(prototype) || []) {
            if (member) site(receiver+'.'+member, obj, obj, [published]);
            else if (obj?.type === 'ObjectExpression') for (const prop of obj.properties) {
                const key = nameOf(prop);
                if (key && key !== 'constructor') site(receiver+'.'+key, prop.value, prop, [published]);
            }
        }
    }
    for (const a of assignments) {
        const target = path(a.left);
        if (protos.has(target)) project(target, last(a.right));
        else if (a.left.type === 'MemberExpression' && target) project(path(a.left.object), last(a.right), target.split('.').pop());
    }
    function mixins(expr) {
        if (expr?.type === 'SequenceExpression') expr.expressions.forEach(mixins);
        else if (expr?.type === 'CallExpression' && path(expr.callee) === 'cc.js.mixin') {
            for (const obj of expr.arguments.slice(1)) project(path(expr.arguments[0]), obj);
        }
    }
    for (const stmt of factory.body.body) if (stmt.type === 'ExpressionStatement') mixins(stmt.expression);
};

// Arrow functions share their enclosing receiver. Ordinary nested functions and
// classes have different receivers and cannot identify dependencies of this method.
module.exports.receiverCalls = function receiverCalls(fn, kids, span) {
    const calls=[];
    function visit(node) {
        if (['FunctionExpression','FunctionDeclaration','ClassExpression','ClassDeclaration'].includes(node.type)) return;
        if (node.type==='CallExpression' && node.callee.type==='MemberExpression') {
            const callee=node.callee;
            const member=callee.computed ? callee.property.value : callee.property.name;
            if (callee.object.type==='ThisExpression' && typeof member==='string') {
                calls.push({member,evidence:span(callee)});
            }
        }
        for (const child of kids(node)) visit(child);
    }
    visit(fn.body);
    return calls;
};
