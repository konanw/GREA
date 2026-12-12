'use strict';

// Project a pure host geometry query into a typed expression over one Unity screen snapshot.
// The caller proves the framework import and the unshadowed host name.
module.exports = function screenQuery(wrapper, spec, dotted) {
    function need(ok, detail) { if (!ok) throw Error('Screen query: ' + detail); }
    const identifier = /^[A-Za-z_$][\w$]*$/;
    const fields = ['height','safeArea','top','bottom'];
    need(Object.keys(spec).length === 5 && fields.every(k => identifier.test(spec[k]) && typeof spec[k] === 'string')
        && spec.height !== spec.safeArea && spec.top !== spec.bottom
        && typeof spec.query === 'string' && spec.query.split('.').length === 2
        && spec.query.split('.').every(n => identifier.test(n)), 'expected named snapshot and coordinate members');
    const locals = new Map();
    const body = wrapper.body.body;
    const first = body[0]?.type === 'VariableDeclaration' && body[0].declarations[0]?.init;
    need(first?.type === 'CallExpression' && dotted(first.callee) === spec.query && !first.arguments.length,
        'expected an unconditional original snapshot');
    const typed = (type, code, usesArea = false) => ({type, code, usesArea});
    function expr(n) {
        if (n.type === 'CallExpression') {
            need(n === first, 'expected one original snapshot call');
            return typed('snapshot', null);
        }
        if (n.type === 'Identifier') {
            need(locals.has(n.name), 'unbound local ' + n.name);
            return locals.get(n.name);
        }
        if (n.type === 'Literal') {
            if (n.value === null) return typed('null', null);
            need(Number.isSafeInteger(n.value) && Math.abs(n.value) <= 2147483647, 'unsupported literal');
            return typed('int', String(n.value));
        }
        if (n.type === 'MemberExpression' && !n.computed && n.property.type === 'Identifier') {
            const obj = expr(n.object), name = n.property.name;
            if (obj.type === 'snapshot' && name === spec.safeArea) return typed('area', null);
            if (obj.type === 'snapshot' && name === spec.height) return typed('number', '((double)height)');
            if (obj.type === 'area' && [spec.top,spec.bottom].includes(name)) {
                return typed('number', '((double)height - area.Value.' + (name === spec.top ? 'yMax' : 'yMin') + ')', true);
            }
        }
        if (n.type === 'BinaryExpression' || n.type === 'LogicalExpression') {
            const a = expr(n.left), b = expr(n.right), op = n.operator;
            if (['==','!='].includes(op) && [a.type,b.type].sort().join(',') === 'area,null')
                return typed('bool', op === '!=' ? 'area.HasValue' : '!area.HasValue', true);
            const numeric = t => ['int','number'].includes(t);
            if (numeric(a.type) && numeric(b.type) && ['==','===','!=','!==','<','>','<=','>='].includes(op))
                return typed('bool','(' + a.code + ' ' + op.replace('===','==').replace('!==','!=') + ' ' + b.code + ')', a.usesArea || b.usesArea);
            if (a.type === 'bool' && b.type === 'bool' && ['&&','||'].includes(op))
                return typed('bool','(' + a.code + ' ' + op + ' ' + b.code + ')', a.usesArea || b.usesArea);
        }
        if (n.type === 'ConditionalExpression') {
            const test = expr(n.test), yes = expr(n.consequent), no = expr(n.alternate);
            need(test.type === 'bool' && [yes.type,no.type].every(t=>['int','number'].includes(t)), 'conditional types');
            return typed(yes.type === no.type ? yes.type : 'number', '(' + test.code + ' ? ' + yes.code + ' : ' + no.code + ')',
                test.usesArea || yes.usesArea || no.usesArea);
        }
        throw Error('Unsupported screen expression ' + n.type);
    }
    const declarations = [];
    need(!wrapper.async && !wrapper.generator && !wrapper.params.length && body.length && body.length <= 32
        && body.at(-1).type === 'ReturnStatement', 'expected a synchronous no-argument result');
    for (const stmt of body.slice(0,-1)) {
        need(stmt.type === 'VariableDeclaration', 'additional source effects');
        for (const d of stmt.declarations) {
            need(d.id.type === 'Identifier' && !locals.has(d.id.name) && d.id.name !== spec.query.split('.')[0]
                && d.init && locals.size < 64, 'invalid or shadowed binding');
            const val = expr(d.init);
            if (val.code !== null) {
                const name = 'value' + declarations.length;
                declarations.push('var ' + name + ' = ' + val.code + ';');
                locals.set(d.id.name, typed(val.type, name, val.usesArea));
            } else locals.set(d.id.name, val);
        }
    }
    const result = expr(body.at(-1).argument);
    need(result.type === 'int' && result.usesArea, 'expected an integer screen predicate');
    return [...declarations, 'return ' + result.code + ';'];
};
