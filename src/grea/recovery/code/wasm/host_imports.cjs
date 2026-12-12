'use strict';
// Static projection of selected original import wrappers. This process never evaluates the bundle.
const fs = require('node:fs');
const path = require('node:path').posix;
const crypto = require('node:crypto');
const acorn = require(process.env.GREA_ACORN_FILE);
function need(ok, why) { if (!ok) throw Error(why); }
function one(values, why) { need(values.length === 1, why + ' (' + values.length + ')'); return values[0]; }
function children(node) {
    return Object.values(node).flatMap(v => Array.isArray(v) ? v : [v]).filter(v => v && typeof v.type === 'string');
}
function walk(node, test, result = []) {
    if (test(node)) result.push(node);
    for (const child of children(node)) walk(child, test, result);
    return result;
}
function dotted(n) {
    if (n?.type === 'Identifier') return n.name;
    if (n?.type === 'MemberExpression' && (!n.computed || n.property.type === 'Literal')) {
        const base = dotted(n.object);
        if (base) return base + '.' + (n.computed ? n.property.value : n.property.name);
    }
    return null;
}
const fn = n => n && ['FunctionDeclaration','FunctionExpression','ArrowFunctionExpression'].includes(n.type);
const key = p => p.computed ? undefined : (p.key?.name ?? p.key?.value);
const hash = b => crypto.createHash('sha256').update(b).digest('hex');
const raw = fs.readFileSync(process.argv[2]);
const text = raw.toString('utf8');
need(Buffer.from(text).equals(raw) && acorn.version === '8.15.0', 'UTF-8 and pinned Acorn required');
const spec = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const ast = acorn.parse(text, {ecmaVersion:'latest', allowReturnOutsideFunction:true});
const parents = new Map();
(function visit(n) { for (const child of children(n)) { parents.set(child,n); visit(child); } })(ast);
const original = n => text.slice(n.start,n.end);
function span(n) {
    const start = Buffer.byteLength(text.slice(0,n.start)), bytes = Buffer.from(original(n));
    return {start,end:start+bytes.length,sha256:hash(bytes)};
}
function owner(n) {
    let p = parents.get(n);
    while (p && !fn(p) && p.type !== 'Program') p = parents.get(p);
    return p;
}
function direct(n, test) { return walk(n,test).filter(v=>owner(v) === n); }
const factories = new Map();
for (const call of walk(ast,n=>n.type==='CallExpression' && dotted(n.callee)==='define')) {
    const [id, factory] = call.arguments;
    if (typeof id?.value !== 'string' || !fn(factory)) continue;
    need(!factories.has(id.value),'Duplicate module ' + id.value);
    factories.set(id.value,factory);
}
function factory(id) {
    need(factories.has(id), 'Unknown original module ' + id);
    const f = factories.get(id);
    need(f.params.map(p=>p.name).join(',') === 'require,module,exports', 'Unsupported module factory ' + id);
    return f;
}
function required(id, request) {
    const name = request.startsWith('.') ? path.normalize(path.join(path.dirname(id),request)) : request;
    const found = [name,name+'.js',name+'/index.js'].find(k=>factories.has(k));
    need(found, 'Unresolved module ' + id + ' -> ' + request);
    return found;
}
const literalRequire = n => n.type === 'CallExpression' && dotted(n.callee) === 'require';
function importsOf(module, expression) {
    return walk(expression,literalRequire).map(c=>{
        need(c.arguments.length === 1 && typeof c.arguments[0].value === 'string','Dynamic require in ' + module);
        return [c.arguments[0].value, required(module,c.arguments[0].value)];
    });
}
function locals(f) {
    const defs = new Map();
    for (const n of direct(f,n=>n.type==='VariableDeclarator'||n.type==='FunctionDeclaration')) {
        if (!n.id?.name) continue;
        if (!defs.has(n.id.name)) defs.set(n.id.name,[]);
        defs.get(n.id.name).push(n);
    }
    return defs;
}
function uses(n) {
    // Only simple function parameters and lexical bindings are supported in selected SDK expressions.
    const result = new Set();
    function scan(node, scope) {
        if (fn(node)) {
            scope = new Set(scope);
            if (node.id) scope.add(node.id.name);
            for (const p of node.params) { need(p.type==='Identifier','Unsupported selected JS parameter'); scope.add(p.name); }
            for (const v of direct(node,n=>n.type==='VariableDeclarator'||n.type==='FunctionDeclaration')) {
                need(v.id?.name, 'Unsupported local declaration'); scope.add(v.id.name);
            }
            scan(node.body,scope);
        } else if (node.type==='MemberExpression') {
            scan(node.object,scope); if (node.computed) scan(node.property,scope);
        } else if (node.type==='Property') {
            if (node.computed) scan(node.key,scope); scan(node.value,scope);
        } else if (node.type==='VariableDeclarator') {
            if (node.init) scan(node.init,scope);
        } else if (node.type==='Identifier') {
            if (!scope.has(node.name)) result.add(node.name);
        } else {
            for (const c of children(node)) scan(c,scope);
        }
    }
    scan(n,new Set()); return result;
}

