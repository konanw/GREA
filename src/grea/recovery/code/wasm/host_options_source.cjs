'use strict';

// One unconditionally registered source configuration literal shared by host getters.
module.exports = function sourceOptions({spec,factory,frameworkScope,one,need,direct,owner,parents,key,dotted,locals}) {
    const [globalName,objectName]=spec.optionsObject.split('.');
    const initializer=factory(spec.initializerModule);
    function binds(n,name) {
        if (!n) return false;
        if (n.type==='Identifier') return n.name===name;
        if (n.type==='RestElement') return binds(n.argument,name);
        if (n.type==='AssignmentPattern') return binds(n.left,name);
        if (n.type==='ArrayPattern') return n.elements.some(v=>binds(v,name));
        return n.type==='ObjectPattern' && n.properties.some(p=>binds(p.value || p.argument,name));
    }
    function unshadowed(scope,name) {
        for (;scope;scope=owner(scope)) {
            const bindings=direct(scope,n=>['VariableDeclarator','FunctionDeclaration','ClassDeclaration','CatchClause'].includes(n.type));
            need(!(scope.params||[]).some(p=>binds(p,name)) && !bindings.some(n=>binds(n.id||n.param,name)) &&
                !direct(scope,n=>n.type==='AssignmentExpression' && binds(n.left,name) ||
                    n.type==='UpdateExpression' && binds(n.argument,name)).length, 'Shadowed configuration host '+name);
        }
    }
    unshadowed(initializer,globalName);unshadowed(frameworkScope,globalName);
    const bind=one(direct(initializer,n=>n.type==='AssignmentExpression' && n.operator==='=' && dotted(n.left)===spec.optionsObject),'Configuration assignment');
    let statement=bind;
    while (parents.get(statement)?.type==='SequenceExpression') statement=parents.get(statement);
    const registration=parents.get(statement);
    need(registration?.type==='ExpressionStatement' && parents.get(registration)===initializer.body,'Conditional configuration assignment');
    const def=one(locals(initializer).get(bind.right.name)||[],'Configuration object');
    need(def.type==='VariableDeclarator' && def.init?.type==='ObjectExpression' && def.end<bind.start &&
        parents.get(parents.get(def))===initializer.body && def.init.properties.every(p=>p.type==='Property' && !p.computed &&
        key(p)!=='__proto__' && p.kind==='init' && !p.method),'Unproved original configuration literal');
    need(parents.get(def).declarations.at(-1)===def &&
        initializer.body.body.indexOf(registration)===initializer.body.body.indexOf(parents.get(def))+1 &&
        (statement===bind || statement.expressions[0]===bind),'Configuration may change before registration');
    return {initializer,def,bind,statement,globalName,objectName,unshadowed};
};
