// Recover the original loader, dependency tuples and lexical captures as one linkable graph.
'use strict';
const fs=require('node:fs'), crypto=require('node:crypto'), acorn=require('./acorn.cjs');
const publishedMembers=require('./cocos-published-members.cjs');
const {walk,freeNames}=require('./cocos-engine-scope.cjs');
const raw=fs.readFileSync(0), source=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(raw);
const options={ecmaVersion:'latest',allowReturnOutsideFunction:true};
let ast;
try{ast=acorn.parse(source,options);}catch(error){ast=acorn.parse(source,{...options,sourceType:'module'});}
const offsets=require('./source-offsets.cjs')(source),hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const code=n=>source.slice(n.start,n.end);
const span=n=>({start:offsets[n.start],end:offsets[n.end],sha256:hash(raw.subarray(offsets[n.start],offsets[n.end]))});
const name=p=>p?.computed ? null : p?.key?.name ?? (p?.key?.type==='Literal' ? String(p.key.value) : null);
const dependencyValue=n=>['number','string'].includes(typeof n?.value) || (n?.type==='UnaryExpression' && n.operator==='void' && n.argument?.value===0);
const fn=n=>['FunctionExpression','ArrowFunctionExpression','FunctionDeclaration'].includes(n?.type);
function* kids(n) {
    for(const v of Object.values(n)) {
        if(Array.isArray(v)){for(const c of v)if(c?.type)yield c;}
        else if(v?.type)yield v;
    }
}
function dotted(n) {
    if(n?.type==='Identifier')return n.name;
    if(n?.type!=='MemberExpression')return null;
    const owner=dotted(n.object), k=n.computed ? n.property.value : n.property.name;
    return owner && typeof k==='string' && /^[A-Za-z_$][\w$]*$/.test(k) ? owner+'.'+k : null;
}
const language=new Set('undefined NaN Infinity Object Array String Boolean Number Function Math Date RegExp JSON Symbol Reflect Error TypeError RangeError ReferenceError SyntaxError EvalError URIError ArrayBuffer DataView Uint8Array Uint8ClampedArray Int8Array Int16Array Uint16Array Int32Array Uint32Array Float32Array Float64Array Set Map WeakSet WeakMap Promise parseInt parseFloat isNaN isFinite encodeURI decodeURI encodeURIComponent decodeURIComponent console'.split(' '));
function mayRebind(scope, binding, isGlobalObject) {
    const body=scope.type==='Program' ? scope : scope.body;
    function shadows(f) {
        if(f.id?.name===binding || f.params.some(p=>p.type==='Identifier' && p.name===binding))return true;
        for(const n of walk(f.body,kids,true)){
            if(n.type==='VariableDeclaration' && n.kind==='var' && n.declarations.some(d=>d.id.name===binding))return true;
            if(n.type==='FunctionDeclaration' && n.id?.name===binding)return true;
        }
        return false;
    }
    function containsTarget(n) {
        if(!n)return false;
        if(n.type==='Identifier')return n.name===binding;
        if(n.type==='MemberExpression')return false;
        if(n.type==='Property')return containsTarget(n.value);
        if(n.type==='AssignmentPattern')return containsTarget(n.left);
        return [...kids(n)].some(containsTarget);
    }
    function visit(n) {
        if(fn(n) && shadows(n))return false;
        if(isGlobalObject && n.type==='IfStatement'){
            let test=n.test;
            while(test.type==='LogicalExpression' && test.operator==='&&')test=test.left;
            // Non-strict global "this" is an object. A fallback guarded by !alias is unreachable.
            if(test.type==='UnaryExpression' && test.operator==='!' && test.argument?.name===binding)
                return visit(n.test) || !!n.alternate && visit(n.alternate);
        }
        if(['AssignmentExpression','UpdateExpression','ForOfStatement','ForInStatement'].includes(n.type) &&
           containsTarget(n.left || n.argument))return true;
        for(const c of kids(n))if(visit(c))return true;
        return false;
    }
    return visit(body);
}
function enclosingBindings(anc) {
    const out=new Map();
    for(const s of anc) {
        for(const p of s.params || []) if(p.name)out.set(p.name,null);
        for(const stmt of s.type==='Program' ? s.body : s.body.body || []) {
            if(stmt.type==='FunctionDeclaration' || stmt.type==='ClassDeclaration'){if(stmt.id)out.set(stmt.id.name,null);}
            if(stmt.type!=='VariableDeclaration')continue;
            for(const d of stmt.declarations)if(d.id.type==='Identifier'){
                const v=d.init,id=v?.arguments?.[0]?.value;
                const portable=dotted(v?.callee)==='require' && typeof id==='string' &&
                    /^(?:\.\.?\/)*@babel\/runtime\/helpers\/typeof(?:\.js)?$/.test(id);
                const body=v?.callee?.body?.body;
                const globalObject=s.type==='Program' && !s.body.some(st=>st.directive==='use strict') &&
                    v?.type==='CallExpression' && !v.arguments.length && v.callee.type==='FunctionExpression' &&
                    body.length===1 && body[0].type==='ReturnStatement' && body[0].argument?.type==='ThisExpression';
                const value=globalObject ? 'globalThis' : portable ? 'require("@babel/runtime/helpers/typeof")' :
                    v?.type==='Literal' && !v.regex && !v.bigint ? code(v) : null;
                out.set(d.id.name,value!==null && !mayRebind(s,d.id.name,globalObject) ? {code:value,evidence:span(d)} : null);
            }
        }
    }
    return out;
}
function inspect(factory, deps, outer) {
    const refs=freeNames(factory,kids), captured={},unknown=[],environment=[];
    for(const n of refs) {
        if(outer.has(n)) { if(outer.get(n)) captured[n]=outer.get(n); else unknown.push(n); }
        else if(n!=='cc' && !language.has(n))environment.push(n);
    }
    const allowCc=refs.has('cc') && !outer.has('cc');
    const publications=new Map(), allWrites=new Set(), globalReads=new Set(), externalWrites=new Set();
    const requireName=factory.params[0]?.name, imports=new Set();let dynamicImport=false;
    function visit(n,parent,top) {
        if(n.type==='CallExpression' && n.callee.type==='Identifier' && n.callee.name===requireName) {
            const id=n.arguments[0]?.value;
            if(['string','number'].includes(typeof id))imports.add(String(id));else dynamicImport=true;
        }
        if(n.type==='AssignmentExpression') {
            const path=dotted(n.left);
            if(path && allowCc && path.startsWith('cc.')){
                allWrites.add(path);
                if(top && n.operator==='=' && !publications.has(path))publications.set(path,span(n));
            }
            if(path?.includes('.') && language.has(path.split('.')[0]))externalWrites.add(path);
        }
        if(n.type==='MemberExpression' && parent?.object!==n && allowCc) {
            const path=dotted(n);
            const exportRead=top && parent?.type==='AssignmentExpression' && parent.right===n &&
                dotted(parent.left)===factory.params[1]?.name+'.exports' && publications.has(path);
            if(path?.startsWith('cc.') && !exportRead && !(parent?.type==='AssignmentExpression' && parent.left===n && parent.operator==='='))globalReads.add(path);
        }
        for(const c of kids(n))visit(c,n,top && (['BlockStatement','ExpressionStatement','SequenceExpression','VariableDeclaration','VariableDeclarator'].includes(n.type) ||
            n.type==='AssignmentExpression' && n.right===c));
    }
    visit(factory.body,null,true);
    return {captures:captured,unavailableCaptures:unknown.sort(),environment:environment.sort(),publications:Object.fromEntries(publications),
        writes:[...allWrites].sort(),ccReads:[...globalReads].sort(),externalWrites:[...externalWrites].sort(),
        imports:[...imports].sort(),dynamicImport,dependencies:Object.fromEntries(deps.properties.map(p=>[name(p),p.value.value ?? null]))};
}
function tableFor(n,anc) {
    if(n.type!=='CallExpression' || n.callee.type!=='FunctionExpression' || n.callee.params.length!==3 || n.arguments.length!==3)return null;
    const [t,cache,entry]=n.arguments;
    if(t?.type!=='ObjectExpression' || cache?.type!=='ObjectExpression' || cache.properties.length || entry?.type!=='ArrayExpression' ||
        !entry.elements.every(e=>['number','string'].includes(typeof e?.value)) || !t.properties.length)return null;
    const seen=new Set();
    for(const p of t.properties){
        const id=name(p),pair=p.value?.elements;
        if(!id || seen.has(id) || !pair || pair.length!==2 || !fn(pair[0]) || pair[1]?.type!=='ObjectExpression' ||
            !pair[1].properties.every(v=>name(v)!=null && dependencyValue(v.value)))return null;
        seen.add(id);
    }
    if(!entry.elements.every(e=>seen.has(String(e.value))))return null;
    const outer=enclosingBindings(anc);
    const modules=t.properties.map(p=>{
        const [f,d]=p.value.elements;
        return {id:name(p),...inspect(f,d,outer),sites:publishedMembers(f,{kids,code,span,language,outer}),evidence:span(f),tupleEvidence:span(p.value),tuple:code(p.value)};
    });
    const ccWrites=modules.filter(m=>Object.keys(m.publications).length);
    if(!ccWrites.length)return null;
    const loaderRefs=[...freeNames(n.callee,kids)];
    const loaderCaptures=loaderRefs.filter(r=>outer.has(r) && r!=='require');
    const missing=loaderRefs.filter(r=>r!=='require' && !language.has(r));
    return {evidence:span(t),engineVersionWrite:modules.some(m=>m.writes.includes('cc.ENGINE_VERSION')),loaderEvidence:span(n.callee),loader:code(n.callee),entry:entry.elements.map(e=>e.value),
        loaderUnavailable:[...new Set([...loaderCaptures,...missing])].sort(),modules};
}
const tables=[];
function visit(n,anc) {
    const table=tableFor(n,anc);
    if(table)tables.push(table);
    const next=(n.type==='Program' || fn(n)) ? [...anc,n] : anc;
    for(const c of kids(n))visit(c,next);
}
visit(ast,[]);
process.stdout.write(JSON.stringify({sourceSha256:hash(raw),tables}));