const framework = factory(spec.frameworkModule);
const tableDecl = one(walk(framework,n=>n.type==='VariableDeclarator' && n.id.name===spec.importTable && n.init?.type==='ObjectExpression'),'WASM import table');
const frameworkScope = owner(tableDecl);
const fwFunctions = direct(frameworkScope,n=>n.type==='FunctionDeclaration');
const frameDefs=locals(frameworkScope);
const descriptor = n => n?.computed ? n.property.value : n?.property?.name;
const writesByScope=new Map();
function unchanged(scope,name) {
    if (!writesByScope.has(scope)) {
        const updates=direct(scope,n=>n.type==='AssignmentExpression' || n.type==='UpdateExpression');
        writesByScope.set(scope,new Set(updates.map(n=>(dotted(n.left || n.argument) || '').split('.')[0])));
    }
    return !writesByScope.get(scope).has(name);
}
function fwFunction(name) { return one(fwFunctions.filter(f=>f.id.name===name),'Framework function ' + name); }
const assign = (f,to) => direct(f,n=>n.type==='AssignmentExpression' && n.operator==='=' && dotted(n.left)===to);
const report = {schemaVersion:1,sourceSha256:hash(raw),imports:[],moduleBindings:Object.create(null)};
function boundImport(row) {
    if (!Object.hasOwn(report.moduleBindings,row.module)) {
        const decl = one(walk(frameworkScope,n=>n.type==='VariableDeclarator' && n.init?.type==='ObjectExpression' &&
            n.init.properties.some(p=>key(p)===row.module && dotted(p.value)===spec.importTable)), 'Imported WASM module '+row.module);
        const scope=owner(decl);
        const use=direct(scope,n=>n.type==='CallExpression' && dotted(n.callee)==='Module.instantiateWasm' &&
            n.arguments[0]?.name===decl.id.name);
        need(use.length>0 && owner(scope)===frameworkScope && !locals(scope).has(spec.importTable) &&
            !scope.params.some(p=>p.name===spec.importTable) && unchanged(scope,decl.id.name) &&
            unchanged(frameworkScope,spec.importTable),'Unbound WASM instantiation '+row.module);
        const member = one(decl.init.properties.filter(p=>key(p)===row.module), 'Unique instantiated WASM module');
        need(dotted(member.value)===spec.importTable, 'Wrong module table');
        report.moduleBindings[row.module]=span(member);
    }
    const prop=one(tableDecl.init.properties.filter(p=>key(p)===row.name),'Import table member '+row.name);
    need(prop.kind==='init' && !prop.method && prop.value.type==='Identifier', 'Expected direct import binding');
    const wrapper=fwFunction(prop.value.name);
    need(unchanged(frameworkScope,wrapper.id.name),'Mutated import wrapper '+wrapper.id.name);
    const entry={...row,tableMember:span(prop),wrapper:wrapper.id.name,wrapperSource:span(wrapper),sdkMembers:[]};
    return {wrapper, entry};
}

if (spec.projection === 'import-contract') {
    const definitions = new Map();
    for (const row of spec.imports) {
        const {wrapper, entry} = boundImport(row);
        report.imports.push(entry);
        definitions.set(wrapper.id.name, original(wrapper));
    }
    fs.writeFileSync(process.argv[4], [...definitions.values()].join('\n')+'\n');
    fs.writeFileSync(process.argv[5], JSON.stringify(report,null,2)+'\n');
    process.exit(0);
}

