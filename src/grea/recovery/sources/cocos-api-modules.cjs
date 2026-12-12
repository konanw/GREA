// Project standalone Creator engine definitions from Browserify factories without loading the bundle.
'use strict';
const fs = require('fs');
const crypto = require('crypto');
const acorn = require('./acorn.cjs');
const raw = fs.readFileSync(0);
const source = raw.toString('utf8');
const ast = acorn.parse(source, {ecmaVersion: 'latest', allowReturnOutsideFunction: true});
const hash = data => crypto.createHash('sha256').update(data).digest('hex');
const code = node => source.slice(node.start, node.end);
const rows = [];
const sortAdapters = [];
const sortFlows = [];
const offsets = require('./source-offsets.cjs');
const byte = offsets(source);
function evidence(node) {
    const start = byte[node.start], end = byte[node.end];
    return {start, end, sha256: hash(raw.subarray(start, end))};
}
function key(property) {
    if (property?.type !== 'Property' || property.computed) return null;
    return property.key.name ?? String(property.key.value);
}
function member(node) {
    if (node?.type === 'Identifier') return node.name;
    if (node?.type === 'MemberExpression' && !node.computed) {
        const owner = member(node.object);
        if (owner) return owner + '.' + node.property.name;
    }
    return null;
}
function prop(obj, name) { return obj?.properties?.find(p => key(p) === name)?.value; }
function properties(node) {
    return node?.type === 'ObjectExpression' && node.properties.every(p =>
        p.type === 'Property' && p.kind === 'init' && !p.computed && !p.method && key(p) !== '__proto__');
}
function isCall(node, name) { return node?.type === 'CallExpression' && member(node.callee) === name; }
function closed(node) {
    if (!node) return false;
    switch (node.type) {
        case 'Literal': return !node.regex && ['number','string','boolean'].includes(typeof node.value);
        case 'UnaryExpression': return ['!','+','-'].includes(node.operator) && closed(node.argument);
        case 'BinaryExpression': return ['+','-','/','*'].includes(node.operator) && closed(node.left) && closed(node.right);
        case 'MemberExpression': return ['Math.PI','Number.MAX_VALUE'].includes(member(node));
        case 'ObjectExpression': return properties(node) && node.properties.every(p => closed(p.value));
        case 'ArrayExpression': return node.elements.every(closed);
        case 'CallExpression': return (isCall(node,'Math.pow') && node.arguments.every(closed)) ||
            (isCall(node,'cc.Enum') && node.arguments.length === 1 && properties(node.arguments[0]) && closed(node.arguments[0]));
        default: return false;
    }
}
function statements(factory) {
    const vars = new Map(), assignments = [];
    function examine(node) {
        if (!node) return;
        if (node.type === 'SequenceExpression') node.expressions.forEach(examine);
        if (node.type === 'AssignmentExpression' && node.operator === '=') {
            assignments.push(node);
            examine(node.right);
        }
    }
    for (const stmt of factory.body.body) {
        if (stmt.type === 'VariableDeclaration') for (const d of stmt.declarations) {
            if (d.id.type === 'Identifier') vars.set(d.id.name, vars.has(d.id.name) ? null : d.init);
        }
        if (stmt.type === 'ExpressionStatement') examine(stmt.expression);
    }
    for (const a of assignments) if (a.left.type === 'Identifier') vars.set(a.left.name,null);
    return {vars, assignments};
}
function last(node) {
    while (node?.type === 'AssignmentExpression' && node.operator === '=') node = node.right;
    return node;
}
function members(node, prefix) {
    const obj = isCall(node,'cc.Enum') ? node.arguments[0] : node;
    return properties(obj) ? obj.properties.filter(p => /^[\w$]+$/.test(key(p))).map(p => prefix+'.'+key(p)) : [];
}
function add(path, kind, value, node, paths = [], dependencies = [], linkedSources = []) {
    const row = {path,kind,code:value,paths:[path,...paths],dependencies,evidence:evidence(node)};
    if (linkedSources.length) row.linkedSources = linkedSources;
    rows.push(row);
    return row;
}
function usesMembers(root, ...names) {
    if (!root) return false;
    const missing = new Set(names), nodes = [root];
    while (nodes.length && missing.size) {
        const node = nodes.pop();
        if (node.type === 'MemberExpression' && !node.computed) missing.delete(node.property.name);
        for (const child of children(node)) nodes.push(child);
    }
    return missing.size === 0;
}
function readSortClass(dest, config, factory, deps, table, vars) {
    const parent = prop(config, 'extends');
    const on = prop(config, 'onEnable'), off = prop(config, 'onDisable');
    if (dest === 'cc.SortOrder' && member(parent) === 'cc.Component') {
        const fields = prop(config, 'properties'), order = prop(fields, 'sortOrder');
        if (prop(fields, '_sortOrder')?.value === 0 && usesMembers(prop(order, 'get'), '_sortOrder') &&
            usesMembers(prop(order, 'set'), '_sortOrder', 'enabledInHierarchy', '_sortOrderVal') &&
            usesMembers(on, '_sortOrderVal') && usesMembers(off, '_sortOrderVal')) sortAdapters.push([dest, factory]);
    }
    if (dest === 'cc.SortRoot' && usesMembers(on, '_hasSortRoot', '_sortRootComp') &&
        usesMembers(off, '_hasSortRoot', '_sortRootComp')) {
        const load = vars.get(member(parent));
        if (!isCall(load, factory.params[0].name)) return;
        const dep = prop(deps, load.arguments[0]?.value)?.value;
        const base = prop(table, String(dep))?.elements?.[0];
        if (base?.type === 'FunctionExpression' && statements(base).assignments.some(a => member(a.left) === 'cc.RenderComponent'))
            sortAdapters.push([dest, factory, base]);
    }
}
function isExportedMacro(table, id) {
    const factory=prop(table,String(id))?.elements?.[0];
    if (factory?.type!=='FunctionExpression' || factory.params.length<2) return false;
    const {assignments}=statements(factory);
    return assignments.some(a=>member(a.left)==='cc.macro' && properties(a.right)) &&
        assignments.some(a=>member(a.left)===factory.params[1].name+'.exports' && member(last(a.right))==='cc.macro');
}
// Only the engine's local declarations, export assignments and closure builders may run at install time.
function standalone(fn, destination, moduleName) {
    const locals=new Set([...statements(fn).vars.keys(), ...fn.body.body.filter(s=>s.type==='FunctionDeclaration').map(s=>s.id.name)]);
    function safe(n) {
        if (!n) return true;
        if (n.type==='FunctionExpression' || n.type==='FunctionDeclaration') return true;
        if (n.type==='Literal') return true;
        if (n.type==='Identifier') return locals.has(n.name);
        if (n.type==='MemberExpression') {
            const path=member(n);
            return path && (path===destination || [...locals].some(l=>path.startsWith(l+'.')));
        }
        if (n.type==='ObjectExpression') return properties(n) && n.properties.every(p=>safe(p.value));
        if (n.type==='AssignmentExpression') {
            const path=member(n.left);
            return n.operator==='=' && path && (path===moduleName || path===destination ||
                path===destination+'.prototype' || [...locals].some(l=>path.startsWith(l+'.'))) && safe(n.right);
        }
        if (n.type==='CallExpression') return n.callee.type==='Identifier' && locals.has(n.callee.name) && n.arguments.every(safe);
        if (n.type==='SequenceExpression') return n.expressions.every(safe);
        return false;
    }
    return fn.body.body.every(s=>s.type==='FunctionDeclaration' ||
        (s.type==='ExpressionStatement' && safe(s.expression)) ||
        (s.type==='VariableDeclaration' && s.declarations.every(d=>safe(d.init))));
}
function readFactory(tuple, table) {
    const [fn,deps] = tuple.elements;
    if (!fn.params.every(p=>p.type === 'Identifier') || fn.params.some(p=>p.name==='cc')) return;
    const {vars,assignments} = statements(fn);
    if (vars.has('cc')) return;
    // Root and static scalar exports also occur in zero-argument bootstrap factories.
    // A chained export keeps the literal source value, including non-semver version text.
    const scalar = n => ['Literal','UnaryExpression','BinaryExpression','MemberExpression'].includes(n?.type) && closed(n);
    for (const a of assignments) {
        const path=member(a.left), value=last(a.right);
        if (/^cc(?:\.[A-Za-z_$][\w$]*)?\.[A-Z][A-Z0-9_]*$/.test(path || '') &&
            !path.startsWith('cc.macro.') && scalar(value))
            add(path,'static_value',code(value),a);
    }
    if (fn.params.length<2) return assignments.some(a => member(a.left)==='cc.Touch');
    const moduleExports = fn.params[1].name+'.exports';
    const exported = assignments.find(a=>member(a.left)===moduleExports);
    const ccExports = assignments.filter(a=>/^cc\.\w+$/.test(member(a.left) || ''));
    const macro = ccExports.find(a=>member(a.left)==='cc.macro' && properties(a.right));
    if (macro && member(last(exported?.right))==='cc.macro') {
        for (const p of macro.right.properties) if (closed(p.value))
            add('cc.macro.'+key(p),'constant',code(p.value),p.value);
        for (const a of assignments) {
            const dest=member(a.left);
            if (dest?.startsWith('cc.macro.') && closed(a.right))
                add(dest,'constant',code(a.right),a.right,members(a.right,dest));
        }
    }
    for (const a of ccExports) {
        const dest=member(a.left), local=member(last(a.right));
        if (!exported || !((last(a.right)===last(exported.right)) || member(last(exported.right))===dest ||
            (local && local===member(last(exported.right))))) continue;
        if (dest === 'cc.RenderFlow' && usesMembers(fn, '_sortOrderVal', '_hasSortRoot', 'isMaskBlock', 'sort', 'sortOrder'))
            sortFlows.push(fn);
        if (!deps.properties.length && ['cc.easing','cc.NodePool'].includes(dest) && standalone(fn,dest,moduleExports)) {
            const pool=dest==='cc.NodePool';
            const table=pool ? assignments.find(v=>member(v.left)==='cc.NodePool.prototype')?.right : vars.get(local);
            if (!properties(table)) continue;
            const names=table.properties.map(key);
            if (!(pool ? ['put','get','size','clear'] : ['linear','quadIn','quadOut']).every(k=>names.includes(k))) continue;
            let paths=names.filter(k=>k!=='constructor').map(k=>dest+(pool?'.prototype.':'.')+k);
            if (!pool) paths=paths.concat(assignments.map(v=>member(v.left)).filter(k=>k?.startsWith(local+'.')).map(k=>dest+k.slice(local.length)));
            add(dest,'module', '('+code(fn)+')(void 0,{exports:{}},{});',fn,paths);
        }
        if (dest==='cc.misc' && local) for (const v of assignments) {
            const path=member(v.left);
            if (!path?.startsWith(local+'.') || v.right.type!=='FunctionExpression') continue;
            const name=path.slice(local.length+1);
            if (['clampf','clamp01','lerp','degreesToRadians','radiansToDegrees'].includes(name)) {
                const required=name==='degreesToRadians'?['cc.macro.RAD']:name==='radiansToDegrees'?['cc.macro.DEG']:[];
                // The selected scalar functions may only refer to parameters, locals and their known macro.
                const ids=new Set(v.right.params.map(p=>p.name));
                let valid=true;
                function visit(n,parent) {
                    if (n.type==='VariableDeclarator' && n.id.type==='Identifier') ids.add(n.id.name);
                    if (n.type==='Identifier' && !(parent?.type==='MemberExpression' && parent.property===n && !parent.computed)
                        && n!==v.right.id && !ids.has(n.name) && !(n.name==='cc' && required.length)) valid=false;
                    if (['CallExpression','NewExpression','ThisExpression'].includes(n.type)) valid=false;
                    for (const child of children(n)) visit(child,n);
                }
                visit(v.right,null);
                if (valid) add(dest+'.'+name,'function',code(v.right),v.right,[],required);
            }
        }
        if (local && !local.includes('.')) for (const field of assignments) {
            const left=member(field.left),value=last(field.right);
            if (left?.startsWith(local+'.')) {
                const name=left.slice(local.length+1);
                if (/^[A-Z][A-Z0-9_]*$/.test(name) && scalar(value))
                    add(dest+'.'+name,'static_value',code(value),field);
            }
        }
        // Creator classes publish their enum objects from the statics entry in the original class definition.
        const init=vars.get(local);
        if (!isCall(init,'cc.Class')) continue;
        let config=init.arguments[0];if (config?.type==='Identifier') config=vars.get(config.name);
        if (prop(config,'name')?.value!==dest) continue;
        if (dest === 'cc.SortOrder' || dest === 'cc.SortRoot') readSortClass(dest, config, fn, deps, table, vars);
        const statics=prop(config,'statics');
        if (!properties(statics)) continue;
        for (const p of statics.properties) {
            if (key(p).startsWith('_')) continue;
            const value=p.value.type==='Identifier'?vars.get(p.value.name):p.value;
            if (/^[A-Z][A-Z0-9_]*$/.test(key(p)) && scalar(value)) {
                add(dest+'.'+key(p),'static_value',code(value),value);
            } else if (isCall(value,'cc.Enum') && closed(value)) {
                const path=dest+'.'+key(p);
                add(path,'enum',code(value),value,members(value,path));
            } else if (value?.type==='MemberExpression' && !value.computed) {
                const origin=vars.get(value.object?.name);
                const request=origin?.arguments?.[0]?.value;
                if (!isCall(origin,fn.params[0].name) || typeof request!=='string' || !prop(deps,request) ||
                    !isExportedMacro(table,prop(deps,request).value)) continue;
                const path=dest+'.'+key(p),target='cc.macro.'+value.property.name;
                add(path,'alias',target,value,[],[target]);
            }
        }
    }
    return ccExports.some(a=>member(a.left)==='cc.ValueType') || assignments.some(a=>member(a.left)==='cc.internal.inputManager');
}
function* children(node) {
    for (const val of Object.values(node)) {
        if (Array.isArray(val)) { for (const child of val) if (child?.type) yield child; }
        else if (val?.type) yield val;
    }
}
function babelBindings(scope) {
    const bindings = new Map();
    for (; scope; scope=scope.parent) {
        const body = scope.node.type==='Program' ? scope.node.body : scope.node.body.body;
        if (!Array.isArray(body)) continue;
        const locals=statements({body:{body}}).vars;
        for (const [name,value] of locals) if (!bindings.has(name)) {
            const path=value?.arguments?.[0]?.value;
            bindings.set(name, isCall(value,'require') && typeof path==='string' &&
                /^(?:\.\.?\/)*@babel\/runtime\/helpers\/typeof(?:\.js)?$/.test(path) ? value : null);
        }
        for (const p of scope.node.params || []) if (!bindings.has(p.name)) bindings.set(p.name,null);
    }
    return bindings;
}
const valueTypes = require('./cocos-value-types.cjs');
const touchInput = require('./cocos-touch-input.cjs');
const context = {code,key,member,prop,properties,statements,last,children,evidence,add};
const stack=[[ast,null]];
while(stack.length) {
    let [n,scope]=stack.pop();
    if (n.type==='Program' || n.type.endsWith('FunctionExpression') || n.type==='FunctionDeclaration') scope={node:n,parent:scope};
    let hasClasses=false;
    if (n.type==='ObjectExpression') for (const p of n.properties) {
        const tuple=p.value;
        if (tuple?.type==='ArrayExpression' && tuple.elements.length===2 &&
            tuple.elements[0]?.type==='FunctionExpression' && properties(tuple.elements[1])) {
            if (readFactory(tuple,n)) hasClasses=true;
        }
    }
    if (hasClasses) {
        valueTypes(n,babelBindings(scope),context);
        touchInput(n,context);
    }
    for (const child of children(n)) stack.push([child,scope]);
}
if (sortFlows.length === 1)
    for (const [dest, factory, base] of sortAdapters)
        add(dest, 'unity_sort_queue', null, factory, [], [], [sortFlows[0], ...(base ? [base] : [])].map(evidence));
process.stdout.write(JSON.stringify({sourceSha256:hash(raw),rows}));
