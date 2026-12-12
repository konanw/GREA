// Scan actual expressions, including lexical aliases, without executing package code.
'use strict';
const fs = require('node:fs');
const crypto = require('node:crypto');
const acorn = require('./acorn.cjs');
const offsets = require('./source-offsets.cjs');
const raw = fs.readFileSync(0);
const source = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(raw);
const sha = b => crypto.createHash('sha256').update(b).digest('hex');
const parser = {ecmaVersion: 'latest', allowReturnOutsideFunction: true};
let ast;
try { ast = acorn.parse(source, parser); }
catch (error) { ast = acorn.parse(source, {...parser, sourceType: 'module'}); }
const bytes = offsets(source);
function* children(n) {
    for (const v of Object.values(n)) {
        if (Array.isArray(v)) { for (const child of v) if (child?.type) yield child; }
        else if (v?.type) yield v;
    }
}
const isFunction = n => ['FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'].includes(n.type);
const scopes = new WeakMap(), writes = [], ids = new WeakSet(), bindings = [];
const makeScope = (parent, fn=false) => ({parent, fn, names: new Map()});
function declare(scope, name) {
    if (!scope.names.has(name)) {
        const binding = {name, scope, values: []};
        scope.names.set(name, binding);
        bindings.push(binding);
    }
    return scope.names.get(name);
}
function lookup(scope, name) {
    for (; scope; scope=scope.parent) if (scope.names.has(name)) return scope.names.get(name);
    return null;
}
function patterns(node, keys, visit, scope) {
    if (!node) return;
    if (node.type==='Identifier') { visit(node, keys); return; }
    if (node.type==='AssignmentPattern') { patterns(node.left, null, visit, scope); return; }
    if (node.type==='RestElement') { patterns(node.argument, null, visit, scope); return; }
    if (node.type==='ObjectPattern') for (const p of node.properties) {
        const key = p.type==='Property' && ((p.computed || p.key.type==='Literal') ?
            (p.key.type==='Literal' ? String(p.key.value) : null) : p.key.name);
        patterns(p.type==='RestElement' ? p.argument : p.value, keys && key!=null && key!==false ? [...keys,key] : null, visit, scope);
    }
    if (node.type==='ArrayPattern') node.elements.forEach((p,i)=>patterns(p,keys && [...keys,String(i)],visit,scope));
}
function collect(n, scope, parent, conditional=false) {
    if (n.type==='FunctionDeclaration' && n.id) {
        const b=declare(scope,n.id.name);b.fnNode=b.external?null:n;b.external=true;
    }
    if (isFunction(n)) {
        const caller=scope;scope=makeScope(scope,true); scopes.set(n,scope); conditional=false;
        if (n.id) { ids.add(n.id); declare(scope,n.id.name).external=true; }
        n.params.forEach((p,i)=>patterns(p,[],(id,keys)=>{
            ids.add(id);const b=declare(scope,id.name);
            const arg=parent?.type==='CallExpression' && parent.callee===n && !parent.arguments.some(a=>a.type==='SpreadElement') && parent.arguments[i];
            if(arg)b.values.push({n:arg,keys,scope:caller});else b.external=true;
        },scope));
    } else if (['BlockStatement','CatchClause','ForStatement','ForOfStatement','ForInStatement','SwitchStatement','StaticBlock','ClassExpression','ClassDeclaration'].includes(n.type)) {
        if (n.type==='ClassDeclaration' && n.id) declare(scope,n.id.name).external=true;
        scope=makeScope(scope); scopes.set(n,scope);
        if (n.param) patterns(n.param,[],id=>{ids.add(id);declare(scope,id.name).external=true;},scope);
        if (n.id) { ids.add(n.id);declare(scope,n.id.name).external=true; }
    }
    if (n.type.startsWith('Import') && n.local) {
        ids.add(n.local);
        const binding=declare(scope,n.local.name);
        binding.external=true;
        if (parent?.source?.value==='cc') {
            if (n.type==='ImportNamespaceSpecifier' || n.imported?.name==='legacyCC') binding.engine='cc';
            else if (n.type==='ImportSpecifier') binding.engine='cc.'+(n.imported.name ?? n.imported.value);
        }
    }
    if (n.type==='VariableDeclarator') {
        let decl=scope;
        if (parent.kind==='var') while (decl.parent && !decl.fn) decl=decl.parent;
        patterns(n.id,[],(id,keys)=>{
            ids.add(id); const b=declare(decl,id.name);
            if (n.init) b.values.push({n:n.init,scope,keys,conditional});
        },scope);
    }
    if (n.type==='AssignmentExpression' || n.type==='UpdateExpression' || n.type==='ForOfStatement' || n.type==='ForInStatement') {
        const lhs=n.left || n.argument;
        if (lhs?.type==='VariableDeclaration') {
            for (const d of lhs.declarations) patterns(d.id,[],id=>writes.push({id,scope,keys:null}),scope);
        } else patterns(lhs,[],(id,keys)=>writes.push({id,scope,keys,n:n.operator==='=' ? n.right : null,conditional}),scope);
    }
    for (const c of children(n)) collect(c,scope,n,conditional ||
        (['IfStatement','ConditionalExpression','LogicalExpression','TryStatement','SwitchCase','ForStatement','ForOfStatement','ForInStatement','WhileStatement','DoWhileStatement'].includes(n.type) && c!==n.test && c!==n.left));
}
const root=makeScope(null,true);
collect(ast,root,null);
for (const w of writes) { const b=lookup(w.scope,w.id.name); if (b) b.values.push(w); }
// SystemJS passes each dependency's namespace into its corresponding setter.
// Only a literal dependency with the matching lexical setter binds an engine import.
function systemImports(n, outer) {
    const scope=scopes.get(n) || outer;
    if (n.type==='CallExpression' && n.callee.type==='MemberExpression' && !n.callee.computed &&
        n.callee.object.name==='System' && !lookup(scope,'System') && n.callee.property.name==='register') {
        const deps=n.arguments.at(-2), factory=n.arguments.at(-1);
        if (deps?.type==='ArrayExpression' && isFunction(factory) && factory.body.type==='BlockStatement') {
            const returns=factory.body.body.filter(s=>s.type==='ReturnStatement');
            const setters=returns.length===1 && returns[0].argument?.properties?.find(p=>!p.computed && (p.key.name??p.key.value)==='setters')?.value;
            for (const [i,dep] of deps.elements.entries()) {
                const setter=setters?.elements?.[i], param=setter?.params?.[0];
                if (dep?.value==='cc' && param?.type==='Identifier') {
                    const b=lookup(scopes.get(setter),param.name);
                    if (b) b.engine='cc';
                }
            }
        }
    }
    for (const child of children(n)) systemImports(child,scope);
}
systemImports(ast,root);
const globals = new Set(['globalThis','global','window','self','GameGlobal']);
const indexKey = (path,k) => /^[A-Za-z_$][\w$]*$/.test(k) ? path+'.'+k : path+'['+JSON.stringify(k)+']';
const value = (path, via='direct', kind='path') => ({path,via,kind});
function bound(b, resolving, pos, scope) {
    if (b.engine && !b.values.length) return value(b.engine,'import');
    if (b.external || b.values.length!==1 || resolving.has(b)) return null;
    const w=b.values[0];
    if (!w.n || !w.keys || w.conditional) return null;
    // A read in the same function before the unique initialization is not the alias.
    const fnOf = s=>{while(s.parent && !s.fn)s=s.parent;return s;};
    if (fnOf(scope)===fnOf(w.scope) && pos<w.n.end) return null;
    resolving.add(b);
    let r=resolve(w.n,w.scope,resolving);
    resolving.delete(b);
    for (const k of w.keys) r=member(r,k,false);
    return r && {...r,via:'alias'};
}
function member(r, k, unknown) {
    if (!r || r.kind==='literal') return null;
    if (r.kind==='global') return k==='cc' ? value('cc',r.via) : null;
    if (r.path==='cc' && k==='legacyCC' && r.via==='import') return value('cc','import');
    return value(unknown ? r.path+'[*]' : indexKey(r.path,k),r.via);
}
function literal(n,scope,seen) {
    if (n.type==='Literal' && ['string','number'].includes(typeof n.value)) return String(n.value);
    if (n.type==='TemplateLiteral' && n.expressions.length===0) return n.quasis[0].value.cooked;
    if (n.type==='Identifier') {
        const b=lookup(scope,n.name), r=b && bound(b,seen,n.start,scope);
        if (r?.kind==='literal') return r.path;
    }
    return null;
}
function resolve(n,scope,seen=new Set()) {
    if (!n) return null;
    if (n.type==='Identifier') {
        const b=lookup(scope,n.name);
        if (b) return bound(b,seen,n.start,scope);
        return n.name==='cc' ? value('cc') : globals.has(n.name) ? value(n.name,'direct','global') : null;
    }
    if (n.type==='Literal' || n.type==='TemplateLiteral') {
        const l=literal(n,scope,seen);return l===null ? null : value(l,'direct','literal');
    }
    if (n.type==='ChainExpression') return resolve(n.expression,scope,seen);
    if (n.type==='MemberExpression') {
        const r=resolve(n.object,scope,seen);
        if (!r || r.kind==='literal') return null;
        const k=n.computed ? literal(n.property,scope,seen) : n.property.name;
        return member(r,k,k===null);
    }
    if (n.type==='NewExpression' || n.type==='CallExpression') {
        if(n.type==='CallExpression' && n.callee.type==='Identifier'){
            const binding=lookup(scope,n.callee.name);
            const local=binding && (binding.fnNode && !binding.values.length ? binding.fnNode :
                binding.values.length===1 && !binding.external && !binding.values[0].conditional ? binding.values[0].n : null);
            if(local && isFunction(local) && !seen.has(binding)){
                const body=local.body, parts=body.type==='BlockStatement' ? body.body : null;
                const expr=parts ? (parts.length===1 && parts[0].type==='ReturnStatement' ? parts[0].argument : null) : body;
                if(expr){
                    seen.add(binding);const result=resolve(expr,scopes.get(body)||scopes.get(local),seen);seen.delete(binding);
                    if(result?.kind==='path')return {...result,via:'return'};
                }
            }
        }
        const r=resolve(n.callee,scope,seen);
        return r?.kind==='path' ? value(r.path+(n.type==='NewExpression' ? '.prototype' : '()'),r.via) : null;
    }
    if (n.type==='AssignmentExpression' && n.operator==='=') return resolve(n.right,scope,seen);
    if (n.type==='SequenceExpression') return resolve(n.expressions.at(-1),scope,seen);
    if (n.type==='ConditionalExpression' || n.type==='LogicalExpression') {
        const a=resolve(n.consequent || n.left,scope,seen),b=resolve(n.alternate || n.right,scope,seen);
        return a && b && a.path===b.path && a.kind===b.kind ? a : null;
    }
    return null;
}
// A mutable alias may still carry an engine value. Keep every observed candidate
// beside its use without promoting a possible receiver to an installed API.
const candidates=new Map(), uncertain=new Map(), ambiguous=[];
function possibilities(n,scope,visiting=new Set()) {
    if (!n) return [];
    const known=resolve(n,scope);
    if (known?.kind==='path') return [known.path];
    if (n.type==='Identifier') {
        const b=lookup(scope,n.name);
        if (!b || visiting.has(b)) return [];
        if (candidates.has(b)) return candidates.get(b);
        visiting.add(b);
        const paths=new Set();
        for (const w of b.values) if(w.n && w.keys) for(let p of possibilities(w.n,w.scope,visiting)){
            for(const k of w.keys)p=indexKey(p,k);
            paths.add(p);
        }
        visiting.delete(b);
        const result=[...paths].sort();
        // A nested visit may have traversed a cycle. Memoize only a complete query.
        if (!visiting.size)candidates.set(b,result);
        return result;
    }
    if (n.type==='MemberExpression') {
        const k=n.computed?literal(n.property,scope,new Set()):n.property.name;
        return possibilities(n.object,scope,visiting).map(p=>k==null?p+'[*]':indexKey(p,k));
    }
    if (n.type==='ChainExpression') return possibilities(n.expression,scope,visiting);
    if (n.type==='CallExpression' || n.type==='NewExpression')
        return possibilities(n.callee,scope,visiting).map(p=>p+(n.type==='NewExpression'?'.prototype':'()'));
    if (n.type==='LogicalExpression' || n.type==='ConditionalExpression')
        return [...new Set([...possibilities(n.left||n.consequent,scope,visiting),...possibilities(n.right||n.alternate,scope,visiting)])];
    if (n.type==='AssignmentExpression' && n.operator==='=') return possibilities(n.right,scope,visiting);
    if (n.type==='SequenceExpression') return possibilities(n.expressions.at(-1),scope,visiting);
    return [];
}
const found=new Map();
const nodeReceivers = new Map();
function memberName(n) {
    return n?.type === 'MemberExpression' ? (n.computed ? n.property.value : n.property.name) : null;
}
function countNodeReceiver(n, scope) {
    const name = memberName(n);
    if (typeof name !== 'string') return;
    const receiver = n.object;
    let kind;
    if (memberName(receiver) === 'node') kind = 'nodeProperty';
    else if (receiver.type === 'CallExpression') {
        const fn = receiver.callee;
        if (['getParent', 'getChildByUuid', 'getChildByName', 'getChildByPath'].includes(memberName(fn))) kind = 'nodeLookup';
        else if (resolve(fn, scope)?.path === 'cc.find') kind = 'ccFind';
    }
    if (!kind) return;
    if (!nodeReceivers.has(name)) nodeReceivers.set(name, {});
    const counts = nodeReceivers.get(name); counts[kind] = (counts[kind] || 0) + 1;
}
function record(r, n, op, scope) {
    if (r?.kind!=='path') {
        if (scope && !r) for(const path of possibilities(n,scope)){
            if(!uncertain.has(path))uncertain.set(path,[]);
            uncertain.get(path).push([bytes[n.start],bytes[n.end],op,'possible_alias']);
        }
        return;
    }
    if (!found.has(r.path)) found.set(r.path,[]);
    found.get(r.path).push([bytes[n.start],bytes[n.end],op,r.via]);
}
function inspect(n,scope,p) {
    scope=scopes.get(n) || scope;
    if(n.type==='MemberExpression')countNodeReceiver(n,scope);
    // An optional chain is a transparent wrapper. Its outer consumer determines
    // whether the member is read, invoked, or deleted.
    if (n.type==='ChainExpression') {
        inspect(n.expression,scope,p);
        return;
    }
    if (n.type==='CallExpression' || n.type==='NewExpression' || n.type==='TaggedTemplateExpression') {
        const ref=n.callee || n.tag;
        record(resolve(ref,scope),ref,n.type==='NewExpression' ? 'new' : 'call',scope);
    } else if (n.type==='MemberExpression' || n.type==='Identifier') {
        const operand=x=>x===n || x?.type==='ChainExpression' && x.expression===n;
        const chained=p && (p.type==='MemberExpression' && operand(p.object) || (p.type==='CallExpression' || p.type==='NewExpression') && operand(p.callee) ||
            p.type==='TaggedTemplateExpression' && operand(p.tag));
        const key=n.type==='Identifier' && (ids.has(n) || (p?.type==='MemberExpression' && p.property===n && !p.computed) ||
            (['Property','MethodDefinition','PropertyDefinition'].includes(p?.type) && p.key===n && !p.computed) ||
            ['LabeledStatement','ContinueStatement','BreakStatement','ExportSpecifier','ImportSpecifier'].includes(p?.type));
        if (!chained && !key) {
            let op='read';
            if (p?.type==='AssignmentExpression' && p.left===n) op=p.operator==='=' ? 'write':'update';
            if (p?.type==='UpdateExpression') op='update';
            if (p?.type==='UnaryExpression' && ['delete','typeof'].includes(p.operator)) op=p.operator;
            record(resolve(n,scope),n,op,scope);
        }
    } else if (n.type==='VariableDeclarator' && n.id.type!=='Identifier' && n.init) {
        const base=resolve(n.init,scope);
        patterns(n.id,[],(id,ks)=>{if (ks && ks.length) record(ks.reduce((r,k)=>member(r,k,false),base),id,'read');},scope);
    }
    for (const c of children(n)) inspect(c,scope,n);
}
inspect(ast,root,null);
for(const b of bindings) if (b.values.length>1 || b.values.some(w=>w.conditional)) {
    const paths=new Set();
    for(const w of b.values) {
        const r=w.n && resolve(w.n,w.scope,new Set([b]));
        if(r?.kind==='path') paths.add(r.path);
    }
    if(paths.size) ambiguous.push({name:b.name,writes:b.values.length,possible:[...paths].sort(),start:bytes[b.values.find(w=>w.n).n.start]});
}
process.stdout.write(JSON.stringify({sha256:sha(raw),bytes:raw.length,nodeReceivers:Object.fromEntries([...nodeReceivers].sort()),members:Object.fromEntries([...found].sort(([a],[b])=>a<b?-1:a>b?1:0)),uncertainMembers:Object.fromEntries([...uncertain].sort(([a],[b])=>a<b?-1:a>b?1:0)),ambiguous}));