if (['optional-host-calls','required-host-calls'].includes(spec.projection)) {
    const program = require('./host_optional_calls.cjs')({spec,report,boundImport,frameworkScope,fwFunction,frameDefs,
        original,one,need,dotted,span,locals,owner,direct,walk,key});
    fs.writeFileSync(process.argv[4],program);
    fs.writeFileSync(process.argv[5],JSON.stringify(report,null,2)+'\n');
    process.exit(0);
}

if (spec.projection === 'host-string-queries') {
    const program = require('./host_string_queries.cjs')({spec,report,acorn,boundImport,factory,frameworkScope,
        fwFunction,frameDefs,original,one,need,dotted,span,locals,owner,parents,direct,walk,key,unchanged});
    fs.writeFileSync(process.argv[4],program);
    fs.writeFileSync(process.argv[5],JSON.stringify(report,null,2)+'\n');
    process.exit(0);
}

if (spec.projection === 'integer-options') {
    const program = require('./host_integer_options.cjs')({spec,factory,frameworkScope,boundImport,report,one,need,direct,
        owner,parents,key,dotted,original,span,locals});
    fs.writeFileSync(process.argv[4],program);
    fs.writeFileSync(process.argv[5],JSON.stringify(report,null,2)+'\n');
    process.exit(0);
}

if (spec.projection === 'screen-geometry') {
    const projectScreen = require('./host_screen.cjs');
    const programs = new Map(), entries = [];
    need(typeof spec.screenInfo?.query === 'string', 'Expected a named screen snapshot');
    const host = spec.screenInfo.query.split('.')[0];
    function bindsHost(pattern) {
        if (!pattern) return false;
        switch (pattern.type) {
        case 'Identifier': return pattern.name === host;
        case 'RestElement': return bindsHost(pattern.argument);
        case 'AssignmentPattern': return bindsHost(pattern.left);
        case 'ArrayPattern': return pattern.elements.some(bindsHost);
        case 'ObjectPattern': return pattern.properties.some(p=>bindsHost(p.value || p.argument));
        default: return false;
        }
    }
    for (let scope=frameworkScope; scope; scope=owner(scope)) {
        const bindings = direct(scope, n=>['VariableDeclarator','ClassDeclaration','FunctionDeclaration',
            'CatchClause','ImportSpecifier','ImportDefaultSpecifier','ImportNamespaceSpecifier'].includes(n.type));
        need(!bindings.some(n=>bindsHost(n.id || n.param || n.local)) && !(scope.params || []).some(bindsHost)
            && unchanged(scope,host), 'Shadowed screen host ' + host);
    }
    for (const row of spec.imports) {
        const {wrapper, entry} = boundImport(row);
        need(wrapper.id.name !== host, 'Query wrapper shadows the host');
        entry.managedEvaluation = projectScreen(wrapper, spec.screenInfo, dotted);
        report.imports.push(entry);
        programs.set(wrapper.id.name, original(wrapper));
        entries.push(JSON.stringify(row.module+'.'+row.name)+':'+wrapper.id.name);
    }
    fs.writeFileSync(process.argv[4], '(function(){\n'+[...programs.values()].join('\n')+'\nreturn {'+entries.join(',')+'};\n})()\n');
    fs.writeFileSync(process.argv[5], JSON.stringify(report,null,2)+'\n');
    process.exit(0);
}

