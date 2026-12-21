'use strict';
const {walk, freeNames} = require('./cocos-engine-scope.cjs');

// Link Creator's value classes to the same cc.js, class registry and math objects as the game.
// The engine factories and their methods are emitted as source. Only the selected registration
// helpers are projected out of the larger reflection modules, which also initialize other classes.
module.exports = function valueTypes(table, bindings, ctx) {
    const {code, key, member, prop, properties, statements, last, children, evidence, add} = ctx;
    const items = new Map();
    for (const p of table.properties) {
        const elements = p.value?.elements;
        if (!elements || elements.length !== 2 || elements[0]?.type !== 'FunctionExpression' ||
            !properties(elements[1]) || !elements[0].params.every(n => n.type === 'Identifier')) continue;
        const [fn, deps] = elements;
        const {assignments, vars} = statements(fn);
        const exports = fn.params[1]?.name + '.exports';
        items.set(key(p), {fn,deps,vars,assignments,exports,assign(path) {
            const found = assignments.filter(a => member(a.left) === path);
            return found.length === 1 ? found[0].right : null;
        }});
    }
    function target(item, request) {
        const id = prop(item.deps, request)?.value;
        return id == null ? null : items.get(String(id));
    }
    function exportedObject(item, name) {
        const root = member(last(item?.assign('cc.' + name)));
        return root && member(last(item.assign(item.exports))) === root ? root : null;
    }
    function requestOf(item, init) {
        const call = init?.type === 'SequenceExpression' ? init.expressions.at(-1) : init;
        return call?.type === 'CallExpression' && member(call.callee) === item.fn.params[0]?.name &&
            call.arguments.length === 1 && typeof call.arguments[0].value === 'string' ? call.arguments[0].value : null;
    }
    function aliases(item, substitution) {
        const map = new Map();
        for (const [name, init] of item.vars) {
            const req = requestOf(item, init);
            if (req && substitution.has(target(item, req))) map.set(name, substitution.get(target(item, req)));
        }
        return map;
    }
    // Rebuild an expression's original lexical environment from direct, immutable declarations.
    // Unknown captures and effectful initializers invalidate the projection.
    function enclosure(item, expr, supplied) {
        const declarations = new Map(), selected = new Set();
        const functions = new Map(item.fn.body.body.filter(n => n.type === 'FunctionDeclaration').map(n => [n.id.name,n]));
        const globals = new Set(['cc','Object','Array','Math','String','Number','undefined']);
        function select(name) {
            if (selected.has(name) || globals.has(name)) return true;
            selected.add(name);
            if (supplied.has(name)) {
                declarations.set(name,'var ' + name + '=' + supplied.get(name) + ';');
                return true;
            }
            const fn = functions.get(name), node = fn || item.vars.get(name);
            if (!node || (!fn && !['ObjectExpression','MemberExpression','Literal','UnaryExpression'].includes(node.type))) return false;
            if (![...freeNames(node, children)].every(select)) return false;
            declarations.set(name,fn ? code(fn) : 'var ' + name + '=' + code(node) + ';');
            return true;
        }
        if (![...freeNames(expr, children)].every(select)) return null;
        return '(function(){' + [...declarations.values()].join('\n') + '\nreturn ' + code(expr) + ';})()';
    }
    function registration(classModule) {
        if (!classModule) return null;
        const classId = member(classModule.assign('cc.Class')), info = classModule.assign(classModule.exports);
        const fastPath = member(prop(info, 'fastDefine'));
        if (!classId || fastPath !== classId + '._fastDefine') return null;
        const fast = classModule.assign(fastPath), chain = classModule.assign(classId + '.getInheritanceChain');
        if (fast?.type !== 'FunctionExpression' || chain?.type !== 'FunctionExpression') return null;
        const deps = classModule.deps.properties.map(p => target(classModule,key(p))).filter(Boolean);
        const js = deps.find(m => exportedObject(m,'js'));
        const attrs = deps.find(m => prop(m.assign(m.exports), 'getClassAttrs'));
        if (!js || !attrs) return null;
        const defineValue = js.assign(exportedObject(js,'js') + '.value');
        const attrExports = attrs.assign(attrs.exports);
        const get = prop(attrExports,'getClassAttrs'), delimiter = prop(attrExports,'DELIMETER');
        const value = attrs.vars.get(member(delimiter));
        const token = value?.type === 'SequenceExpression' ? value.expressions.at(-1) : value;
        if (defineValue?.type !== 'FunctionExpression' || !get || typeof token?.value !== 'string') return null;
        const sources = new Map([[js,'cc.js'], [attrs,'cc.Class.Attr']]);
        const parts = [
            ['cc.js.value', enclosure(js,defineValue,new Map())],
            ['cc.Class.getInheritanceChain', enclosure(classModule,chain,aliases(classModule,sources))],
            ['cc.Class.Attr.getClassAttrs', enclosure(attrs,get,aliases(attrs,sources))],
            ['cc.Class.Attr.DELIMETER',code(token)],
            ['cc.Class._fastDefine',enclosure(classModule,fast,aliases(classModule,sources))]
        ];
        // Scripts use the setter to change how the Editor shows a property; the engine itself does not call it here.
        const set = prop(attrExports,'setClassAttr');
        const setter = set?.type === 'FunctionExpression' && enclosure(attrs,set,
            new Map([...aliases(attrs,sources), [member(get),'cc.Class.Attr.getClassAttrs'], [member(delimiter),code(token)]]));
        if (setter) parts.push(['cc.Class.Attr.setClassAttr', setter]);
        if (parts.some(([,body]) => !body)) return null;
        // A direct reference to the uninstalled Attr namespace can be a throwing getter.
        const init = 'if(!Object.getOwnPropertyDescriptor(cc.Class,"Attr")||' +
            'typeof Object.getOwnPropertyDescriptor(cc.Class,"Attr").value!=="object"||cc.Class.Attr===null)cc.Class.Attr={};';
        return {code: init + parts.map(([dest,body]) => dest+'='+body+';').join('\n'),
                paths: parts.map(([path]) => path), origins: [js.fn,attrs.fn,classModule.fn]};
    }
    function numericLibrary(item) {
        if (item.deps.properties.length || item.fn.params.length !== 3) return null;
        const out = item.fn.params[2].name;
        if (!['equals','lerp','clamp'].every(k => item.assign(out+'.'+k)?.type === 'FunctionExpression')) return null;
        if (![...freeNames(item.fn,children)].every(id => ['Math','Float64Array'].includes(id))) return null;
        const allowed = n => {
            if (!n) return true;
            if (n.type==='FunctionExpression' || n.type==='Identifier' || n.type==='Literal') return true;
            if (n.type==='SequenceExpression') return n.expressions.every(allowed);
            if (n.type==='AssignmentExpression') return n.operator==='=' && member(n.left)?.startsWith(out+'.') && allowed(n.right);
            if (n.type==='UnaryExpression') return ['-','!','void'].includes(n.operator) && allowed(n.argument);
            if (n.type==='BinaryExpression') return allowed(n.left) && allowed(n.right);
            return n.type==='MemberExpression' && member(n)?.startsWith('Math.');
        };
        if (!item.fn.body.body.every(s => s.type==='FunctionDeclaration' ||
            (s.type==='VariableDeclaration' && s.declarations.every(d=>allowed(d.init))) ||
            (s.type==='ExpressionStatement' && allowed(s.expression)))) return null;
        return '(function(){var m={exports:{}};('+code(item.fn)+')(void 0,m,m.exports);return m.exports;})()';
    }
    // Text helpers of cc.js that close over nothing but the patterns declared beside them.
    for (const item of items.values()) {
        const root = exportedObject(item,'js');
        if (root) for (const name of ['formatStr','shiftArguments']) {
            const fn = item.assign(root + '.' + name);
            const body = fn?.type === 'FunctionExpression' && enclosure(item,fn,new Map());
            if (body) add('cc.js.' + name,'function',body,fn);
        }
    }
    const factories = {Color:'color', Size:'size', Vec2:'v2', Rect:'rect'};
    const known = new Map(), classes = [];
    // Babel writes a default export either as `local = exports.default = build(base)` or, in other
    // engine builds of the same version line, as `local = build(base); exports.default = local`.
    function classBuilder(item, local, esDefault) {
        const init = item.vars.get(local);
        const call = init?.type === 'AssignmentExpression' && member(init.left) === esDefault ? init.right
            : item.assignments.some(a => member(a.left) === esDefault && member(a.right) === local) ? init : null;
        return call?.type === 'CallExpression' && call.callee.type === 'FunctionExpression' ? call.callee : null;
    }
    for (const item of items.values()) {
        const esDefault = item.fn.params[2]?.name + '.default';
        if (member(item.assign(item.exports)) !== esDefault) continue;
        if (item.fn.params.some(p=>p.name==='cc') || item.vars.has('cc')) continue;
        for (const name of ['ValueType',...Object.keys(factories)]) {
            const path = 'cc.' + name, local = member(item.assign(path));
            if (!local || local.includes('.')) continue;
            const builder = classBuilder(item, local, esDefault);
            if (!builder) continue;
            known.set(item, path);
            classes.push({item,name,path,builder,local});
        }
    }
    const published = new Set();
    for (const {item,name,path,builder,local} of classes) {
        const requests = [], dependencies = [], sources = [], imports = new Map();
        let supported = true, registry = null, numeric = null;
        for (const entry of item.deps.properties) {
            const req = key(entry), other = target(item,req);
            if (!other) { supported=false; break; }
            let dest = known.get(other);
            if (dest && other !== item) dependencies.push(dest);
            else if (exportedObject(other,'js')) dest = 'cc.js';
            else if (exportedObject(other,'misc')) { dest='cc.misc'; dependencies.push('cc.misc.clampf'); }
            else if (other.assign('cc.Class')) {
                registry = registration(other);
                if (!registry) { supported=false; break; }
                dest = '{fastDefine:cc.Class._fastDefine}'; dependencies.push('cc.Class._fastDefine');
            } else if (!numeric && (numeric=numericLibrary(other))) dest='numericExports';
            else { supported=false; break; }
            imports.set(req,dest); sources.push(other.fn);
        }
        if (!supported) continue;
        // Only the factory's lexical Babel typeof import is supplied. A similarly named global
        // or a module with an unproven require edge does not establish a value-class closure.
        const helpers = [];
        const allowed = new Set(['cc','Object','Math','String','Number','Symbol','TypeError','parseInt','console','undefined']);
        for (const ref of freeNames(item.fn,children)) {
            if (allowed.has(ref)) continue;
            const original = bindings.get(ref);
            if (!original) { supported=false; break; }
            helpers.push('var '+ref+'=require("@babel/runtime/helpers/typeof");');
            sources.push(original);
        }
        const provided = new Set([path]), aliases = new Set(), instanceValues = [];
        let ctor = null;
        // Babel's value-class builder returns its local constructor, directly or via a
        // descriptor helper. Track both that constructor and its prototype aliases.
        for (const n of builder.body.body) if (n.type === 'FunctionDeclaration') {
            if (ctor) { supported=false; break; }
            ctor=n.id.name;
        }
        if (!ctor) continue;
        for (const n of walk(builder.body, children, true)) {
            if (n.type==='VariableDeclarator' && member(n.init)===ctor+'.prototype') aliases.add(n.id.name);
        }
        for (const n of walk(item.fn.body, children)) {
            if (n.type==='CallExpression' && member(n.callee)===item.fn.params[0].name) {
                const request=n.arguments[0]?.value;
                if (n.arguments.length!==1 || !imports.has(request)) supported=false;
                requests.push(request);
            }
            if (n.type==='MemberExpression' && member(n.object)==='cc') {
                const nameUsed=member(n);
                if (nameUsed!==path && nameUsed!=='cc.'+factories[name] &&
                    !(name==='ValueType' && nameUsed==='cc.errorID')) supported=false;
            }
        }
        if (!supported || imports.size!==new Set(requests).size) continue;
        for (const a of item.assignments) {
            const dest=member(a.left);
            if (dest==='cc.'+factories[name] && a.right.type==='FunctionExpression') provided.add(dest);
            if (dest?.startsWith(local+'.')) provided.add(path+dest.slice(local.length));
        }
        // Accessors reach the constructor through Babel's helper: helper(ctor, prototypeList, staticList),
        // or, where a build inlined that helper, helper(ctor.prototype, list) and helper(ctor, list) with
        // the constructor and the lists held in locals.
        const constructors=new Set([ctor]), lists=new Map();
        for (const n of walk(builder.body, children, true)) {
            const [to,from]=n.type==='VariableDeclarator' ? [n.id.name,n.init]
                : n.type==='AssignmentExpression' && n.operator==='=' && n.left.type==='Identifier' ? [n.left.name,n.right] : [];
            if (to && member(from)===ctor) constructors.add(to);
            if (to && from?.type==='ArrayExpression') lists.set(to,lists.has(to) ? null : from);
        }
        function accessorLists(n) {
            if (n.type!=='CallExpression' || n.arguments.length<2) return [];
            const owner=member(n.arguments[0]);
            const list=arg=>(arg?.type==='ArrayExpression' ? arg : lists.get(member(arg)))?.elements || [];
            if (owner?.endsWith('.prototype') && constructors.has(owner.slice(0,-'.prototype'.length)))
                return [[list(n.arguments[1]),'.prototype.']];
            if (!constructors.has(owner)) return [];
            return n.arguments.length===2 && n.arguments[1].type!=='ArrayExpression' ? [[list(n.arguments[1]),'.']]
                : [[list(n.arguments[1]),'.prototype.'],[list(n.arguments[2]),'.']];
        }
        const fluent=new Set();
        const finalExpr=n=>n?.type==='SequenceExpression' ? n.expressions.at(-1) : n;
        function returnsOnly(fn,predicate) {
            return fn?.body?.body?.at(-1)?.type==='ReturnStatement' &&
                [...walk(fn.body,children,true)].filter(n=>n.type==='ReturnStatement').every(n=>predicate(finalExpr(n.argument)));
        }
        for (const n of walk(builder.body, children, true)) {
            if (n.type==='AssignmentExpression' && n.right.type==='FunctionExpression' && n.left.type==='MemberExpression') {
                const owner=member(n.left.object), field=n.left.property.name;
                if (!n.left.computed && owner===ctor) provided.add(path+'.'+field);
                if (!n.left.computed && (aliases.has(owner) || owner===ctor+'.prototype')) {
                    provided.add(path+'.prototype.'+field);
                    if(returnsOnly(n.right,v=>v?.type==='ThisExpression'))fluent.add(field);
                }
            }
            for (const [list,prefix] of accessorLists(n)) for (const desc of list) {
                const field=prop(desc,'key')?.value;
                if (typeof field==='string' && ['get','set','value'].some(k=>prop(desc,k)?.type==='FunctionExpression'))
                    provided.add(path+prefix+field);
                const body=prop(desc,'get')?.body?.body;
                if (prefix==='.' && body?.length===1 && body[0].type==='ReturnStatement' &&
                    body[0].argument?.type==='NewExpression' && member(body[0].argument.callee)===ctor)
                    instanceValues.push(path+'.'+field);
            }
        }
        if (name==='Color' && !['cc.color','cc.Color.fromHEX','cc.Color.prototype.fromHEX','cc.Color.prototype.r'].every(k=>provided.has(k))) continue;
        if (factories[name] && !provided.has('cc.'+factories[name])) continue;
        if (registry && !published.has(registry.origins[2])) {
            add('cc.Class._fastDefine','module',registry.code,registry.origins[2],registry.paths.filter(p=>p!=='cc.Class._fastDefine'),[],registry.origins.slice(0,2).map(evidence));
            published.add(registry.origins[2]);
        }
        const resolve = 'function(id){switch(id){'+[...imports].map(([req,dest])=>'case '+JSON.stringify(req)+':return '+dest+';').join('')+'}throw new Error(id);}';
        // Evaluate the factory in its original helper scope. The module object and its
        // private numeric dependency live in the caller and cannot shadow a captured alias.
        const body='(function(){'+helpers.join('')+'(function(factory){var m={exports:{}};'+
            (numeric?'var numericExports='+numeric+';':'')+'factory('+resolve+',m,m.exports);})('+code(item.fn)+');})();';
        const row=add(path,'module',body,item.fn,[...provided].filter(p=>p!==path).sort(),dependencies,sources.map(evidence));
        if (instanceValues.length) row.instanceValues = instanceValues.sort();
        const factoryPath='cc.'+factories[name], factory=item.assign(factoryPath);
        function returnsInstance(n) {
            if(n?.type==='ConditionalExpression')return returnsInstance(n.consequent) && returnsInstance(n.alternate);
            if(n?.type==='NewExpression')return member(n.callee)===local;
            return n?.type==='CallExpression' && !n.callee.computed && fluent.has(n.callee.property?.name) && returnsInstance(n.callee.object);
        }
        const contracts=Object.fromEntries([...fluent].sort().map(k=>[path+'.prototype.'+k,path+'.prototype']));
        if(factory && returnsOnly(factory,returnsInstance))contracts[factoryPath]=path+'.prototype';
        if(Object.keys(contracts).length)row.returnTypes=contracts;
    }
};
