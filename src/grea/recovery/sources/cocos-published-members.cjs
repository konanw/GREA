// Project independent member assignments at any depth. Only immutable primitive
// captures may be lifted out of a factory; identity-bearing captures stay in its graph.
'use strict';
const {freeNames,walk}=require('./cocos-engine-scope.cjs');
module.exports=function publishedMembers(factory,{kids,code,span,language,outer}) {
    const assignments=[], declarations=new Map(), writes=new Set(), alias=new Map(), sites=[];
    const path=n=>{
        if(n?.type==='Identifier')return n.name;
        if(n?.type!=='MemberExpression')return null;
        const p=path(n.object), k=n.computed ? n.property.value : n.property.name;
        return p && typeof k==='string' && /^[A-Za-z_$][\w$]*$/.test(k) ? p+'.'+k : null;
    };
    function expression(n){
        if(n?.type==='SequenceExpression'){n.expressions.forEach(expression);return;}
        if(n?.type==='AssignmentExpression' && n.operator==='='){assignments.push(n);expression(n.right);}
    }
    for(const stmt of factory.body.body || []){
        if((stmt.type==='FunctionDeclaration' || stmt.type==='ClassDeclaration') && stmt.id)
            declarations.set(stmt.id.name,null);
        if(stmt.type==='VariableDeclaration')for(const d of stmt.declarations) {
            if(d.id.type==='Identifier')declarations.set(d.id.name,declarations.has(d.id.name)?null:d.init);
            expression(d.init);
        }
        if(stmt.type==='ExpressionStatement')expression(stmt.expression);
    }
    if(outer.has('cc') || declarations.has('cc') || factory.params.some(p=>p.name==='cc'))return [];
    for(const n of walk(factory.body,kids))if(n.type==='AssignmentExpression' || n.type==='UpdateExpression'){
        const dest=n.left || n.argument;if(dest?.type==='Identifier')writes.add(dest.name);
    }
    function map(name,target) {
        if(!name || name.includes('.') || !target?.startsWith('cc.') || name==='cc' || writes.has(name))return;
        if(!alias.has(name))alias.set(name,target);else if(alias.get(name)!==target)alias.set(name,null);
    }
    function canonical(n) {
        const key=path(n);
        if(!key)return null;
        if(key==='cc' || key.startsWith('cc.'))return key;
        const [root,...parts]=key.split('.'), first=alias.get(root);
        return first ? [first,...parts].join('.') : null;
    }
    for(const a of assignments){
        const dst=path(a.left);let rhs=a.right;
        while(rhs?.type==='AssignmentExpression' && rhs.operator==='=')rhs=rhs.right;
        if(dst?.startsWith('cc.') && rhs?.type==='Identifier')map(rhs.name,dst);
    }
    for(let last=-1;last!==alias.size;){
        last=alias.size;
        for(const [name,init] of declarations)map(name,canonical(init));
    }
    const literal=n=>n && (n.type==='Literal' && !n.regex && !n.bigint ||
        n.type==='UnaryExpression' && ['!','+','-','~','void'].includes(n.operator) && literal(n.argument) ||
        n.type==='BinaryExpression' && literal(n.left) && literal(n.right));
    function site(dest,n,evidence,linked=[]) {
        if(!dest || !/^cc\.[\w$]+\./.test(dest) || !n || /\.(?:constructor|__proto__)(?:\.|$)/.test(dest))return;
        if(n.type==='Identifier' && declarations.has(n.name) && !writes.has(n.name)){
            const init=declarations.get(n.name);
            if(init && (literal(init) || init.type==='FunctionExpression'))site(dest,init,evidence,[...linked,span(init)]);
            return;
        }
        if(n.type==='ObjectExpression'){
            for(const p of n.properties){
                const k=p.computed ? p.key?.value : p.key?.name ?? p.key?.value;
                if(p.type==='Property' && p.kind==='init' && typeof k==='string' && /^[A-Za-z_$][\w$]*$/.test(k))site(dest+'.'+k,p.value,p,[...linked,span(evidence)]);
            }
            return;
        }
        let expr;
        if(literal(n))expr=code(n);
        else if(n.type==='FunctionExpression'){
            const captures=[];
            for(const id of freeNames(n,kids)){
                if(declarations.has(id)){
                    const init=declarations.get(id);
                    if(writes.has(id) || !literal(init))return;
                    captures.push('var '+id+'='+code(init)+';');linked.push(span(init));
                }else if(outer.has(id) || factory.params.some(p=>p.name===id) || !(id==='cc' || language.has(id)))return;
            }
            expr=captures.length?'(function(){'+captures.join('')+'return '+code(n)+';})()':code(n);
        }else return;
        sites.push({path:dest,kind:n.type==='FunctionExpression'?'function':'scalar',code:expr,
            evidence:span(evidence),valueEvidence:span(n),linkedSources:linked,
            ...(n.type==='FunctionExpression' ? {receiverCalls:require('./creator24-class-members.cjs').receiverCalls(n,kids,span)} : {})});
    }
    for(const a of assignments) {
        const dest=canonical(a.left);
        let rhs=a.right;
        while(rhs?.type==='AssignmentExpression' && rhs.operator==='=')rhs=rhs.right;
        if(dest && dest.startsWith('cc.') && rhs?.type==='ObjectExpression'){
            for(const p of rhs.properties){
                const k=p.computed ? p.key?.value : p.key?.name ?? p.key?.value;
                if(p.type==='Property' && p.kind==='init' && typeof k==='string' && /^[A-Za-z_$][\w$]*$/.test(k))site(dest+'.'+k,p.value,p);
            }
        }else site(dest,rhs,a);
    }
    for(const [id,src] of declarations)if(alias.get(id) && src?.type==='ObjectExpression'){
        for(const p of src.properties){
            const k=p.computed ? p.key?.value : p.key?.name ?? p.key?.value;
            if(p.type==='Property' && p.kind==='init' && typeof k==='string' && /^[A-Za-z_$][\w$]*$/.test(k))site(alias.get(id)+'.'+k,p.value,p);
        }
    }
    require('./creator24-class-members.cjs')(factory, {path, assignments, declarations, writes,
        site: (dest, value, evidence, publications) => site(dest, value, evidence, publications.map(span))});
    return sites;
};