if (spec.projection==='callback-slots') {
    const slots = new Map(), wrappers = new Map();
    const checkedStorage = new Set();
    for (const row of spec.imports) {
        const {wrapper, entry} = boundImport(row);
        const [arg] = wrapper.params, [stmt] = wrapper.body.body;
        const expr = stmt?.expression, dest = expr?.left;
        need(!wrapper.async && !wrapper.generator && wrapper.params.length===1 && arg.type==='Identifier' &&
            wrapper.body.body.length===1 && stmt.type==='ExpressionStatement' && expr.type==='AssignmentExpression' &&
            expr.operator==='=' && expr.right.type==='Identifier' && expr.right.name===arg.name &&
            dest?.type==='MemberExpression' && !dest.computed && dest.object.type==='Identifier' &&
            dest.property.type==='Identifier' && dest.object.name!==arg.name, 'Expected a single callback slot assignment');
        const name=dest.object.name, property=dest.property.name;
        const decl=one(frameDefs.get(name)||[], 'Callback storage '+name);
        need(decl.type==='VariableDeclarator' && decl.init?.type==='ObjectExpression' &&
            parents.get(parents.get(decl))===frameworkScope.body &&
            parents.get(wrapper)===frameworkScope.body && unchanged(frameworkScope,name) &&
            !frameworkScope.params.some(p=>p.name===name) && wrapper.id.name!==name, 'Ambiguous callback storage');
        need(decl.init.properties.every(p=>p.type==='Property' && !p.computed && key(p)!=='__proto__'),
            'Unresolved callback storage properties');
        const field=one(decl.init.properties.filter(p=>key(p)===property), 'Callback storage property '+property);
        need(field.kind==='init' && !field.method && !field.shorthand && field.value.type==='Literal' &&
            (field.value.value===null || field.value.value===0), 'Expected an initially empty callback slot');
        if (!checkedStorage.has(decl)) {
            // An escaping container can acquire a setter/proxy or be rebound. Accept only
            // its declaration and ordinary direct member access, even in nested functions.
            for (const use of walk(frameworkScope,n=>n.type==='Identifier' && n.name===name)) {
                const parent=parents.get(use);
                if (use===decl.id || (parent.type==='MemberExpression' && !parent.computed && parent.property===use) ||
                    (parent.type==='Property' && !parent.computed && !parent.shorthand && parent.key===use)) continue;
                need(parent.type==='MemberExpression' && parent.object===use && !parent.computed &&
                    parent.property.name!=='__proto__' && parent.property.name!=='constructor',
                    'Callback storage escapes or is reassigned');
                const access=parents.get(parent);
                need(!(access.type==='UnaryExpression' && access.operator==='delete'), 'Callback storage property deleted');
            }
            checkedStorage.add(decl);
        }
        entry.storage={owner:name,property,definition:span(decl.id),initializer:span(field)};
        report.imports.push(entry);
        if (!slots.has(name)) slots.set(name,new Map());
        slots.get(name).set(property,original(field));
        wrappers.set(wrapper.id.name,original(wrapper));
    }
    const init=[...slots].map(([name,fields])=>'const '+name+'={'+[...fields.values()].join(',')+'};');
    const exposed=report.imports.map(r=>JSON.stringify(r.module+'.'+r.name)+':'+r.wrapper);
    const source='(function(){\n'+[...init,...wrappers.values()].join('\n')+'\nreturn {imports:{'+
        exposed.join(',')+'},storage:{'+[...slots.keys()].join(',')+'}};\n})()\n';
    fs.writeFileSync(process.argv[4],source);
    fs.writeFileSync(process.argv[5],JSON.stringify(report,null,2)+'\n');
    process.exit(0);
}

