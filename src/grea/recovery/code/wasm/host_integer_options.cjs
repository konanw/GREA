'use strict';

// Match the entire expression of a zero-argument i32 import and its source configuration literal.
module.exports = function projectOptions(ctx) {
    const {spec,boundImport,report,one,need,key,dotted,original,span}=ctx;
    const {globalName,objectName,def,bind}=require('./host_options_source.cjs')(ctx);
    report.options={global:globalName,object:objectName,initializerModule:spec.initializerModule,
        declaration:span(def),assignment:span(bind)};
    const defaults=Object.create(null), calls=[];
    function literal(n) {
        const v = n?.type==='Literal' ? n.value :
            n?.type==='UnaryExpression' && n.operator==='-' && n.argument.type==='Literal' ? -n.argument.value : undefined;
        need(Number.isInteger(v) && (v|0)===v,'Expected a signed Int32 source literal'); return v;
    }
    for (const row of spec.imports) {
        const {wrapper,entry}=boundImport(row);
        const [variable, result]=wrapper.body.body;
        need(!wrapper.async && !wrapper.generator && wrapper.params.length===0 && wrapper.body.body.length===2 &&
            variable.type==='VariableDeclaration' && result.type==='ReturnStatement' && wrapper.id.name!==globalName,
            'Expected a complete parameterless configuration getter');
        const defs=variable.declarations;
        need(defs.every(d=>d.id.type==='Identifier' && d.id.name!==globalName) && new Set(defs.map(d=>d.id.name)).size===defs.length &&
            dotted(defs.at(-1).init)===spec.optionsObject,'Unbound getter configuration');
        const cfg=defs.at(-1).id.name, expr=result.argument;
        let access, fallback;
        if (defs.length===1 && expr.type==='ConditionalExpression' && expr.test.name===cfg) {
            access=expr.consequent;fallback=literal(expr.alternate);
        } else {
            need(defs.length===2 && expr.type==='SequenceExpression' && expr.expressions.length===2,'Unsupported getter return');
            const [test,ret]=expr.expressions, dest=defs[0].id.name, set=test.right;
            need(test.type==='LogicalExpression' && test.operator==='&&' && test.left.name===cfg &&
                set.type==='AssignmentExpression' && set.operator==='=' && set.left.name===dest && ret.name===dest,
                'Unproved getter assignment or result');
            access=set.right;fallback=literal(defs[0].init);
        }
        need(access.type==='MemberExpression' && !access.computed && access.object.name===cfg && access.property.type==='Identifier',
            'Expected one configuration property');
        const field=access.property.name, prop=one(def.init.properties.filter(p=>key(p)===field),'Initial configuration '+field);
        const initial=literal(prop.value);
        defaults[field]=initial;
        entry.option={field,initial,absent:fallback,initializer:span(prop)};
        report.imports.push(entry);
        calls.push(JSON.stringify(row.module+'.'+row.name)+':function(){var host=typeof root['+JSON.stringify(globalName)+
            ']==="undefined"?initial:root['+JSON.stringify(globalName)+'];return (function('+globalName+'){return ('+
            original(wrapper)+')()|0;})(host);}');
    }
    return '(function(root){var initial={'+JSON.stringify(objectName)+':'+JSON.stringify(defaults)+'};return {'+calls.join(',')+'};})(globalThis)\n';
};
