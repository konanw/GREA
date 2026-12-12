// Creator 3 exports modules through System.register. Recover exact module declarations and
// self-contained engine methods from native classes and the Babel ES5 class form.
'use strict';
const fs=require('node:fs'), crypto=require('node:crypto'), acorn=require('./acorn.cjs');
const {walk,freeNames}=require('./cocos-engine-scope.cjs');
const raw=fs.readFileSync(0), source=new TextDecoder('utf8',{fatal:true,ignoreBOM:true}).decode(raw);
const ast=acorn.parse(source,{ecmaVersion:'latest',sourceType:'module',allowReturnOutsideFunction:true});
const offsets=require('./source-offsets.cjs')(source), modules=[], imports=[], candidates=[], containers=[];
const std=new Set('undefined NaN Infinity Math Number Object Array String Boolean Error TypeError RangeError ArrayBuffer Float32Array Float64Array Uint8Array Uint16Array Uint32Array Int8Array Int16Array Int32Array parseInt parseFloat isNaN isFinite'.split(' '));
const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
function* kids(n){for(const v of Object.values(n)){if(Array.isArray(v)){for(const c of v)if(c?.type)yield c;}else if(v?.type)yield v;}}
const span=n=>({start:offsets[n.start],end:offsets[n.end],sha256:hash(raw.subarray(offsets[n.start],offsets[n.end]))});
const key=n=>n?.type==='Identifier'?n.name:n?.type==='Literal'?n.value:null;
const field=(n,owner,name)=>n?.type==='MemberExpression' && !n.computed && n.object.name===owner && n.property.name===name;
const fn=n=>n && ['FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'].includes(n.type);
function pure(owner, receiver, name, func, module, evidence) {
    if (!fn(func) || func.async || func.generator || !/^[a-zA-Z_$][\w$]*$/.test(name) || name.startsWith('_') || name==='constructor') return;
    if ([...freeNames(func,kids)].some(id=>!std.has(id)))return;
    if ([...walk(func.body,kids)].some(n=>n.type==='Super'||n.type==='PrivateIdentifier'||n.type==='MetaProperty'))return;
    const method=func.type==='ArrowFunctionExpression' ? source.slice(func.start,func.end) :
        'function('+func.params.map(p=>source.slice(p.start,p.end)).join(',')+')'+source.slice(func.body.start,func.body.end);
    candidates.push({owner,receiver,name,module,code:method,evidence:span(evidence),valueEvidence:span(func)});
}
function classBody(label, node, module, site) {
    if (node?.type==='ClassExpression' || node?.type==='ClassDeclaration'){
        for(const m of node.body.body)if(m.type==='MethodDefinition' && m.kind==='method' && !m.computed)
            pure(label,m.static?'static':'instance',key(m.key),m.value,module,site);
        return;
    }
    const body=node?.type==='CallExpression' && fn(node.callee) && node.callee.body;
    if (body?.type!=='BlockStatement')return;
    const returns=body.body.filter(s=>s.type==='ReturnStatement'),cls=returns.length===1&&returns[0].argument?.name;
    if(!cls || !body.body.some(s=>s.type==='FunctionDeclaration' && s.id.name===cls))return;
    const protos=new Set();
    for(const s of body.body)if(s.type==='VariableDeclaration')for(const d of s.declarations)
        if(d.id.type==='Identifier' && field(d.init,cls,'prototype'))protos.add(d.id.name);
    for(const s of body.body)if(s.type==='ExpressionStatement'){
        const e=s.expression;
        if(e.type!=='AssignmentExpression' || e.operator!=='=' || e.left.type!=='MemberExpression' || e.left.computed)continue;
        const o=e.left.object, receiver=o.name===cls?'static':protos.has(o.name)||field(o,cls,'prototype')?'instance':null;
        if(receiver)pure(label,receiver,key(e.left.property),e.right,module,e);
    }
}
function localNames(func) {
    const names=new Set(func.params.filter(p=>p.type==='Identifier').map(p=>p.name));
    for(const n of walk(func.body,kids,true)) {
        if(n.type==='VariableDeclarator' && n.id.type==='Identifier')names.add(n.id.name);
        if((n.type==='FunctionDeclaration'||n.type==='ClassDeclaration') && n.id)names.add(n.id.name);
    }
    return names;
}
function registration(call,values=new Map(),origin=null,context=null) {
    if (call?.type!=='CallExpression' || !field(call.callee,'System','register'))return false;
    const literal=n=>n?.type==='Identifier'?values.get(n.name):n?.value;
    const args=call.arguments, named=args.length===3, id=named?literal(args[0]):null, deps=args.at(-2),factory=args.at(-1);
    if((named && typeof id!=='string') || !(named || args.length===2) || deps?.type!=='ArrayExpression' ||
        !deps.elements.every(n=>typeof literal(n)==='string') || !fn(factory))return false;
    const module={id,dependencies:deps.elements.map(literal),factory:span(factory),registration:span(call),exports:[],reexports:[]};
    module.generatorCount=0;
    for(const n of walk(factory,kids))if(fn(n) && n.generator)module.generatorCount++;
    if(context){
        if(context.id)module.container=context.id;
        const free=freeNames(factory,kids), captures=[], unsupported=[];
        for(const name of free){
            if(context.bindings.has(name)){
                const binding=context.bindings.get(name);
                if(binding)captures.push({name,request:binding.request,evidence:span(binding.node)});
                else unsupported.push(name);
            }
            if(context.outer?.has(name))unsupported.push(name);
        }
        if(captures.length)module.captures=captures;
        if(unsupported.length)module.unsupportedCaptures=[...new Set(unsupported)].sort();
    }
    if(origin)module.aliasEvidence=span(origin);
    modules.push(module);
    const name=factory.params[0]?.name;
    const ret=factory.body.body?.filter(s=>s.type==='ReturnStatement');
    const result=ret?.length===1 && ret[0].argument;
    const execute=result?.properties?.find(p=>key(p.key)==='execute')?.value;
    const setters=result?.properties?.find(p=>key(p.key)==='setters')?.value;
    for(const [i,setter] of (setters?.elements || []).entries()){
        const param=setter?.params?.[0]?.name;
        if(!param || !name || !module.dependencies[i])continue;
        for(const n of walk(setter.body,kids,true)){
            if(n.type!=='CallExpression' || n.callee.name!==name || n.arguments[0]?.type!=='ObjectExpression')continue;
            for(const prop of n.arguments[0].properties){
                const from=prop.value;
                if(from?.type==='MemberExpression' && !from.computed && from.object.name===param && key(prop.key))
                    module.reexports.push({public:key(prop.key),imported:key(from.property),from:module.dependencies[i],location:span(prop)});
            }
        }
    }
    if(!fn(execute))return true;
    const body=execute.body.body || [];
    const nested=body.flatMap(s=>s.type==='ExpressionStatement' && s.expression.type==='SequenceExpression'
        ? s.expression.expressions : s.type==='ExpressionStatement' ? [s.expression] : []);
    if(!localNames(factory).has('System') && !localNames(execute).has('System') &&
       body.length && body.every(s=>s.type==='ExpressionStatement') && nested.length &&
       nested.every(c=>c.type==='CallExpression' && field(c.callee,'System','register'))){
        const outer=new Set([...(context?.outer || []),...localNames(factory),...localNames(execute)]);
        module.registrationOnly=nested.every(c=>registration(c,new Map(),null,{...(context || {id:null,bindings:new Map()}),outer}));
        return true;
    }
    const locals=new Map();
    for(const s of [...factory.body.body,...body]){
        if(['FunctionDeclaration','ClassDeclaration'].includes(s.type))locals.set(s.id.name,s);
        if(s.type==='VariableDeclaration')for(const v of s.declarations)if(v.id.name && v.init)locals.set(v.id.name,v.init);
    }
    function value(label,v,site){
        if(typeof label!=='string'||!/^[A-Za-z_$][\w$]*$/.test(label))return;
        module.exports.push(label);
        if(v?.type==='AssignmentExpression' && v.operator==='=')v=v.right;
        if(v?.type==='Identifier')v=locals.get(v.name);
        if(fn(v))pure('','function',label,v,id || context?.id,site);
        else classBody(label,v,id || context?.id,site);
    }
    if(name)for(const n of walk(execute.body,kids,true)){
        if(n.type!=='CallExpression' || n.callee.name!==name)continue;
        if(n.arguments[0]?.type==='ObjectExpression'){
            for(const p of n.arguments[0].properties)value(key(p.key),p.value,p);
        }else value(n.arguments[0]?.value,n.arguments[1],n);
    }
    return true;
}
function scanExpression(c,values,origins,context){
    if(!c)return;
    if(c.type==='SequenceExpression'){
        for(const expression of c.expressions)scanExpression(expression,values,origins,context);
        return;
    }
    if(c.type==='AssignmentExpression' && c.operator==='=' && c.left.type==='Identifier'){
        const value=c.right.type==='Literal'?c.right.value:values.get(c.right.name);
        if(typeof value==='string'){values.set(c.left.name,value);origins.set(c.left.name,c);}
        else {values.delete(c.left.name);origins.delete(c.left.name);}
        return;
    }
    if(c.type!=='CallExpression')return;
    if(context?.bindings.has('System'))return;
    const deps=c.arguments.at(-2);
    const alias=[c.arguments[0],...(deps?.type==='ArrayExpression'?deps.elements:[])]
        .filter(a=>a?.type==='Identifier' && origins.has(a.name));
    const before=modules.length;
    if(registration(c,values,alias.length?c:null,context)){
        if(alias.length)modules[before].aliasBindings=alias.map(a=>({name:a.name,value:values.get(a.name),evidence:span(origins.get(a.name))}));
        return;
    }
    if(field(c.callee,'System','import') && c.arguments.length===1 && typeof c.arguments[0].value==='string'){
        imports.push({kind:context?'container-import':'entry',specifier:c.arguments[0].value,location:span(c),...(context?{container:context.id}:{})});return;
    }
    // The published bundle emits a literal alias list through a single registration callback.
    const list=c.callee, cb=c.arguments[0];
    if(!fn(list)||list.params.length!==1||c.arguments.length!==1||!fn(cb)||cb.body.body?.length!==1)return;
    const site=cb.body.body[0].expression;
    if(!field(site?.callee,'System','register'))return;
    for(const stmt of list.body.body){
        const op=stmt.expression;
        if(op?.type!=='CallExpression'||op.callee.name!==list.params[0].name||op.arguments.length!==cb.params.length||
           !op.arguments.every(a=>typeof a.value==='string'))continue;
        const outer=new Set([...(context?.outer || []),...list.params.map(p=>p.name),...cb.params.map(p=>p.name)]);
        registration(site,new Map(cb.params.map((p,i)=>[p.name,op.arguments[i].value])),op,
            {...(context || {id:null,bindings:new Map()}),outer});
    }
}
function scanBody(body,context){
    const values=new Map(),origins=new Map();
    for(const s of body){
        if(s.type==='ImportDeclaration'){imports.push({specifier:s.source.value,location:span(s)});continue;}
        if(s.type==='VariableDeclaration')for(const d of s.declarations){
            if(d.id.type==='Identifier' && typeof d.init?.value==='string'){
                values.set(d.id.name,d.init.value);origins.set(d.id.name,d);
            }
        }
        if(s.type==='ExpressionStatement')scanExpression(s.expression,values,origins,context);
    }
}
const definitions=new Set();
for(const s of ast.body){
    const call=s.expression, args=call?.arguments, factory=args?.[1];
    if(call?.type!=='CallExpression' || call.callee.name!=='define' || args.length!==2 ||
       typeof args[0]?.value!=='string' || !fn(factory) || factory.body.type!=='BlockStatement')continue;
    const bindings=new Map([...localNames(factory)].map(name=>[name,null]));
    const requireName=factory.params[0]?.name;
    for(const stmt of factory.body.body)if(stmt.type==='VariableDeclaration')for(const d of stmt.declarations){
        if(d.id.type==='Identifier' && d.init?.type==='CallExpression' && d.init.callee.name===requireName &&
           d.init.arguments.length===1 && typeof d.init.arguments[0]?.value==='string')
            bindings.set(d.id.name,{request:d.init.arguments[0].value,node:d.init});
    }
    // A shared wrapper variable written outside a module factory cannot be recreated
    // from its initializer alone. Keep the module pending instead of changing it.
    for(const n of walk(factory.body,kids,true)){
        const target=n.type==='AssignmentExpression'?n.left:n.type==='UpdateExpression'?n.argument:null;
        if(target?.type==='Identifier' && bindings.has(target.name))bindings.set(target.name,null);
    }
    const requires=[], dynamicRequires=[];
    let generatorCount=0;
    for(const n of walk(factory.body,kids))if(n.type==='CallExpression' && n.callee.name===requireName &&
       n.arguments.length===1){
        if(typeof n.arguments[0]?.value==='string')requires.push({request:n.arguments[0].value,evidence:span(n)});
        else dynamicRequires.push(span(n));
    }else if(fn(n) && n.generator)generatorCount++;
    const id=args[0].value;
    definitions.add(s);
    containers.push({id,factory:span(factory),declaration:span(call),requires,dynamicRequires,generatorCount});
    scanBody(factory.body.body,{id,bindings});
}
scanBody(ast.body,null);
const topLevel=ast.body.filter(stmt=>stmt.type!=='EmptyStatement');
const last=topLevel.at(-1);
const launch=last?.type==='ExpressionStatement' && last.expression;
if(launch?.type==='CallExpression' && !launch.optional && launch.callee.type==='Identifier' &&
   launch.callee.name==='require' && launch.arguments.length===1 && typeof launch.arguments[0].value==='string'){
    const specifier=launch.arguments[0].value;
    if(containers.filter(item=>item.id===specifier).length===1){
        const setup=topLevel.slice(0,-1).find(stmt=>!definitions.has(stmt));
        imports.push({kind:'commonjs-entry',specifier,location:span(launch),
                      ...(setup?{unconvertedSetup:{type:setup.type,location:span(setup)}}:{})});
    }
}
process.stdout.write(JSON.stringify({sourceSha256:hash(raw),modules,imports,candidates,containers}));