const sdk = factory(spec.sdkModule);
const namespace = one(assign(sdk,spec.sdkNamespace),'SDK namespace assignment');
const sdkDefs = locals(sdk);
need(unchanged(sdk,namespace.right.name),'SDK export mutated after declaration');
const root = one(sdkDefs.get(namespace.right.name)||[], 'SDK export initializer').init;
const providers = new Set([spec.sdkModule]), rootObjects = new Set();
const mergeImports = new Map(), providerAliases = new Map();
function collectSources(n) {
    if (n.type==='ObjectExpression') { rootObjects.add(n); return; }
    if (n.type==='CallExpression') {
        const decl = one(sdkDefs.get(n.callee.name)||[],'SDK merge function');
        need(decl.init && literalRequire(decl.init),'Unbound SDK merge helper');
        mergeImports.set(n.callee.name, decl.init);
        n.arguments.forEach(collectSources); return;
    }
    if (n.type==='MemberExpression' && dotted(n)?.endsWith('.default') && n.object.type==='Identifier') {
        const alias = one(sdkDefs.get(n.object.name)||[],'SDK module import');
        const id=one(importsOf(spec.sdkModule,alias.init),'SDK source module')[1];
        providers.add(id); providerAliases.set(n.object.name,id); return;
    }
    throw Error('Unsupported SDK composition at ' + n.start);
}
collectSources(root);
function exportedObject(id, name) {
    const f=factory(id);
    // An unselected module can use another export shape. A selected property must belong to its export.
    const candidates=walk(f,n=>n.type==='Property' && key(n)===name && fn(n.value) && owner(n)===f);
    if (!candidates.length) return [];
    if (id===spec.sdkModule) return candidates.filter(n=>rootObjects.has(parents.get(n)));
    const definitions=locals(f);
    const expressions=assign(f,'exports.default').map(a=>a.right).flatMap(v=>
        v.type==='Identifier' ? (definitions.get(v.name)||[]).map(d=>d.init) : [v]);
    return candidates.filter(n=>expressions.includes(parents.get(n)));
}
const selected = new Map(), fwSelected = new Map();
Object.assign(report,{namespace:span(namespace),sdkDependencies:{},supportFunctions:{},lexicalBindings:{}});
function sdkMember(name) {
    const [module,member]=one([...providers].flatMap(id=>exportedObject(id,name).map(p=>[id,p])),
        'Exported SDK method '+name);
    if (!selected.has(module)) selected.set(module,new Map());
    const methods=selected.get(module);
    if (!methods.has(name)) {
        methods.set(name,member);
        for (const expr of walk(member.value,n=>n.type==='MemberExpression')) {
            if (expr.object.type!=='ThisExpression' && ![spec.sdkReceiver,spec.sdkNamespace].includes(dotted(expr.object))) continue;
            need(parents.get(expr)?.type==='CallExpression' && parents.get(expr).callee===expr && descriptor(expr),
                'Unsupported dynamic SDK member in '+name);
            sdkMember(descriptor(expr));
        }
    }
    return {module,name,source:span(member)};
}
function frameworkClosure(wrapper, members, seen) {
    if (seen.has(wrapper)) return;
    seen.add(wrapper); fwSelected.set(wrapper.id.name,wrapper);
    for (const member of walk(wrapper,n=>n.type==='MemberExpression' && dotted(n.object)===spec.sdkReceiver)) {
        const call=parents.get(member);
        need(call?.type==='CallExpression' && call.callee===member && descriptor(member), 'Dynamic SDK call in '+wrapper.id.name);
        members.push(sdkMember(descriptor(member)));
    }
    for (const name of uses(wrapper)) {
        if (spec.targetBindings.includes(name) || !frameDefs.has(name)) continue;
        const decl=one(frameDefs.get(name),'Framework lexical dependency '+name);
        need(decl.type==='FunctionDeclaration','Unprovided framework lexical dependency '+name);
        frameworkClosure(decl,members,seen);
    }
}
for (const row of spec.imports) {
    const {wrapper, entry} = boundImport(row);
    frameworkClosure(wrapper,entry.sdkMembers,new Set());
    report.imports.push(entry);
}
need(spec.sdkReceiver.split('.').at(-1)===spec.sdkNamespace.split('.').at(-1), 'SDK namespace alias differs');
const support = new Set(spec.frameworkHelpers);
for (const name of support) frameworkClosure(fwFunction(name),[],new Set());
const sendAssign=one(assign(frameworkScope,'Module.SendMessage'),'Source Unity message transport');
const send=fwFunction(sendAssign.right.name);
fwSelected.set(send.id.name,send);
report.transport={assignment:span(sendAssign),definition:span(send)};
const dependencies = new Map(), edges = Object.create(null);
function registerDeps(id,expr) {
    edges[id] ??= Object.create(null);
    for (const [from,to] of importsOf(id,expr)) {
        edges[id][from]=to;
        if (dependencies.has(to)) continue;
        const f=factory(to); dependencies.set(to,f); registerDeps(to,f);
    }
}
for (const expr of mergeImports.values()) registerDeps(spec.sdkModule,expr);
const groups=[];
const standards=new Set(['arguments','undefined','NaN','Infinity','Array','Boolean','Date','Error','Function',
    'JSON','Map','Math','Number','Object','Reflect','RegExp','Set','String','Symbol','TypeError','parseInt']);
function checkGlobals(id, expression, localNames) {
    for (const name of uses(expression))
        need(localNames.has(name) || standards.has(name) || spec.targetBindings.includes(name),
            'Unbound lexical dependency '+id+' / '+name);
}
for (const [id, members] of selected) {
    const f=factory(id), definitions=locals(f), included=new Map();
    function include(name) {
        if (!definitions.has(name) || included.has(name)) return;
        const d=one(definitions.get(name), 'Ambiguous SDK local '+name);
        need(parents.get(d)?.type==='VariableDeclaration' ? parents.get(parents.get(d))===f.body : parents.get(d)===f.body,
            'Conditional SDK local '+name);
        included.set(name,d);
        const value=d.type==='FunctionDeclaration'? d : d.init;
        // Projection cannot discard an initialization or mutation of this binding elsewhere in the factory.
        const writes=direct(f,n=>(n.type==='AssignmentExpression'||n.type==='UpdateExpression') &&
            ((dotted(n.left||n.argument)||'').split('.')[0]===name));
        need(writes.length===0,'SDK local has additional initialization: '+name);
        if (value) { registerDeps(id,value); for (const other of uses(value)) include(other); }
    }
    for (const p of members.values()) { registerDeps(id,p.value); for (const name of uses(p.value)) include(name); }
    const decls=[...included.values()].sort((a,b)=>a.start-b.start);
    report.lexicalBindings[id]=decls.map(d=>({name:d.id.name,source:span(d)}));
    const names=new Set(['require',...included.keys()]);
    for (const d of decls) if(d.init || fn(d)) checkGlobals(id,d.init || d,names);
    for (const p of members.values()) checkGlobals(id,p.value,names);
    const source=decls.map(d=>d.type==='FunctionDeclaration'?original(d):parents.get(d).kind+' '+original(d)+';').join('\n');
    const props=[...members].map(([name,p])=>JSON.stringify(name)+':'+original(p.value)).join(',\n');
    groups.push('parts['+JSON.stringify(id)+']=(function(require){\n'+source+'\nreturn {'+props+'};\n})(resolve('+JSON.stringify(id)+'));');
}
for (const [id,f] of dependencies) {
    report.sdkDependencies[id]=span(f);
    checkGlobals(id,f,new Set());
}
function composition(n) {
    if (n.type==='ObjectExpression') {
        const props=n.properties.filter(p=>selected.get(spec.sdkModule)?.get(key(p))===p);
        return '{'+props.map(p=>JSON.stringify(key(p))+':parts['+JSON.stringify(spec.sdkModule)+']['+JSON.stringify(key(p))+']').join(',')+'}';
    }
    if (n.type==='CallExpression')
        return n.callee.name+'('+n.arguments.map(composition).join(',')+')';
    const id=providerAliases.get(n.object.name);
    return '(parts['+JSON.stringify(id)+'] || {})';
}
const compose='(function(require){'+[...mergeImports].map(([key,n])=>'const '+key+'='+original(n)+';').join('')+
    'return '+composition(root)+';})(resolve('+JSON.stringify(spec.sdkModule)+'))';
for (const [name,f] of fwSelected) report.supportFunctions[name]=span(f);
for (const f of fwSelected.values()) {
    checkGlobals(spec.frameworkModule,f,new Set(fwSelected.keys()));
    // Optional APIs and target-provided intrinsics are explicitly named in the profile.
    for (const name of uses(f)) if (frameDefs.has(name) && !fwSelected.has(name))
        need(spec.targetBindings.includes(name), 'Unprovided framework lexical dependency '+name);
}
const modules=[...dependencies].map(([id,f])=>JSON.stringify(id)+':'+original(f)).join(',\n');
const objectName=spec.sdkNamespace.split('.');
need(objectName.length===2 && spec.sdkReceiver.split('.').length===2,'Expected one SDK export property');
const entries=report.imports.map(r=>JSON.stringify(r.module+'.'+r.name)+':'+r.wrapper).join(',');
const program=`(function(root){
"use strict";
const factories={${modules}}, edges=${JSON.stringify(edges)}, cache=Object.create(null);
function resolve(id){return function(name){
    const key=edges[id] && edges[id][name]; if(!key)throw Error("Unresolved source module "+name);
    if(!cache[key]){const m={exports:{}}; cache[key]=m;try{factories[key](resolve(key),m,m.exports)}catch(e){delete cache[key];throw e}}
    return cache[key].exports;
}}
const parts=Object.create(null); ${groups.join('\n')}
root[${JSON.stringify(objectName[0])}][${JSON.stringify(objectName[1])}]=${compose};
${[...fwSelected.values()].map(original).join('\n')}
${original(sendAssign)};
return {${entries}};
})(globalThis)`;
fs.writeFileSync(process.argv[4],program+'\n');
fs.writeFileSync(process.argv[5],JSON.stringify(report,null,2)+'\n');
